"""Independent SQLite worker process used by the local application."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Final

from evoagent.core.contracts import (
    BaselineProtocol,
    EvaluationMode,
    ExperimentDefinition,
    JobStatus,
)
from evoagent.core.engine import (
    CooperativeCancellation,
    EvaluationIdentityUnavailableError,
    EvolutionEngine,
    EvolutionEngineError,
    RealModeDisabledError,
)
from evoagent.core.engine_contracts import EvolutionState
from evoagent.evaluation.coding_benchmark import CodingBenchmarkEvaluator, build_real_evaluator
from evoagent.evaluation.fake import DeterministicFixtureEvaluator
from evoagent.evaluation.scorer_identity import verify_current_evaluation_identity
from evoagent.runtime.sandbox import DockerSandbox, DockerUnavailableError
from evoagent.storage.model_artifacts import ModelOutputArtifactStore
from evoagent.storage.process_supervision import is_process_tree_running
from evoagent.storage.source_bundle import (
    SourceBundleError,
    SourceBundleStore,
    launch_frozen_process,
    verify_loaded_source_bundle,
)
from evoagent.storage.sqlite_store import (
    ExperimentCheckpoint,
    JobLeaseLostError,
    SQLiteStore,
    StoredJob,
)

type RuntimeEvaluator = DeterministicFixtureEvaluator | CodingBenchmarkEvaluator
type EvaluatorFactory = Callable[
    [ExperimentDefinition, ModelOutputArtifactStore | None], RuntimeEvaluator
]

# Frozen-child diagnostic exits occupy 80-93. 0, 1, 2, 64-78 and signal-like 128+
# retain their existing meanings. Each row contains only fixed, non-sensitive enums.
type FrozenFailureFields = tuple[str, str, str, bool, bool]
_FROZEN_EXIT_DIAGNOSTICS: Final[dict[int, FrozenFailureFields]] = {
    78: ("runtime_gate_or_unknown", "guard_or_legacy", "none", False, False),
    80: ("store_open", "store_open_failure", "none", False, False),
    81: ("source_preflight", "source_preflight_failure", "none", False, False),
    82: ("identity_preflight", "identity_preflight_failure", "none", False, False),
    83: ("prior_worker_check", "prior_worker_failure", "none", False, False),
    84: ("docker_recovery", "docker_unavailable", "timeout", True, False),
    85: ("docker_recovery", "docker_unavailable", "not_found", False, True),
    86: ("docker_recovery", "docker_unavailable", "os_error", False, True),
    87: ("docker_recovery", "docker_unavailable", "other", False, False),
    88: ("docker_recovery", "docker_recovery_failure", "other", False, False),
    89: ("claim", "claim_failure", "none", False, False),
    90: ("post_claim", "runtime_failure", "none", False, False),
    91: ("worker_init", "worker_init_failure", "none", False, False),
    92: ("preclaim_store_read", "preclaim_store_read_failure", "none", False, False),
    93: ("unknown_stage", "unknown", "none", False, False),
}
_UNKNOWN_FROZEN_DIAGNOSTIC: Final[FrozenFailureFields] = (
    "unknown_bootstrap", "unknown", "none", False, False
)


def _frozen_failure_exit_code(stage: str, exc: Exception) -> int:
    """Classify by fixed stage and exception classes; never inspect exception text."""
    if stage == "docker_recovery":
        if isinstance(exc, DockerUnavailableError):
            cause = exc.__cause__
            if isinstance(cause, subprocess.TimeoutExpired):
                return 84
            if isinstance(cause, FileNotFoundError):
                return 85
            if isinstance(cause, OSError):
                return 86
            return 87
        return 88
    return {
        "store_open": 80,
        "source_preflight": 81,
        "identity_preflight": 82,
        "prior_worker_check": 83,
        "claim": 89,
        "post_claim": 90,
        "worker_init": 91,
        "preclaim_store_read": 92,
    }.get(stage, 93)


def _emit_frozen_child_diagnostic(returncode: object) -> None:
    """Log only trusted enum fields, never child stdout/stderr or exception messages."""
    code: int | None = (
        returncode if isinstance(returncode, int) and not isinstance(returncode, bool) else None
    )
    fields = _FROZEN_EXIT_DIAGNOSTICS.get(code) if code is not None else None
    phase, category, cause, timed_out, system_error = fields or _UNKNOWN_FROZEN_DIAGNOSTIC
    print(
        json.dumps(
            {
                "kind": "frozen_child_failure",
                "exit_code": code,
                "phase": phase,
                "exception_category": category,
                "cause_category": cause,
                "timed_out": timed_out,
                "system_error": system_error,
            },
            ensure_ascii=True,
            separators=(",", ":"),
            sort_keys=True,
        ),
        file=sys.stderr,
        flush=True,
    )


class WorkerRecoveryBlockedError(RuntimeError):
    """Recovery could not prove the previous process and its job containers are gone."""

    diagnostic_record = (
        "worker_recovery_status=blocked;reason=prior_execution_or_container_not_cleared;"
        "recovery=manual_reconciliation"
    )


def _worker_error_record(exc: Exception) -> str:
    diagnostic = getattr(exc, "diagnostic_record", None)
    if isinstance(diagnostic, str) and diagnostic:
        return diagnostic
    exception_type = type(exc).__name__
    if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", exception_type) is None:
        exception_type = "UnknownException"
    return json.dumps(
        {
            "kind": "worker_error",
            "category": "unexpected_exception",
            "exception_type": exception_type,
            "recovery_state": "manual_reconciliation",
        },
        ensure_ascii=True,
        separators=(",", ":"),
        sort_keys=True,
    )


def _build_evaluator(
    config: ExperimentDefinition,
    artifact_store: ModelOutputArtifactStore | None,
) -> RuntimeEvaluator:
    if config.evaluation.mode is EvaluationMode.DEMO:
        return DeterministicFixtureEvaluator()
    runtime = config.evaluation.runtime
    if runtime.container_image is None or runtime.container_image_digest is None:
        raise RealModeDisabledError("REAL experiment has no frozen local container identity")
    if artifact_store is None:
        raise RealModeDisabledError(
            "REAL evaluation requires persistent model output artifact storage"
        )
    return build_real_evaluator(
        config.evaluation.model,
        config.evaluation.task_limits,
        runtime.container_image,
        runtime.container_image_digest,
        artifact_store,
        config.evaluation.baseline_protocol,
    )


class PersistentWorker:
    """Claim durable jobs and execute the shared deterministic evolution engine."""

    def __init__(
        self,
        store: SQLiteStore,
        *,
        poll_seconds: int = 2,
        worker_id: str | None = None,
        lease_seconds: int = 30,
        allow_real: bool = False,
        evaluator_factory: EvaluatorFactory = _build_evaluator,
        frozen_job_id: str | None = None,
    ) -> None:
        if poll_seconds < 1:
            raise ValueError("poll_seconds must be at least one second")
        if lease_seconds < 3:
            raise ValueError("lease_seconds must be at least three seconds")
        self.store = store
        self.poll_seconds = poll_seconds
        self.lease_seconds = lease_seconds
        self.worker_id = worker_id or f"worker-{uuid.uuid4().hex}"
        self.allow_real = allow_real
        self.evaluator_factory = evaluator_factory
        self.frozen_job_id = frozen_job_id
        self._frozen_failure_stage = "preclaim_store_read"

    def poll_once(self) -> str | None:
        """Reconcile leases, claim one operation, and run it to a durable checkpoint."""
        if self.frozen_job_id is not None:
            self._frozen_failure_stage = "preclaim_store_read"
        job = (
            self.store.peek_job(self.frozen_job_id)
            if self.frozen_job_id is not None
            else self.store.peek_next_job(include_expired_running=True)
        )
        if job is None:
            return None
        checkpoint = self.store.get_experiment(job.experiment_id)
        if checkpoint.config.evaluation.mode is EvaluationMode.REAL:
            if self.frozen_job_id is not None:
                self._frozen_failure_stage = "identity_preflight"
            identity = checkpoint.evaluation_identity
            if (
                checkpoint.config.evaluation.baseline_protocol
                is not BaselineProtocol.MODEL_GENERATED_SHARED_CONTEXT
                or identity is None
                or identity.manifest_version != "evoagent-evaluation-identity-v4"
                or checkpoint.run_manifest is None
                or checkpoint.run_manifest.manifest_version != 5
            ):
                raise EvaluationIdentityUnavailableError("worker_dispatch_preflight")
            if self.store.database_path is None:
                raise SourceBundleError("REAL Worker requires a file-backed database")
            if self.frozen_job_id is not None:
                self._frozen_failure_stage = "source_preflight"
            bundle_path = SourceBundleStore.for_database(self.store.database_path).verify(
                digest=str(identity.source_bundle_digest),
                manifest_digest=str(identity.source_manifest_digest),
                files=identity.files,
            )
            if self.frozen_job_id is not None:
                self._frozen_failure_stage = "identity_preflight"
                verify_loaded_source_bundle(
                    expected_digest=str(identity.source_bundle_digest),
                    expected_manifest_digest=str(identity.source_manifest_digest),
                    bundle_path=bundle_path,
                )
                verify_current_evaluation_identity(
                    checkpoint.config,
                    identity,
                    phase="worker_preclaim_preflight",
                )
                self._frozen_failure_stage = "prior_worker_check"
                self._verify_prior_worker_stopped(job)
                self._frozen_failure_stage = "docker_recovery"
                self._clean_job_containers(job, checkpoint)
            elif self.allow_real:
                return self._run_frozen_child(job, checkpoint, bundle_path)

        if self.frozen_job_id is not None:
            self._frozen_failure_stage = "claim"
        self.store.reconcile_expired_jobs(experiment_id=job.experiment_id)
        self.store.heartbeat_worker(self.worker_id, os.getpid(), status="idle")
        job = self.store.claim_next_job(
            self.worker_id,
            process_id=os.getpid(),
            lease_seconds=self.lease_seconds,
            job_id=job.job_id,
        )
        if job is None:
            return None
        if self.frozen_job_id is not None:
            self._frozen_failure_stage = "post_claim"
        self._execute(job)
        return job.job_id

    def _verify_prior_worker_stopped(self, job: StoredJob) -> None:
        process_id = self.store.worker_process_id_for_job(job.job_id)
        if process_id is not None and is_process_tree_running(process_id):
            raise WorkerRecoveryBlockedError(
                "previous Worker process is still present; lease expiry is not proof of exit"
            )

    @staticmethod
    def _clean_job_containers(
        job: StoredJob,
        checkpoint: ExperimentCheckpoint,
    ) -> None:
        runtime = checkpoint.config.evaluation.runtime
        if runtime.container_image is None or runtime.container_image_digest is None:
            raise WorkerRecoveryBlockedError(
                "frozen runtime image identity is missing before container recovery"
            )
        sandbox = DockerSandbox(
            runtime.container_image,
            required_image_id=runtime.container_image_digest,
        )
        sandbox.cleanup_job_containers(job.experiment_id, job.job_id)

    def _run_frozen_child(
        self,
        job: StoredJob,
        checkpoint: ExperimentCheckpoint,
        bundle_path: Path,
    ) -> str:
        identity = checkpoint.evaluation_identity
        if identity is None or checkpoint.config.evaluation.mode is not EvaluationMode.REAL:
            raise EvaluationIdentityUnavailableError("worker_child_dispatch")
        if self.store.database_path is None:
            raise SourceBundleError("REAL Worker requires a file-backed database")
        result = launch_frozen_process(
            bundle_path=bundle_path,
            bundle_digest=str(identity.source_bundle_digest),
            manifest_digest=str(identity.source_manifest_digest),
            mode="worker",
            arguments=(
                str(self.store.database_path),
                job.job_id,
                self.worker_id,
                str(self.lease_seconds),
                "1" if self.allow_real else "0",
            ),
            env=dict(os.environ),
            timeout_seconds=checkpoint.config.budgets.max_wall_seconds + 60,
        )
        if result.returncode != 0:
            _emit_frozen_child_diagnostic(result.returncode)
            raise SourceBundleError("frozen Worker process failed closed")
        return job.job_id

    def _execute(self, job: StoredJob) -> None:
        lease = job.lease
        active_lease_seconds = self.lease_seconds

        def heartbeat(checkpoint: ExperimentCheckpoint) -> None:
            self.store.heartbeat_job(
                lease,
                lease_seconds=active_lease_seconds,
                stage_checkpoint=checkpoint.state.value,
                progress={
                    "generation": checkpoint.current_generation,
                    "phase": checkpoint.state.value,
                },
            )

        def cancellation_requested() -> bool:
            return self.store.get_job(job.job_id).status is JobStatus.CANCEL_REQUESTED

        print(f"EvoAgent worker claimed {job.job_id} for {job.experiment_id}.")
        try:
            checkpoint = self.store.get_experiment(job.experiment_id)
            config = checkpoint.config
            if config.evaluation.mode is EvaluationMode.REAL:
                if (
                    config.evaluation.baseline_protocol
                    is not BaselineProtocol.MODEL_GENERATED_SHARED_CONTEXT
                ):
                    raise EvolutionEngineError(
                        "legacy REAL experiments are read-only",
                        diagnostic_record=(
                            "evaluation_protocol_status=legacy_read_only;"
                            "phase=worker_preflight;recovery=manual_reconciliation"
                        ),
                    )
                if self.allow_real:
                    if checkpoint.evaluation_identity is None:
                        raise EvaluationIdentityUnavailableError("worker_preflight")
                    if (
                        checkpoint.evaluation_identity.manifest_version
                        != "evoagent-evaluation-identity-v4"
                        or checkpoint.run_manifest is None
                        or checkpoint.run_manifest.manifest_version != 5
                    ):
                        raise EvaluationIdentityUnavailableError(
                            "unsupported_source_bundle_identity"
                        )
                    verify_current_evaluation_identity(
                        config,
                        checkpoint.evaluation_identity,
                        phase="worker_preflight",
                    )
                    self.store.recover_running_attempts(job.experiment_id)
                else:
                    raise RealModeDisabledError(
                        "REAL evaluation is disabled; explicit opt-in is required"
                    )
            if config.evaluation.mode is EvaluationMode.REAL and self.allow_real:
                active_lease_seconds = max(
                    self.lease_seconds,
                    config.budgets.max_wall_seconds + 30,
                )
                self.store.heartbeat_job(
                    lease,
                    lease_seconds=active_lease_seconds,
                    stage_checkpoint="real_preflight",
                    progress={"phase": "real_preflight"},
                )
            artifact_store = (
                ModelOutputArtifactStore.for_database(self.store.database_path)
                if config.evaluation.mode is EvaluationMode.REAL and self.allow_real
                else None
            )
            evaluator = self.evaluator_factory(config, artifact_store)
            if (
                isinstance(evaluator, CodingBenchmarkEvaluator)
                and checkpoint.evaluation_identity is not None
            ):
                evaluator.bind_job_scope(checkpoint.experiment_id, job.job_id)
                evaluator.bind_evaluation_identity(checkpoint.evaluation_identity)
            checkpoint = EvolutionEngine(
                self.store,
                evaluator=evaluator,
                allow_real=self.allow_real,
            ).run(
                job.experiment_id,
                on_checkpoint=heartbeat,
                should_cancel=cancellation_requested,
                lease=lease,
            )
            if checkpoint.state is EvolutionState.COMPLETED:
                self.store.complete_job(lease)
                print(f"EvoAgent worker completed {job.job_id}.")
            else:
                self.store.fail_job(lease, "UnexpectedEngineState")
                print(f"EvoAgent worker stopped {job.job_id} in an unexpected state.")
        except CooperativeCancellation:
            try:
                self.store.cancel_job(lease)
            except JobLeaseLostError:
                print(f"EvoAgent worker lost the lease for {job.job_id} during cancellation.")
                return
            print(f"EvoAgent worker cancelled {job.job_id} at a persisted checkpoint.")
        except JobLeaseLostError:
            print(f"EvoAgent worker lost the lease for {job.job_id}; execution stopped.")
        except Exception as exc:
            error_record = _worker_error_record(exc)
            try:
                self.store.fail_job(lease, error_record)
            except JobLeaseLostError:
                print(f"EvoAgent worker lost the lease for {job.job_id}; execution stopped.")
                return
            print(f"EvoAgent worker failed {job.job_id}: {error_record}.")

    def run_forever(self) -> None:
        print(f"EvoAgent worker {self.worker_id} polling every {self.poll_seconds}s.")
        try:
            while True:
                self.poll_once()
                time.sleep(self.poll_seconds)
        except KeyboardInterrupt:
            pass
        finally:
            self.store.heartbeat_worker(
                self.worker_id,
                os.getpid(),
                status="stopped",
            )
            print("EvoAgent worker stopped.")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Poll the local EvoAgent SQLite job queue.")
    parser.add_argument("--db", type=Path, default=Path(".evoagent/evoagent.sqlite3"))
    parser.add_argument("--poll-seconds", type=int, choices=range(1, 61), default=2)
    return parser


def main() -> int:
    args = _parser().parse_args()
    with SQLiteStore(args.db) as store:
        PersistentWorker(
            store,
            poll_seconds=args.poll_seconds,
            allow_real=os.environ.get("EVOAGENT_ALLOW_REAL") == "1",
        ).run_forever()
    return 0


def run_frozen_job(
    database_path: str,
    job_id: str,
    worker_id: str,
    lease_seconds: str,
    real_authorized: str,
) -> int:
    """Execute one job after the bundle bootstrap verified isolated module origins."""
    if os.environ.get("EVOAGENT_FROZEN_RUNTIME") != "1":
        return 78
    if real_authorized != "1":
        return 78
    stage = "store_open"
    worker: PersistentWorker | None = None
    try:
        with SQLiteStore(database_path) as store:
            stage = "worker_init"
            worker = PersistentWorker(
                store,
                worker_id=worker_id,
                lease_seconds=int(lease_seconds),
                allow_real=True,
                frozen_job_id=job_id,
            )
            claimed = worker.poll_once()
    except Exception as exc:
        return _frozen_failure_exit_code(
            worker._frozen_failure_stage if worker is not None else stage, exc
        )
    return 0 if claimed in {None, job_id} else 78


if __name__ == "__main__":
    raise SystemExit(main())
