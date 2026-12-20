"""Content-addressed identity for the coding scorer and frozen scoring inputs."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Literal

from evoagent.core.contracts import (
    EVALUATION_IDENTITY_SOURCE_FILES_V2,
    EVALUATION_IDENTITY_SOURCE_FILES_V3,
    EvaluationIdentityManifest,
    ExperimentDefinition,
    ScorerIdentity,
    ScorerSourceFile,
)
from evoagent.core.hashing import canonical_sha256
from evoagent.evaluation.coding_tasks import (
    CODING_SCORER_VERSION,
    coding_task,
    frozen_public_task_contexts,
)
from evoagent.storage.source_bundle import (
    SourceBundleError,
    SourceBundlePayload,
    verify_active_bundle,
)

SCORER_MANIFEST_VERSION: Literal["evoagent-scorer-source-manifest-v1"] = (
    "evoagent-scorer-source-manifest-v1"
)
SCORER_SOURCE_FILES = (
    "evoagent/core/contracts.py",
    "evoagent/evaluation/coding_benchmark.py",
    "evoagent/evaluation/coding_tasks.py",
    "evoagent/evaluation/execution.py",
    "evoagent/evaluation/scoring.py",
    "evoagent/runtime/sandbox.py",
)

# Version 2 is retained for validating historical manifests. Version 3 adds
# budget, candidate contract, and split logic to the fixed working-tree source set.
EVALUATION_SOURCE_FILES_V2 = EVALUATION_IDENTITY_SOURCE_FILES_V2
EVALUATION_SOURCE_FILES = EVALUATION_IDENTITY_SOURCE_FILES_V3
EVALUATION_IDENTITY_VERSION: Literal["evoagent-evaluation-identity-v3"] = (
    "evoagent-evaluation-identity-v3"
)
FROZEN_BUNDLE_IDENTITY_VERSION: Literal["evoagent-evaluation-identity-v4"] = (
    "evoagent-evaluation-identity-v4"
)


class EvaluationIdentityMismatchError(RuntimeError):
    """A frozen evaluation identity no longer matches the current implementation."""

    def __init__(
        self,
        *,
        phase: str,
        frozen_digest: str,
        current_digest: str,
        category: str = "identity_drift",
    ) -> None:
        self.phase = phase
        self.frozen_digest = frozen_digest
        self.current_digest = current_digest
        self.diagnostic_record = (
            f"evaluation_identity_status=mismatch;category={category};"
            f"phase={phase};frozen={frozen_digest};current={current_digest};"
            "recovery=manual_reconciliation"
        )
        super().__init__("frozen evaluation identity does not match the working tree")


def build_scorer_identity(
    config: ExperimentDefinition,
    *,
    source_root: str | Path | None = None,
) -> ScorerIdentity:
    """Hash working-tree bytes and the scoring-relevant frozen experiment settings.

    This deliberately reads the current source files instead of consulting Git HEAD,
    so uncommitted edits produce a distinct scorer identity. The manifest covers the
    complete bytes of each listed module plus task IDs/digests, scorer/evaluator IDs,
    runtime image identity, and task resource limits.
    """
    root = (
        Path(source_root).expanduser().resolve()
        if source_root is not None
        else Path(__file__).resolve().parents[2]
    )
    files: list[ScorerSourceFile] = []
    for relative_path in SCORER_SOURCE_FILES:
        path = root / Path(relative_path)
        resolved = path.resolve(strict=True)
        resolved.relative_to(root)
        content = resolved.read_bytes()
        files.append(
            ScorerSourceFile(
                path=relative_path,
                source_digest=f"sha256:{hashlib.sha256(content).hexdigest()}",
                byte_length=len(content),
            )
        )

    evaluation = config.evaluation
    scoring_config_digest = canonical_sha256(
        {
            "scorer_version": CODING_SCORER_VERSION,
            "dataset_id": config.dataset.dataset_id,
            "dataset_revision": config.dataset.revision,
            "tasks": [task.model_dump(mode="json") for task in config.dataset.tasks],
            "evaluator": evaluation.evaluator.model_dump(mode="json"),
            "runtime": evaluation.runtime.model_dump(mode="json"),
            "task_limits": evaluation.task_limits.model_dump(mode="json"),
        }
    )
    manifest_body = {
        "manifest_version": SCORER_MANIFEST_VERSION,
        "files": [item.model_dump(mode="json") for item in files],
        "evaluation_config_digest": scoring_config_digest,
    }
    return ScorerIdentity(
        manifest_version=SCORER_MANIFEST_VERSION,
        files=tuple(files),
        evaluation_config_digest=scoring_config_digest,
        digest=canonical_sha256(manifest_body),
    )


def build_evaluation_identity(
    config: ExperimentDefinition,
    *,
    source_bundle: SourceBundlePayload | None = None,
    source_root: str | Path | None = None,
) -> EvaluationIdentityManifest:
    """Build a new bundle identity or a legacy v3 fixture identity.

    Runtime experiment creation passes the already-published source bundle. Omitting it
    retains the v3 helper for legacy tests and historical compatibility only.
    """
    root = (
        Path(source_root).expanduser().resolve()
        if source_root is not None
        else Path(__file__).resolve().parents[2]
    )
    if source_bundle is not None:
        return _build_bundle_identity(config, source_bundle)

    files = _source_file_identities(root, EVALUATION_SOURCE_FILES)
    protocol = config.evaluation.baseline_protocol
    task_ids = tuple(task.task_id for task in config.dataset.tasks)
    public_contexts = frozen_public_task_contexts(task_ids, protocol)
    public_context_payload = [item.model_dump(mode="json") for item in public_contexts]
    public_context_digest = canonical_sha256(public_context_payload)
    evaluation_config_digest = _evaluation_config_digest(
        config,
        public_context_digest,
        EVALUATION_IDENTITY_VERSION,
    )
    body = {
        "manifest_version": EVALUATION_IDENTITY_VERSION,
        "files": [item.model_dump(mode="json") for item in files],
        "evaluation_config_digest": evaluation_config_digest,
        "public_context_digest": public_context_digest,
        "public_task_contexts": public_context_payload,
    }
    return EvaluationIdentityManifest(
        manifest_version=EVALUATION_IDENTITY_VERSION,
        files=files,
        evaluation_config_digest=evaluation_config_digest,
        public_context_digest=public_context_digest,
        public_task_contexts=public_contexts,
        digest=canonical_sha256(body),
    )


def _build_bundle_identity(
    config: ExperimentDefinition,
    source_bundle: SourceBundlePayload,
) -> EvaluationIdentityManifest:
    protocol = config.evaluation.baseline_protocol
    task_ids = tuple(task.task_id for task in config.dataset.tasks)
    public_contexts = frozen_public_task_contexts(task_ids, protocol)
    public_context_payload = [item.model_dump(mode="json") for item in public_contexts]
    public_context_digest = canonical_sha256(public_context_payload)
    files = source_bundle.files
    evaluation_config_digest = _evaluation_config_digest(
        config,
        public_context_digest,
        FROZEN_BUNDLE_IDENTITY_VERSION,
        source_bundle_digest=source_bundle.digest,
        source_manifest_digest=source_bundle.manifest_digest,
        source_bundle_ref=source_bundle.reference,
    )
    body = {
        "manifest_version": FROZEN_BUNDLE_IDENTITY_VERSION,
        "files": [item.model_dump(mode="json") for item in files],
        "evaluation_config_digest": evaluation_config_digest,
        "public_context_digest": public_context_digest,
        "public_task_contexts": public_context_payload,
        "source_bundle_digest": source_bundle.digest,
        "source_manifest_digest": source_bundle.manifest_digest,
        "source_bundle_ref": source_bundle.reference,
    }
    return EvaluationIdentityManifest(
        manifest_version=FROZEN_BUNDLE_IDENTITY_VERSION,
        files=files,
        evaluation_config_digest=evaluation_config_digest,
        public_context_digest=public_context_digest,
        public_task_contexts=public_contexts,
        source_bundle_digest=source_bundle.digest,
        source_manifest_digest=source_bundle.manifest_digest,
        source_bundle_ref=source_bundle.reference,
        digest=canonical_sha256(body),
    )


def verify_evaluation_identity_binding(
    config: ExperimentDefinition,
    identity: EvaluationIdentityManifest,
) -> None:
    """Verify frozen task/config/context binding without reading current source bytes."""
    context_digest = canonical_sha256(
        [item.model_dump(mode="json") for item in identity.public_task_contexts]
    )
    expected_logical_task_ids = tuple(
        sorted({coding_task(task.task_id).logical_task_id for task in config.dataset.tasks})
    )
    actual_logical_task_ids = tuple(
        item.logical_task_id for item in identity.public_task_contexts
    )
    bundle_fields: dict[str, str] = {}
    if identity.manifest_version == FROZEN_BUNDLE_IDENTITY_VERSION:
        if (
            identity.source_bundle_digest is None
            or identity.source_manifest_digest is None
            or identity.source_bundle_ref is None
        ):
            raise ValueError("source-bundle identity fields are incomplete")
        bundle_fields = {
            "source_bundle_digest": identity.source_bundle_digest,
            "source_manifest_digest": identity.source_manifest_digest,
            "source_bundle_ref": identity.source_bundle_ref,
        }
    if (
        identity.public_context_digest != context_digest
        or actual_logical_task_ids != expected_logical_task_ids
        or identity.evaluation_config_digest
        != _evaluation_config_digest(
            config,
            context_digest,
            identity.manifest_version,
            **bundle_fields,
        )
    ):
        raise ValueError("frozen evaluation identity does not match its experiment config")


def verify_current_evaluation_identity(
    config: ExperimentDefinition,
    frozen_identity: EvaluationIdentityManifest,
    *,
    phase: str,
    source_root: str | Path | None = None,
) -> None:
    """Fail closed when the current working tree differs from the experiment identity."""
    if frozen_identity.manifest_version == FROZEN_BUNDLE_IDENTITY_VERSION:
        if (
            frozen_identity.source_bundle_digest is None
            or frozen_identity.source_manifest_digest is None
        ):
            raise EvaluationIdentityMismatchError(
                phase=phase,
                frozen_digest=frozen_identity.digest,
                current_digest="sha256:" + "0" * 64,
            )
        try:
            verify_active_bundle(
                expected_digest=frozen_identity.source_bundle_digest,
                expected_manifest_digest=frozen_identity.source_manifest_digest,
            )
        except SourceBundleError as exc:
            raise EvaluationIdentityMismatchError(
                phase=phase,
                frozen_digest=frozen_identity.digest,
                current_digest="unavailable",
                category="source_bundle_integrity",
            ) from exc
        return
    current = build_evaluation_identity(config, source_root=source_root)
    if current.digest == frozen_identity.digest:
        return
    raise EvaluationIdentityMismatchError(
        phase=phase,
        frozen_digest=frozen_identity.digest,
        current_digest=current.digest,
    )


def _source_file_identities(
    root: Path,
    relative_paths: tuple[str, ...],
) -> tuple[ScorerSourceFile, ...]:
    files: list[ScorerSourceFile] = []
    for relative_path in relative_paths:
        path = root / Path(relative_path)
        resolved = path.resolve(strict=True)
        resolved.relative_to(root)
        content = resolved.read_bytes()
        files.append(
            ScorerSourceFile(
                path=relative_path,
                source_digest=f"sha256:{hashlib.sha256(content).hexdigest()}",
                byte_length=len(content),
            )
        )
    return tuple(files)


def _evaluation_config_digest(
    config: ExperimentDefinition,
    public_context_digest: str,
    manifest_version: str,
    *,
    source_bundle_digest: str | None = None,
    source_manifest_digest: str | None = None,
    source_bundle_ref: str | None = None,
) -> str:
    evaluation = config.evaluation
    payload: dict[str, object] = {
            "identity_version": manifest_version,
            "protocol": evaluation.baseline_protocol.value,
            "mode": evaluation.mode.value,
            "model": evaluation.model.model_dump(mode="json"),
            "dataset_id": config.dataset.dataset_id,
            "dataset_revision": config.dataset.revision,
            "dataset_digest": config.dataset.content_digest,
            "evaluator": evaluation.evaluator.model_dump(mode="json"),
            "runtime": evaluation.runtime.model_dump(mode="json"),
            "task_limits": evaluation.task_limits.model_dump(mode="json"),
            "evaluation_seed": evaluation.evaluation_seed,
            "public_context_digest": public_context_digest,
        }
    if manifest_version == FROZEN_BUNDLE_IDENTITY_VERSION:
        if not source_bundle_digest or not source_manifest_digest or not source_bundle_ref:
            raise ValueError("bundle evaluation identity requires all source bundle fields")
        payload.update(
            {
                "source_bundle_digest": source_bundle_digest,
                "source_manifest_digest": source_manifest_digest,
                "source_bundle_ref": source_bundle_ref,
            }
        )
    return canonical_sha256(payload)
