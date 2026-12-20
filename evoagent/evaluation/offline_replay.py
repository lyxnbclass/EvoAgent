"""Read-only receipt audit and offline re-scoring for generated coding outputs."""

from __future__ import annotations

import ast
import json
import os
import sqlite3
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import ValidationError

from evoagent.core.config import build_run_manifest
from evoagent.core.contracts import (
    BaselineProtocol,
    CertifiedEvaluation,
    EvaluationIdentityManifest,
    EvaluationMode,
    EvaluationRole,
    ExperimentDefinition,
    RunManifest,
    TaskOutcome,
    TaskResult,
)
from evoagent.core.hashing import run_manifest_hash, score_comparability_key
from evoagent.evaluation.coding_tasks import (
    CodingTaskSpec,
    coding_task,
    coding_task_digest,
)
from evoagent.evaluation.receipts import certified_receipt_digest
from evoagent.evaluation.scorer_identity import (
    EvaluationIdentityMismatchError,
    build_scorer_identity,
    verify_current_evaluation_identity,
)
from evoagent.evaluation.scoring import CodingSandbox, score_coding_task_source
from evoagent.runtime.sandbox import DockerSandbox, SandboxLimits
from evoagent.storage.model_artifacts import (
    ModelOutputArtifactError,
    ModelOutputArtifactRef,
    ModelOutputArtifactStore,
    model_output_provenance,
)
from evoagent.storage.source_bundle import (
    SourceBundleError,
    SourceBundleStore,
    launch_frozen_process,
)

ReplayStatus = Literal["consistent", "inconsistent", "unavailable", "history_incomplete"]


@dataclass(frozen=True)
class OfflineReplayResult:
    """A safe summary that never includes generated source bytes."""

    status: ReplayStatus
    receipt_digest: str
    reason: str
    original_score: float | None = None
    replayed_score: float | None = None


def replay_receipt(
    database: str | Path,
    receipt_digest: str,
    *,
    sandbox_factory: Callable[[ExperimentDefinition], CodingSandbox] | None = None,
) -> OfflineReplayResult:
    """Verify and replay with the source bundle frozen by a v4 experiment.

    The SQLite connection is opened with ``mode=ro`` and query-only enabled. This
    function has no Provider dependency and returns no source or Gate case details.
    Legacy receipts retain their existing compatibility path. V4 receipts are replayed
    in a clean isolated interpreter loading the content-addressed source ZIP.
    """
    if os.environ.get("EVOAGENT_FROZEN_RUNTIME") == "1":
        return _replay_in_process(database, receipt_digest, sandbox_factory=sandbox_factory)

    try:
        frozen = _frozen_receipt_bundle(database, receipt_digest)
    except (SourceBundleError, ValidationError, sqlite3.Error, OSError, ValueError):
        return _result("unavailable", receipt_digest, "frozen_source_bundle_unavailable")
    if frozen is not None:
        if sandbox_factory is not None:
            return _result(
                "unavailable",
                receipt_digest,
                "source_bundle_replay_does_not_accept_worktree_injections",
            )
        identity, bundle_path = frozen
        try:
            result = launch_frozen_process(
                bundle_path=bundle_path,
                bundle_digest=str(identity.source_bundle_digest),
                manifest_digest=str(identity.source_manifest_digest),
                mode="replay",
                arguments=(str(Path(database).expanduser().resolve(strict=True)), receipt_digest),
                env=dict(os.environ),
                timeout_seconds=300,
            )
        except (OSError, SourceBundleError, subprocess.TimeoutExpired):
            return _result("unavailable", receipt_digest, "frozen_source_bundle_unavailable")
        if result.returncode != 0:
            return _result("unavailable", receipt_digest, "frozen_replay_process_failed")
        try:
            payload = json.loads(result.stdout)
            return OfflineReplayResult(**payload)
        except (json.JSONDecodeError, TypeError, ValueError):
            return _result("unavailable", receipt_digest, "frozen_replay_result_invalid")
    return _replay_in_process(database, receipt_digest, sandbox_factory=sandbox_factory)


def _frozen_receipt_bundle(
    database: str | Path,
    receipt_digest: str,
) -> tuple[EvaluationIdentityManifest, Path] | None:
    try:
        connection = _open_readonly(database)
    except (OSError, sqlite3.Error, ValueError):
        return None
    try:
        row = connection.execute(
            "SELECT experiment_id, evaluation_json FROM certified_evaluations "
            "WHERE receipt_digest = ?",
            (receipt_digest,),
        ).fetchone()
        if row is None:
            return None
        try:
            evaluation = CertifiedEvaluation.model_validate_json(str(row["evaluation_json"]))
        except (ValidationError, ValueError):
            return None
        if evaluation.receipt_version != 4:
            return None
        experiment = connection.execute(
            "SELECT evaluation_identity_json, evaluation_identity_digest, run_manifest_json, "
            "manifest_hash, comparability_key FROM experiments WHERE experiment_id = ?",
            (str(row["experiment_id"]),),
        ).fetchone()
        if experiment is None:
            raise SourceBundleError("frozen replay experiment is missing")
        identity = EvaluationIdentityManifest.model_validate_json(
            str(experiment["evaluation_identity_json"])
        )
        manifest = RunManifest.model_validate_json(str(experiment["run_manifest_json"]))
        if (
            identity.manifest_version != "evoagent-evaluation-identity-v4"
            or evaluation.evaluation_identity != identity
            or str(experiment["evaluation_identity_digest"]) != identity.digest
            or manifest.manifest_version != 5
            or run_manifest_hash(manifest) != str(experiment["manifest_hash"])
            or score_comparability_key(manifest.evaluation_contract)
            != str(experiment["comparability_key"])
            or manifest.source_bundle_digest != identity.source_bundle_digest
        ):
            raise SourceBundleError("frozen replay bundle binding is invalid")
        source_store = SourceBundleStore.for_database(database)
        bundle_path = source_store.verify(
            digest=str(identity.source_bundle_digest),
            manifest_digest=str(identity.source_manifest_digest),
            files=identity.files,
        )
        return identity, bundle_path
    finally:
        connection.close()


def _replay_in_process(
    database: str | Path,
    receipt_digest: str,
    *,
    sandbox_factory: Callable[[ExperimentDefinition], CodingSandbox] | None,
) -> OfflineReplayResult:
    try:
        connection = _open_readonly(database)
    except (OSError, sqlite3.Error, ValueError):
        return _result("unavailable", receipt_digest, "database_unavailable")

    try:
        return _replay_with_connection(
            connection,
            Path(database),
            receipt_digest,
            sandbox_factory=sandbox_factory,
        )
    except (sqlite3.Error, OSError):
        return _result("unavailable", receipt_digest, "read_only_database_error")
    except Exception:
        return _result("unavailable", receipt_digest, "offline_audit_failed_closed")
    finally:
        connection.close()


def run_frozen_replay(database: str, receipt_digest: str) -> int:
    """Entry point used only after the archive bootstrap verified module origins."""
    if os.environ.get("EVOAGENT_FROZEN_RUNTIME") != "1":
        return 78
    result = _replay_in_process(database, receipt_digest, sandbox_factory=None)
    print(
        json.dumps(
            {
                "status": result.status,
                "receipt_digest": result.receipt_digest,
                "reason": result.reason,
                "original_score": result.original_score,
                "replayed_score": result.replayed_score,
            },
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        )
    )
    return 0


def _open_readonly(database: str | Path) -> sqlite3.Connection:
    path = Path(database).expanduser().resolve(strict=True)
    if not path.is_file():
        raise ValueError("database path is not a file")
    connection = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=5.0)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA query_only = ON")
    return connection


def _replay_with_connection(
    connection: sqlite3.Connection,
    database: Path,
    receipt_digest: str,
    *,
    sandbox_factory: Callable[[ExperimentDefinition], CodingSandbox] | None,
) -> OfflineReplayResult:
    receipt_row = connection.execute(
        """
        SELECT evaluation_key, experiment_id, candidate_id, source_attempt_id, role,
               candidate_tree_digest, evaluation_json, receipt_digest, score
        FROM certified_evaluations WHERE receipt_digest = ?
        """,
        (receipt_digest,),
    ).fetchall()
    if not receipt_row:
        return _result("unavailable", receipt_digest, "receipt_not_found")
    if len(receipt_row) != 1:
        return _result("inconsistent", receipt_digest, "receipt_identity_is_ambiguous")
    receipt = receipt_row[0]
    try:
        evaluation = CertifiedEvaluation.model_validate_json(str(receipt["evaluation_json"]))
    except (ValidationError, ValueError):
        return _result("inconsistent", receipt_digest, "receipt_payload_is_invalid")

    stored_receipt = str(receipt["receipt_digest"])
    if evaluation.receipt_digest != stored_receipt or stored_receipt != receipt_digest:
        return _result("inconsistent", receipt_digest, "receipt_digest_mismatch")
    original_score = float(receipt["score"])
    computed_score = _score(evaluation)
    expected_receipt = certified_receipt_digest(
        receipt_version=evaluation.receipt_version,
        evaluation_key=evaluation.evaluation_key,
        task_results=evaluation.task_results,
        score=original_score,
        scorer_identity=evaluation.scorer_identity,
        evaluation_identity=evaluation.evaluation_identity,
    )
    if expected_receipt != stored_receipt or computed_score != original_score:
        return _result(
            "inconsistent",
            receipt_digest,
            "certified_score_or_receipt_does_not_match",
            original_score,
        )

    required_tables = {"certified_output_artifacts", "model_output_artifacts"}
    existing_tables = {
        str(row[0])
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        ).fetchall()
    }
    if not required_tables.issubset(existing_tables):
        return _result(
            "history_incomplete",
            receipt_digest,
            "historical_receipt_has_no_output_artifact_schema",
            original_score,
        )

    links = connection.execute(
        """
        SELECT l.evaluation_key AS link_evaluation_key,
               l.evidence_id AS link_evidence_id,
               l.receipt_digest AS link_receipt_digest,
               l.artifact_id AS link_artifact_id,
               l.artifact_sha256 AS link_artifact_sha256,
               l.task_id AS link_task_id,
               l.attempt_id AS link_attempt_id,
               m.artifact_id, m.artifact_sha256, m.byte_length, m.storage_path,
               m.experiment_id, m.candidate_id, m.attempt_id, m.task_id, m.role,
               m.task_content_digest, m.provenance_json
        FROM certified_output_artifacts l
        JOIN model_output_artifacts m ON m.evidence_id = l.evidence_id
        WHERE l.evaluation_key = ? AND l.receipt_digest = ?
        ORDER BY l.task_id
        """,
        (str(receipt["evaluation_key"]), stored_receipt),
    ).fetchall()
    if not links:
        return _result(
            "history_incomplete",
            receipt_digest,
            "historical_receipt_has_no_saved_generated_source",
            original_score,
        )
    if len(links) != len(evaluation.task_results):
        return _result(
            "history_incomplete",
            receipt_digest,
            "receipt_has_missing_or_partial_output_artifact_links",
            original_score,
        )

    experiment_row = connection.execute(
        "SELECT * FROM experiments WHERE experiment_id = ?",
        (str(receipt["experiment_id"]),),
    ).fetchone()
    candidate_row = connection.execute(
        "SELECT generation, tree_digest FROM candidates "
        "WHERE candidate_id = ? AND experiment_id = ?",
        (str(receipt["candidate_id"]), str(receipt["experiment_id"])),
    ).fetchone()
    git_row = connection.execute(
        "SELECT commit_id FROM candidate_git_snapshots WHERE candidate_id = ?",
        (str(receipt["candidate_id"]),),
    ).fetchone()
    attempt_row = connection.execute(
        """
        SELECT experiment_id, candidate_id, evaluation_key, role, status, task_results_json
        FROM evaluation_attempts WHERE attempt_id = ?
        """,
        (str(receipt["source_attempt_id"]),),
    ).fetchone()
    if experiment_row is None or candidate_row is None or git_row is None or attempt_row is None:
        return _result(
            "inconsistent", receipt_digest, "receipt_provenance_is_incomplete", original_score
        )
    try:
        config = ExperimentDefinition.model_validate_json(str(experiment_row["config_json"]))
        attempt_results = tuple(
            json.loads(str(attempt_row["task_results_json"]))
        )
    except (ValidationError, ValueError, TypeError, json.JSONDecodeError):
        return _result(
            "inconsistent", receipt_digest, "frozen_experiment_data_is_invalid", original_score
        )

    frozen_identity: EvaluationIdentityManifest | None = None
    if (
        "evaluation_identity_json" in experiment_row.keys()
        and experiment_row["evaluation_identity_json"] is not None
    ):
        try:
            frozen_identity = EvaluationIdentityManifest.model_validate_json(
                str(experiment_row["evaluation_identity_json"])
            )
            frozen_manifest = RunManifest.model_validate_json(
                str(experiment_row["run_manifest_json"])
            )
            expected_manifest = build_run_manifest(config, frozen_identity)
            if (
                str(experiment_row["evaluation_identity_digest"]) != frozen_identity.digest
                or frozen_manifest != expected_manifest
                or run_manifest_hash(frozen_manifest) != str(experiment_row["manifest_hash"])
                or score_comparability_key(frozen_manifest.evaluation_contract)
                != str(experiment_row["comparability_key"])
            ):
                raise ValueError("persisted evaluation identity binding is invalid")
        except (ValidationError, ValueError, TypeError):
            return _result(
                "inconsistent",
                receipt_digest,
                "frozen_evaluation_identity_is_invalid",
                original_score,
            )

    if frozen_identity is not None:
        expected_receipt_version = (
            4
            if frozen_identity.manifest_version == "evoagent-evaluation-identity-v4"
            else 3
        )
        if (
            evaluation.receipt_version != expected_receipt_version
            or evaluation.evaluation_identity != frozen_identity
        ):
            return _result(
                "inconsistent",
                receipt_digest,
                "receipt_evaluation_identity_does_not_match_experiment",
                original_score,
            )
        try:
            verify_current_evaluation_identity(
                config,
                frozen_identity,
                phase="offline_replay",
            )
        except EvaluationIdentityMismatchError:
            return _result(
                "unavailable",
                receipt_digest,
                "evaluation_identity_does_not_match_working_tree",
                original_score,
            )
    elif config.evaluation.baseline_protocol is BaselineProtocol.MODEL_GENERATED_SHARED_CONTEXT:
        if evaluation.receipt_version != 2 or evaluation.scorer_identity is None:
            return _result(
                "inconsistent",
                receipt_digest,
                "legacy_v2_scorer_identity_is_missing",
                original_score,
            )
        if evaluation.scorer_identity != build_scorer_identity(config):
            return _result(
                "unavailable",
                receipt_digest,
                "legacy_scorer_identity_does_not_match_working_tree",
                original_score,
            )
    elif evaluation.receipt_version != 1:
        return _result(
            "inconsistent", receipt_digest, "receipt_protocol_version_mismatch", original_score
        )

    candidate_generation = int(candidate_row["generation"])
    if (
        config.evaluation.mode is not EvaluationMode.REAL
        or (
            candidate_generation == 0
            and not config.evaluation.baseline_protocol.is_model_generated
        )
        or str(receipt["candidate_tree_digest"]) != str(candidate_row["tree_digest"])
        or str(attempt_row["experiment_id"]) != str(receipt["experiment_id"])
        or str(attempt_row["candidate_id"]) != str(receipt["candidate_id"])
        or str(attempt_row["evaluation_key"]) != evaluation.evaluation_key
        or str(attempt_row["role"]) != evaluation.role.value
        or str(attempt_row["status"]) != "completed"
        or tuple(attempt_results) != tuple(
            result.model_dump(mode="json") for result in evaluation.task_results
        )
    ):
        return _result(
            "inconsistent", receipt_digest, "receipt_attempt_identity_mismatch", original_score
        )

    runtime = config.evaluation.runtime
    if runtime.container_image is None or runtime.container_image_digest is None:
        return _result(
            "unavailable", receipt_digest, "fixed_runtime_identity_missing", original_score
        )
    fixture_by_id = {task.task_id: task for task in config.dataset.tasks}
    links_by_task = {str(row["task_id"]): row for row in links}
    if len(links_by_task) != len(links):
        return _result(
            "inconsistent", receipt_digest, "duplicate_output_artifact_task_link", original_score
        )

    artifact_store = ModelOutputArtifactStore.for_database(database)
    sources: list[tuple[TaskResult, CodingTaskSpec, str]] = []
    for result in evaluation.task_results:
        link = links_by_task.get(result.task_id)
        fixture = fixture_by_id.get(result.task_id)
        if link is None or fixture is None:
            return _result(
                "inconsistent", receipt_digest, "task_artifact_link_missing", original_score
            )
        try:
            task = coding_task(result.task_id)
        except ValueError:
            return _result(
                "unavailable", receipt_digest, "task_version_is_not_installed", original_score
            )
        current_task_digest = coding_task_digest(task)
        if (
            fixture.role is not result.role
            or result.role is not evaluation.role
            or fixture.input_digest != current_task_digest
            or result.task_content_digest != current_task_digest
            or str(link["task_content_digest"]) != current_task_digest
        ):
            return _result(
                "unavailable",
                receipt_digest,
                "task_content_digest_cannot_be_matched",
                original_score,
            )
        if (
            str(link["link_evaluation_key"]) != evaluation.evaluation_key
            or str(link["link_receipt_digest"]) != stored_receipt
            or str(link["link_task_id"]) != result.task_id
            or str(link["link_attempt_id"]) != evaluation.source_attempt_id
            or str(link["attempt_id"]) != evaluation.source_attempt_id
            or str(link["experiment_id"]) != str(receipt["experiment_id"])
            or str(link["candidate_id"]) != str(receipt["candidate_id"])
            or str(link["role"]) != evaluation.role.value
            or str(link["artifact_id"]) != result.code_artifact_id
            or str(link["link_artifact_id"]) != result.code_artifact_id
            or str(link["artifact_sha256"]) != result.code_artifact_sha256
            or str(link["link_artifact_sha256"]) != result.code_artifact_sha256
            or int(link["byte_length"]) != result.code_artifact_size_bytes
        ):
            return _result(
                "inconsistent", receipt_digest, "output_artifact_identity_mismatch", original_score
            )
        expected_provenance = model_output_provenance(
            config,
            evaluation_identity=frozen_identity,
            task_id=result.task_id,
            task_digest=current_task_digest,
            candidate_tree_digest=str(candidate_row["tree_digest"]),
            candidate_generation=int(candidate_row["generation"]),
            candidate_commit_id=str(git_row["commit_id"]),
            artifact_origin_attempt_id=result.code_artifact_origin_attempt_id,
            artifact_origin_task_id=result.code_artifact_origin_task_id,
        )
        try:
            persisted_provenance = json.loads(str(link["provenance_json"]))
        except (TypeError, json.JSONDecodeError):
            return _result(
                "inconsistent",
                receipt_digest,
                "output_artifact_provenance_is_invalid",
                original_score,
            )
        if persisted_provenance != expected_provenance:
            return _result(
                "unavailable",
                receipt_digest,
                "recorded_execution_environment_cannot_be_matched",
                original_score,
            )
        if config.evaluation.baseline_protocol.is_model_generated:
            origin_status = _verify_model_output_origin(
                connection,
                experiment_id=str(receipt["experiment_id"]),
                candidate_id=str(receipt["candidate_id"]),
                result=result,
                candidate_generation=candidate_generation,
                evaluation_role=evaluation.role,
                evaluation_source_attempt_id=evaluation.source_attempt_id,
            )
            if origin_status is not None:
                origin_result_status, origin_reason = origin_status
                return _result(origin_result_status, receipt_digest, origin_reason, original_score)
        if (
            result.code_artifact_id is None
            or result.code_artifact_sha256 is None
            or result.code_artifact_size_bytes is None
            or result.code_artifact_status != "stored_and_verified"
        ):
            return _result(
                "history_incomplete",
                receipt_digest,
                "receipt_has_no_verified_source_reference",
                original_score,
            )
        reference = ModelOutputArtifactRef(
            artifact_id=result.code_artifact_id,
            digest=result.code_artifact_sha256,
            byte_length=result.code_artifact_size_bytes,
            storage_path=str(link["storage_path"]),
        )
        try:
            source_bytes = artifact_store.read_bytes(reference)
            source = source_bytes.decode("utf-8", errors="strict")
            ast.parse(source, mode="exec")
        except (ModelOutputArtifactError, UnicodeDecodeError, SyntaxError, ValueError):
            return _result(
                "inconsistent",
                receipt_digest,
                "saved_source_failed_integrity_check",
                original_score,
            )
        sources.append((result, task, source))

    if sandbox_factory is None:
        sandbox: CodingSandbox = DockerSandbox(
            runtime.container_image,
            limits=SandboxLimits(
                runtime_seconds=min(5, config.evaluation.task_limits.max_wall_seconds)
            ),
            required_image_id=runtime.container_image_digest,
        )
    else:
        try:
            sandbox = sandbox_factory(config)
        except Exception:
            return _result(
                "unavailable", receipt_digest, "replay_sandbox_unavailable", original_score
            )
    try:
        smoke_report = sandbox.smoke()
        if smoke_report.image_id != runtime.container_image_digest:
            return _result(
                "unavailable", receipt_digest, "local_image_digest_does_not_match", original_score
            )
    except Exception:
        return _result(
            "unavailable", receipt_digest, "fixed_docker_isolation_unavailable", original_score
        )

    replayed: list[TaskOutcome] = []
    try:
        for _result_record, task, source in sources:
            replayed.append(
                score_coding_task_source(
                    source,
                    task,
                    sandbox=sandbox,
                    image_digest=runtime.container_image_digest,
                    task_limits=config.evaluation.task_limits,
                    deadline=time.monotonic() + config.evaluation.task_limits.max_wall_seconds,
                )
            )
    except Exception:
        return _result(
            "unavailable", receipt_digest, "offline_sandbox_execution_failed", original_score
        )

    replayed_score = sum(outcome is TaskOutcome.PASS for outcome in replayed) / len(replayed)
    original_outcomes = tuple(result.outcome for result in evaluation.task_results)
    status: ReplayStatus = "consistent" if tuple(replayed) == original_outcomes else "inconsistent"
    reason = (
        "scores_and_task_outcomes_match"
        if status == "consistent"
        else "replayed_task_outcomes_differ"
    )
    return _result(status, receipt_digest, reason, original_score, replayed_score)


def _score(evaluation: CertifiedEvaluation) -> float:
    return sum(result.outcome is TaskOutcome.PASS for result in evaluation.task_results) / len(
        evaluation.task_results
    )


def _verify_model_output_origin(
    connection: sqlite3.Connection,
    *,
    experiment_id: str,
    candidate_id: str,
    result: TaskResult,
    candidate_generation: int,
    evaluation_role: EvaluationRole,
    evaluation_source_attempt_id: str,
) -> tuple[ReplayStatus, str] | None:
    origin_attempt_id = result.code_artifact_origin_attempt_id
    origin_task_id = result.code_artifact_origin_task_id
    if origin_attempt_id is None or origin_task_id is None:
        return "history_incomplete", "model_output_origin_reference_is_missing"

    is_gate_baseline = candidate_generation == 0 and evaluation_role is EvaluationRole.GATE
    if not is_gate_baseline and (
        origin_attempt_id != evaluation_source_attempt_id or origin_task_id != result.task_id
    ):
        return "inconsistent", "model_output_origin_does_not_match_its_request"

    if is_gate_baseline:
        source_attempt = connection.execute(
            """
            SELECT experiment_id, candidate_id, role, status, task_results_json
            FROM evaluation_attempts WHERE attempt_id = ?
            """,
            (origin_attempt_id,),
        ).fetchone()
        train_certification = connection.execute(
            """
            SELECT evaluation_json, receipt_digest
            FROM certified_evaluations
            WHERE experiment_id = ? AND candidate_id = ? AND role = 'train'
              AND source_attempt_id = ?
            """,
            (experiment_id, candidate_id, origin_attempt_id),
        ).fetchone()
        if source_attempt is None or train_certification is None:
            return "history_incomplete", "model_baseline_has_no_certified_train_origin"
        if (
            str(source_attempt["experiment_id"]) != experiment_id
            or str(source_attempt["candidate_id"]) != candidate_id
            or str(source_attempt["role"]) != EvaluationRole.TRAIN.value
            or str(source_attempt["status"]) != "completed"
            or source_attempt["task_results_json"] is None
        ):
            return "inconsistent", "model_baseline_train_attempt_identity_mismatch"
        try:
            train_evaluation = CertifiedEvaluation.model_validate_json(
                str(train_certification["evaluation_json"])
            )
            train_results = tuple(
                TaskResult.model_validate(item)
                for item in json.loads(str(source_attempt["task_results_json"]))
            )
        except (ValidationError, ValueError, TypeError, json.JSONDecodeError):
            return "inconsistent", "model_baseline_train_origin_is_invalid"
        if (
            train_evaluation.role is not EvaluationRole.TRAIN
            or train_evaluation.source_attempt_id != origin_attempt_id
            or train_evaluation.receipt_digest != str(train_certification["receipt_digest"])
        ):
            return "inconsistent", "model_baseline_train_receipt_identity_mismatch"
        source_results = tuple(item for item in train_results if item.task_id == origin_task_id)
        if len(source_results) != 1:
            return "inconsistent", "model_baseline_train_task_origin_is_ambiguous"
        source = source_results[0]
        if (
            source.role is not EvaluationRole.TRAIN
            or source.code_artifact_id != result.code_artifact_id
            or source.code_artifact_sha256 != result.code_artifact_sha256
            or source.code_artifact_size_bytes != result.code_artifact_size_bytes
            or source.model_response_digest != result.model_response_digest
            or source.code_artifact_origin_attempt_id != origin_attempt_id
            or source.code_artifact_origin_task_id != origin_task_id
            or coding_task(source.task_id).logical_task_id
            != coding_task(result.task_id).logical_task_id
        ):
            return "inconsistent", "gate_baseline_does_not_reuse_its_certified_train_output"

    try:
        request = connection.execute(
            """
            SELECT status FROM provider_requests
            WHERE experiment_id = ? AND candidate_id = ? AND attempt_id = ?
              AND task_id = ?
            """,
            (experiment_id, candidate_id, origin_attempt_id, origin_task_id),
        ).fetchone()
    except sqlite3.Error:
        return "history_incomplete", "model_output_request_ledger_is_unavailable"
    if request is None:
        return "history_incomplete", "model_output_has_no_persisted_provider_request"
    if str(request["status"]) != "succeeded":
        return "inconsistent", "model_output_provider_request_did_not_succeed"
    return None


def _result(
    status: ReplayStatus,
    receipt_digest: str,
    reason: str,
    original_score: float | None = None,
    replayed_score: float | None = None,
) -> OfflineReplayResult:
    return OfflineReplayResult(
        status=status,
        receipt_digest=receipt_digest,
        reason=reason,
        original_score=original_score,
        replayed_score=replayed_score,
    )
