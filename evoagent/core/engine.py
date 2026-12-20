"""Persistent deterministic evolution state machine with Hill Climb and PPC."""

from __future__ import annotations

import hashlib
import os
import tempfile
from collections.abc import Callable
from pathlib import Path
from time import monotonic
from typing import Any, Literal, cast

from evoagent.analysis import analyze_training_feedback, classify_task_failure
from evoagent.core.budgets import (
    budget_stop_reason,
    remaining_wall_seconds,
    summarize_usage,
)
from evoagent.core.config import (
    build_frozen_evaluation_contract,
    build_run_manifest,
)
from evoagent.core.contracts import (
    BaselineProtocol,
    CandidateStatus,
    CertifiedEvaluation,
    EvaluationAttempt,
    EvaluationMode,
    EvaluationRole,
    ExperimentDefinition,
    PPCOptions,
    ProviderFailureCategory,
    ProviderRequestStatus,
    StrategyId,
    TaskFixture,
    TaskResult,
    TraceEvent,
    TraceProvenance,
    UnknownTokenPolicy,
)
from evoagent.core.engine_contracts import (
    EVOLUTION_TRANSITIONS,
    CandidateDecision,
    CandidateFile,
    CandidateGitSnapshotRecord,
    CandidateVersion,
    EvolutionState,
    FixtureBehavior,
    PPCProbeEvidence,
    StrategyContext,
    StrategyParent,
    TrainingFeedback,
    TrainLesson,
)
from evoagent.core.hashing import (
    canonical_sha256,
    run_manifest_hash,
    score_comparability_key,
)
from evoagent.core.mutation import (
    CandidateDiffSummary,
    candidate_diff_summary,
    default_candidate_file_path,
    validate_candidate_changes,
)
from evoagent.evaluation.coding_benchmark import CodingBenchmarkEvaluator
from evoagent.evaluation.execution import EvaluationDeadlineExceeded, EvaluatorProcessRunner
from evoagent.evaluation.fake import (
    DeterministicFixtureEvaluator,
    EvaluationExecutionError,
    score_task_results,
)
from evoagent.evaluation.receipts import certified_receipt_digest
from evoagent.evaluation.scorer_identity import (
    build_evaluation_identity,
    verify_current_evaluation_identity,
)
from evoagent.evaluation.splits import FrozenDatasetSplits
from evoagent.storage.candidate_git import (
    CandidateGitStore,
    CandidateSnapshotError,
    SnapshotState,
)
from evoagent.storage.source_bundle import SourceBundleStore
from evoagent.storage.sqlite_store import (
    CandidateRecord,
    ExperimentCheckpoint,
    JobLease,
    JobLeaseLostError,
    ProviderRequestLimitExceeded,
    ProviderTokenBudgetExceeded,
    SQLiteStore,
    StoredCertification,
    StoreIntegrityError,
)
from evoagent.strategies.hill_climb import HillClimbStrategy, OptimizationStrategy
from evoagent.strategies.ppc import PPCStrategy


class EvolutionEngineError(RuntimeError):
    """An evolution run could not continue safely."""

    def __init__(self, message: str, *, diagnostic_record: str | None = None) -> None:
        super().__init__(message)
        self.diagnostic_record = diagnostic_record


class EvaluationIdentityUnavailableError(EvolutionEngineError):
    """A new REAL run has no immutable evaluation identity to execute against."""

    def __init__(self, phase: str) -> None:
        super().__init__(
            "new REAL execution requires a frozen evaluation identity",
            diagnostic_record=(
                "evaluation_identity_status=missing;category=stored_identity_missing;"
                f"phase={phase};recovery=manual_reconciliation"
            ),
        )


class UnsupportedStrategyError(EvolutionEngineError):
    """The configured strategy does not match an implemented strategy path."""


class RealModeDisabledError(EvolutionEngineError):
    """A REAL experiment was submitted while the live-evaluation gate is closed."""


class AttemptBudgetExceeded(EvolutionEngineError):
    """A configured evaluation resource budget has been consumed or is unknown."""


class SimulatedInterruption(EvolutionEngineError):
    """Test hook used to model a process interruption at a durable boundary."""


class CooperativeCancellation(EvolutionEngineError):
    """Raised when a durable job is cancelled between persisted engine stages."""


class _SQLiteProviderRequestTracker:
    """Tie evaluator request callbacks to one durable attempt without exposing secrets."""

    def __init__(
        self,
        store: SQLiteStore,
        experiment_id: str,
        candidate_id: str,
        attempt_id: str,
    ) -> None:
        self.store = store
        self.experiment_id = experiment_id
        self.candidate_id = candidate_id
        self.attempt_id = attempt_id

    def reserve(
        self,
        task_id: str,
        role: EvaluationRole,
        *,
        input_token_reserve: int,
        output_token_limit: int,
    ) -> str:
        try:
            return self.store.reserve_provider_request(
                self.experiment_id,
                self.candidate_id,
                self.attempt_id,
                task_id,
                role,
                input_token_reserve=input_token_reserve,
                output_token_limit=output_token_limit,
            )
        except ProviderRequestLimitExceeded as exc:
            raise EvaluationExecutionError(
                "provider request budget is exhausted",
                retryable=False,
                diagnostic_record="provider_request_status=budget_exhausted",
            ) from exc
        except ProviderTokenBudgetExceeded as exc:
            raise EvaluationExecutionError(
                "provider request cannot fit the remaining token reserve",
                retryable=False,
                diagnostic_record="provider_token_budget_status=preflight_rejected",
            ) from exc

    def mark_dispatched(self, request_id: str) -> None:
        self.store.mark_provider_request_dispatched(request_id)

    def settle(
        self,
        request_id: str,
        *,
        status: ProviderRequestStatus,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        failure_category: ProviderFailureCategory | None = None,
        http_status: int | None = None,
        outcome_unknown: bool = False,
    ) -> None:
        self.store.settle_provider_request(
            request_id,
            status=status,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            failure_category=failure_category,
            http_status=http_status,
            outcome_unknown=outcome_unknown,
        )


def _diagnostic_record(exc: BaseException) -> str | None:
    value = getattr(exc, "diagnostic_record", None)
    return value if isinstance(value, str) and value else None


def _public_failure_reason(exc: BaseException) -> str:
    safe_reason = getattr(exc, "safe_status_reason", None)
    if isinstance(safe_reason, str) and safe_reason:
        return safe_reason
    return _diagnostic_record(exc) or type(exc).__name__


def _candidate_repository_root_for_database(database_path: Path) -> Path:
    adjacent_root = database_path.parent / ".cand"
    if os.name != "nt" or _fits_windows_git_paths(adjacent_root):
        return adjacent_root

    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data is None:
        local_app_data = str(Path.home() / "AppData" / "Local")
    local_root = Path(local_app_data)
    if not local_root.is_absolute() or str(local_root).startswith(("\\\\", "//")):
        raise EvolutionEngineError("candidate snapshots require a local absolute storage path")
    database_key = hashlib.sha256(
        os.path.normcase(str(database_path)).encode("utf-8")
    ).hexdigest()[:24]
    fallback_root = local_root / "EvoAgent" / database_key
    if not _fits_windows_git_paths(fallback_root):
        raise EvolutionEngineError("local candidate snapshot path is too long for Windows Git")
    return fallback_root


def _fits_windows_git_paths(root: Path) -> bool:
    repository = root / f"experiment-{'0' * 32}"
    longest_git_paths = (
        repository / ".git" / "config",
        repository / ".git" / "objects" / "ff" / ("f" * 38),
    )
    return all(
        len(str(path).encode("utf-16-le")) // 2 <= 255 for path in longest_git_paths
    )


class EvolutionEngine:
    """Run one persistent, single-frontier Hill Climb or PPC experiment."""

    def __init__(
        self,
        store: SQLiteStore,
        *,
        strategy: OptimizationStrategy | None = None,
        evaluator: DeterministicFixtureEvaluator | CodingBenchmarkEvaluator | None = None,
        candidate_repository_root: str | Path | None = None,
        allow_real: bool = False,
    ) -> None:
        self.store = store
        self.strategy = strategy
        self.evaluator = evaluator or DeterministicFixtureEvaluator()
        self.allow_real = allow_real
        self._evaluation_runner: EvaluatorProcessRunner | None = None
        self._temporary_candidate_root: tempfile.TemporaryDirectory[str] | None = None
        if candidate_repository_root is not None:
            candidate_root = Path(candidate_repository_root)
        elif store.database_path is not None:
            candidate_root = _candidate_repository_root_for_database(store.database_path)
        else:
            self._temporary_candidate_root = tempfile.TemporaryDirectory(
                prefix="evoagent-candidate-repos-"
            )
            candidate_root = Path(self._temporary_candidate_root.name)
        self.candidate_git = CandidateGitStore(candidate_root)

    def create_experiment(self, config: ExperimentDefinition) -> str:
        self._require_supported_strategy(config)
        if config.evaluation.mode is EvaluationMode.REAL and (
            config.evaluation.baseline_protocol
            is not BaselineProtocol.MODEL_GENERATED_SHARED_CONTEXT
        ):
            raise ValueError("new REAL experiments require the v2 shared-context protocol")
        if config.evaluation.mode is EvaluationMode.DEMO and (
            config.evaluation.baseline_protocol is not BaselineProtocol.REFERENCE
        ):
            raise ValueError("DEMO experiments use the deterministic reference baseline")
        if (
            config.evaluation.mode is EvaluationMode.REAL
            and config.evaluation.runtime.container_image_digest is None
        ):
            raise ValueError("REAL experiments must freeze a local Docker image digest")
        evaluation_identity = None
        if config.evaluation.mode is EvaluationMode.REAL:
            if self.store.database_path is None:
                raise EvaluationIdentityUnavailableError("engine_experiment_creation")
            source_root = Path(__file__).resolve().parents[2]
            source_bundle = SourceBundleStore.for_database(
                self.store.database_path
            ).build_and_publish(source_root)
            evaluation_identity = build_evaluation_identity(
                config,
                source_bundle=source_bundle,
            )
        if config.evaluation.mode is EvaluationMode.REAL and evaluation_identity is None:
            raise EvaluationIdentityUnavailableError("engine_experiment_creation")
        manifest = build_run_manifest(config, evaluation_identity)
        return self.store.create_experiment(
            config,
            run_manifest_hash(manifest),
            score_comparability_key(manifest.evaluation_contract),
            evaluation_identity=evaluation_identity,
            run_manifest=manifest if evaluation_identity is not None else None,
        )

    def run(
        self,
        experiment_id: str,
        *,
        interrupt_after_certifications: int | None = None,
        on_checkpoint: Callable[[ExperimentCheckpoint], None] | None = None,
        should_cancel: Callable[[], bool] | None = None,
        lease: JobLease | None = None,
    ) -> ExperimentCheckpoint:
        """Run or resume at persisted checkpoints, optionally honoring worker controls."""
        if interrupt_after_certifications is not None and interrupt_after_certifications < 1:
            raise ValueError("interrupt_after_certifications must be positive")
        try:
            with self.store.enforce_job_lease(lease):
                try:
                    checkpoint = self.store.get_experiment(experiment_id)
                    if checkpoint.config.evaluation.mode is EvaluationMode.REAL:
                        if not self.allow_real:
                            raise RealModeDisabledError(
                                "REAL evaluation is disabled; explicit opt-in is required"
                            )
                        if (
                            checkpoint.config.evaluation.baseline_protocol
                            is not BaselineProtocol.MODEL_GENERATED_SHARED_CONTEXT
                        ):
                            raise EvaluationIdentityUnavailableError(
                                "unsupported_baseline_protocol"
                            )
                        self._verify_experiment_identity(checkpoint, "engine_preflight")
                        frozen_identity = checkpoint.evaluation_identity
                        if frozen_identity is None:
                            raise EvaluationIdentityUnavailableError("engine_preflight")
                        if (
                            frozen_identity.manifest_version
                            != "evoagent-evaluation-identity-v4"
                            or checkpoint.run_manifest is None
                            or checkpoint.run_manifest.manifest_version != 5
                        ):
                            raise EvaluationIdentityUnavailableError("unsupported_identity_version")
                        self.store.recover_running_attempts(experiment_id)
                        if isinstance(self.evaluator, CodingBenchmarkEvaluator):
                            self.evaluator.bind_evaluation_identity(
                                frozen_identity,
                                identity_validator=lambda phase: verify_current_evaluation_identity(
                                    checkpoint.config,
                                    frozen_identity,
                                    phase=phase,
                                ),
                            )
                        if self.store.has_outcome_unknown_provider_requests(experiment_id):
                            raise AttemptBudgetExceeded(
                                "a provider request has an unknown outcome; resume is blocked "
                                "pending manual reconciliation",
                                diagnostic_record=(
                                    "provider_request_status=outcome_unknown; "
                                    "safe_resume_blocked"
                                ),
                            )
                        if self.store.has_dispatched_requests_on_failed_attempts(
                            experiment_id
                        ):
                            raise AttemptBudgetExceeded(
                                "a stopped attempt already dispatched a provider request; "
                                "resume is blocked pending manual reconciliation",
                                diagnostic_record=(
                                    "provider_request_status=dispatch_result_persisted; "
                                    "safe_resume_blocked"
                                ),
                            )
                        if not isinstance(self.evaluator, CodingBenchmarkEvaluator):
                            raise UnsupportedStrategyError(
                                "REAL experiments require the pinned coding evaluator"
                            )
                        if (
                            self.evaluator.baseline_protocol
                            is not checkpoint.config.evaluation.baseline_protocol
                        ):
                            raise UnsupportedStrategyError(
                                "REAL evaluator baseline protocol differs from the frozen config"
                            )
                        self.evaluator.validate_ready(checkpoint.config.dataset.tasks)
                    elif isinstance(self.evaluator, CodingBenchmarkEvaluator):
                        raise UnsupportedStrategyError(
                            "coding evaluator cannot run a DEMO experiment"
                        )
                except Exception as exc:
                    diagnostic_record = _diagnostic_record(exc)
                    checkpoint = self.store.get_experiment(experiment_id)
                    if (
                        diagnostic_record is not None
                        and checkpoint.state
                        not in {EvolutionState.COMPLETED, EvolutionState.FAILED}
                    ):
                        self.store.fail_experiment(
                            experiment_id,
                            _public_failure_reason(exc),
                        )
                    raise
                return self._run_with_error_handling(
                    experiment_id,
                    interrupt_after_certifications,
                    on_checkpoint,
                    should_cancel,
                )
        finally:
            self._close_evaluation_runner()

    def _run_with_error_handling(
        self,
        experiment_id: str,
        interrupt_after_certifications: int | None,
        on_checkpoint: Callable[[ExperimentCheckpoint], None] | None,
        should_cancel: Callable[[], bool] | None,
    ) -> ExperimentCheckpoint:
        try:
            checkpoint = self._prepare_run(experiment_id)
            if checkpoint.state in {EvolutionState.COMPLETED, EvolutionState.FAILED}:
                return checkpoint
            return self._run_until_terminal(
                experiment_id,
                interrupt_after_certifications,
                on_checkpoint,
                should_cancel,
            )
        except CooperativeCancellation:
            checkpoint = self.store.get_experiment(experiment_id)
            if checkpoint.state not in {
                EvolutionState.INITIALIZED,
                EvolutionState.INTERRUPTED,
                EvolutionState.FAILED,
                EvolutionState.COMPLETED,
                EvolutionState.RECORDED,
            }:
                self.store.mark_interrupted(experiment_id, checkpoint.state)
            raise
        except SimulatedInterruption:
            checkpoint = self.store.get_experiment(experiment_id)
            self.store.mark_interrupted(experiment_id, checkpoint.state)
            raise
        except JobLeaseLostError:
            raise
        except AttemptBudgetExceeded as exc:
            self.store.fail_experiment(experiment_id, str(exc))
            raise
        except Exception as exc:
            checkpoint = self.store.get_experiment(experiment_id)
            if checkpoint.state not in {EvolutionState.COMPLETED, EvolutionState.FAILED}:
                self.store.fail_experiment(
                    experiment_id,
                    _public_failure_reason(exc),
                )
            raise

    def _prepare_run(self, experiment_id: str) -> ExperimentCheckpoint:
        checkpoint = self.store.get_experiment(experiment_id)
        self._require_supported_strategy(checkpoint.config)
        if checkpoint.state is EvolutionState.FAILED:
            raise EvolutionEngineError(checkpoint.last_error or "experiment has failed")
        if checkpoint.state is EvolutionState.COMPLETED:
            return checkpoint
        self.store.recover_running_attempts(experiment_id)
        if checkpoint.state is EvolutionState.INTERRUPTED:
            if checkpoint.resume_state is None:
                raise StoreIntegrityError("interrupted experiment has no resume checkpoint")
            self._transition(
                checkpoint,
                checkpoint.resume_state,
                payload={"recovered": True},
            )
        return self.store.get_experiment(experiment_id)

    def _run_until_terminal(
        self,
        experiment_id: str,
        interrupt_after_certifications: int | None,
        on_checkpoint: Callable[[ExperimentCheckpoint], None] | None,
        should_cancel: Callable[[], bool] | None,
    ) -> ExperimentCheckpoint:
        created_certifications = 0
        while True:
            checkpoint = self.store.get_experiment(experiment_id)
            if checkpoint.state is EvolutionState.COMPLETED:
                return checkpoint
            if checkpoint.state is EvolutionState.FAILED:
                raise EvolutionEngineError(checkpoint.last_error or "experiment has failed")
            if on_checkpoint is not None:
                on_checkpoint(checkpoint)
            if (
                should_cancel is not None
                and should_cancel()
                and checkpoint.state is not EvolutionState.RECORDED
            ):
                raise CooperativeCancellation("run cancelled at a persisted checkpoint")
            created_certifications += self._advance(
                checkpoint,
                interrupt_after_certifications,
                created_certifications,
            )

    def _advance(
        self,
        checkpoint: ExperimentCheckpoint,
        interrupt_after_certifications: int | None,
        created_certifications: int,
    ) -> int:
        state = checkpoint.state
        if state is EvolutionState.INITIALIZED:
            self._transition(checkpoint, EvolutionState.BASELINING)
        elif state is EvolutionState.BASELINING:
            return self._process_baseline(checkpoint, interrupt_after_certifications)
        elif state is EvolutionState.ANALYZING:
            self._process_analysis(checkpoint)
        elif state is EvolutionState.PROPOSING:
            destination = self._propose(checkpoint)
            self._transition(checkpoint, destination)
        elif state is EvolutionState.PROBING:
            self._probe(checkpoint)
            self._transition(checkpoint, EvolutionState.COMPOSING)
        elif state is EvolutionState.COMPOSING:
            self._compose(checkpoint)
            self._transition(checkpoint, EvolutionState.VALIDATING)
        elif state is EvolutionState.VALIDATING:
            self._validate_candidates(checkpoint)
            self._transition(checkpoint, EvolutionState.EVALUATING)
        elif state is EvolutionState.EVALUATING:
            return self._process_evaluation(
                checkpoint,
                interrupt_after_certifications,
                created_certifications,
            )
        elif state is EvolutionState.DECIDING:
            self._decide(checkpoint)
        elif state is EvolutionState.RECORDED:
            self._process_recorded(checkpoint)
        elif state is EvolutionState.NEXT_GENERATION:
            return self._process_next_generation(
                checkpoint,
                interrupt_after_certifications,
                created_certifications,
            )
        else:
            raise StoreIntegrityError(f"unexpected resumable state: {state.value}")
        return 0

    @staticmethod
    def _verify_experiment_identity(
        checkpoint: ExperimentCheckpoint,
        phase: str,
    ) -> None:
        if checkpoint.config.evaluation.mode is not EvaluationMode.REAL:
            return
        if (
            checkpoint.config.evaluation.baseline_protocol
            is not BaselineProtocol.MODEL_GENERATED_SHARED_CONTEXT
        ):
            raise UnsupportedStrategyError(
                "legacy REAL experiments are read-only",
                diagnostic_record=(
                    "evaluation_protocol_status=legacy_read_only;"
                    f"phase={phase};recovery=manual_reconciliation"
                ),
            )
        if checkpoint.evaluation_identity is None:
            raise EvaluationIdentityUnavailableError(phase)
        verify_current_evaluation_identity(
            checkpoint.config,
            checkpoint.evaluation_identity,
            phase=phase,
        )

    def _process_baseline(
        self,
        checkpoint: ExperimentCheckpoint,
        interrupt_after_certifications: int | None,
    ) -> int:
        created = self._baseline(checkpoint)
        self._maybe_interrupt(created, interrupt_after_certifications)
        return created

    def _process_analysis(self, checkpoint: ExperimentCheckpoint) -> None:
        feedback = self._training_feedback(checkpoint)
        self._transition(
            checkpoint,
            EvolutionState.PROPOSING,
            payload={
                "feedback_role": EvaluationRole.TRAIN.value,
                "passed_count": feedback.passed_count,
                "task_count": feedback.task_count,
            },
        )

    def _process_evaluation(
        self,
        checkpoint: ExperimentCheckpoint,
        interrupt_after_certifications: int | None,
        created_certifications: int,
    ) -> int:
        created = self._evaluate_candidates(
            checkpoint,
            interrupt_after_certifications,
            created_certifications,
        )
        self._transition(checkpoint, EvolutionState.DECIDING)
        return created

    def _process_recorded(self, checkpoint: ExperimentCheckpoint) -> None:
        destination = (
            EvolutionState.COMPLETED
            if checkpoint.current_generation >= checkpoint.config.budgets.max_generations
            else EvolutionState.NEXT_GENERATION
        )
        self._transition(checkpoint, destination)

    def _process_next_generation(
        self,
        checkpoint: ExperimentCheckpoint,
        interrupt_after_certifications: int | None,
        created_certifications: int,
    ) -> int:
        created = self._refresh_training_feedback(checkpoint)
        self._maybe_interrupt(
            created_certifications + created,
            interrupt_after_certifications,
        )
        latest = self.store.get_experiment(checkpoint.experiment_id)
        self._transition(
            latest,
            EvolutionState.ANALYZING,
            generation=checkpoint.current_generation + 1,
            payload={"frontier_candidate_id": checkpoint.frontier_candidate_id},
        )
        return created

    def summary(self, experiment_id: str) -> dict[str, Any]:
        checkpoint = self.store.get_experiment(experiment_id)
        candidates = self.store.list_candidates(experiment_id)
        attempts = self.store.list_attempts(experiment_id)
        certifications = self.store.list_certifications(experiment_id)
        provider_requests = self.store.list_provider_requests(experiment_id)
        usage = summarize_usage(attempts, checkpoint.config, provider_requests)
        return {
            "experiment": checkpoint,
            "candidates": candidates,
            "attempts": attempts,
            "certifications": certifications,
            "provider_requests": provider_requests,
            "usage": usage,
        }

    def _baseline(self, checkpoint: ExperimentCheckpoint) -> int:
        baseline_id = self._baseline_candidate_id(checkpoint.experiment_id)
        baseline = self.store_candidate_if_missing(
            checkpoint,
            baseline_id,
            None,
            0,
            FixtureBehavior.BASELINE,
        )
        created = 0
        train_certification, was_created = self._certify(
            checkpoint,
            baseline,
            EvaluationRole.TRAIN,
        )
        created += int(was_created)
        gate_certification, was_created = self._certify(
            checkpoint,
            baseline,
            EvaluationRole.GATE,
            baseline_source_results=train_certification.evaluation.task_results,
        )
        created += int(was_created)
        self.store.save_candidate_score(baseline_id, gate_certification.score)
        self.store.save_baseline_frontier(checkpoint.experiment_id, baseline_id)
        self._transition(
            checkpoint,
            EvolutionState.ANALYZING,
            generation=1,
            candidate_id=baseline_id,
            payload={"baseline_roles": 2},
        )
        return created

    def store_candidate_if_missing(
        self,
        checkpoint: ExperimentCheckpoint,
        candidate_id: str,
        parent_id: str | None,
        generation: int,
        behavior: FixtureBehavior,
    ) -> CandidateVersion:
        try:
            return self.store.get_candidate(candidate_id).version
        except KeyError:
            pass
        config = checkpoint.config
        file_path = default_candidate_file_path(config.mutable_paths[0])
        contents = "Follow the supplied task instructions accurately.\n"
        files = (CandidateFile(path=file_path, contents=contents),)
        version = CandidateVersion(
            candidate_id=candidate_id,
            parent_candidate_id=parent_id,
            generation=generation,
            tree_digest=self._tree_digest(files, behavior),
            files=files,
            fixture_behavior=behavior,
            status=CandidateStatus.ACCEPTED if generation == 0 else CandidateStatus.PROPOSED,
        )
        self.store.add_candidate(checkpoint.experiment_id, version)
        return version

    def _training_feedback(self, checkpoint: ExperimentCheckpoint) -> TrainingFeedback:
        if checkpoint.training_candidate_id is None:
            raise StoreIntegrityError("training feedback checkpoint is missing")
        certification = self.store.certification_for_candidate(
            checkpoint.experiment_id,
            checkpoint.training_candidate_id,
            EvaluationRole.TRAIN,
        )
        if certification is None:
            raise StoreIntegrityError("frontier candidate has no certified train feedback")
        train_tasks = FrozenDatasetSplits(checkpoint.config.dataset).train_feedback_tasks()
        return analyze_training_feedback(train_tasks, certification.evaluation)

    def _strategy_context(self, checkpoint: ExperimentCheckpoint) -> StrategyContext:
        if checkpoint.frontier_candidate_id is None:
            raise StoreIntegrityError("frontier checkpoint is missing")
        options = checkpoint.config.strategy_options
        if checkpoint.config.strategy_id is StrategyId.PPC:
            if not isinstance(options, PPCOptions):
                raise UnsupportedStrategyError("PPC probe budget is unavailable")
            max_variants = options.probe_count
            train_lessons = self.store.list_train_lessons(
                checkpoint.experiment_id,
                before_generation=checkpoint.current_generation,
            )
        else:
            max_variants = getattr(options, "max_candidate_variants", 0)
            train_lessons = ()
        if max_variants < 1:
            raise UnsupportedStrategyError("strategy candidate budget is unavailable")
        parent = self.store.get_candidate(checkpoint.frontier_candidate_id).version
        return StrategyContext(
            generation=checkpoint.current_generation,
            parent=StrategyParent(
                candidate_id=parent.candidate_id,
                generation=parent.generation,
                tree_digest=parent.tree_digest,
                files=parent.files,
            ),
            training_feedback=self._training_feedback(checkpoint),
            mutable_paths=checkpoint.config.mutable_paths,
            max_candidate_variants=max_variants,
            run_seed=checkpoint.config.run_seed,
            train_lessons=train_lessons,
        )

    def _propose(self, checkpoint: ExperimentCheckpoint) -> EvolutionState:
        generation = checkpoint.current_generation
        context = self._strategy_context(checkpoint)
        strategy = self._strategy_for(checkpoint.config)
        proposals = strategy.propose(context)
        if not proposals:
            raise EvolutionEngineError("strategy produced no candidate proposals")
        if len(proposals) > context.max_candidate_variants:
            raise EvolutionEngineError("strategy exceeded its configured proposal budget")
        if checkpoint.config.strategy_id is StrategyId.PPC and len(proposals) < 2:
            raise EvolutionEngineError("PPC must propose at least two Train probes per generation")
        candidate_ids = []
        run_suffix = checkpoint.experiment_id.removeprefix("experiment-")
        for index, proposal in enumerate(proposals, start=1):
            suffix = f"p{index}" if checkpoint.config.strategy_id is StrategyId.PPC else f"v{index}"
            candidate_id = f"candidate-{run_suffix}-g{generation}-{suffix}"
            version = CandidateVersion(
                candidate_id=candidate_id,
                parent_candidate_id=context.parent.candidate_id,
                generation=generation,
                tree_digest=self._tree_digest(proposal.files, proposal.fixture_behavior),
                files=proposal.files,
                fixture_behavior=proposal.fixture_behavior,
                status=CandidateStatus.PROPOSED,
            )
            if checkpoint.config.strategy_id is StrategyId.PPC:
                parent = self.store.get_candidate(context.parent.candidate_id).version
                self._validate_candidate(parent, version, checkpoint.config.mutable_paths)
            self.store.add_candidate(checkpoint.experiment_id, version)
            if checkpoint.config.strategy_id is StrategyId.PPC:
                self._ensure_candidate_snapshot(checkpoint, version)
            candidate_ids.append(candidate_id)
        self.store.save_current_candidate_ids(checkpoint.experiment_id, tuple(candidate_ids))
        if checkpoint.config.strategy_id is StrategyId.PPC:
            lesson_ids = tuple(lesson.lesson_id for lesson in context.train_lessons)
            evidence_refs = tuple(
                trace_id
                for lesson in context.train_lessons
                for trace_id in lesson.evidence_trace_ids
            )
            events = tuple(
                TraceEvent(
                    event_id=(
                        f"trace-{run_suffix}-g{generation}-p{index}-proposed"
                    ),
                    candidate_id=candidate_id,
                    stage_id="ppc-propose",
                    ordinal=0,
                    event_type="probe_proposed",
                    provenance=TraceProvenance.STRATEGY,
                    role=EvaluationRole.TRAIN,
                    observed_fact=(
                        f"PPC proposed Train-only behavioral probe {index}."
                    ),
                    observation_digest=self.store.get_candidate(candidate_id).version.tree_digest,
                    evidence_refs=evidence_refs,
                    lesson_ids=lesson_ids,
                )
                for index, candidate_id in enumerate(candidate_ids, start=1)
            )
            self.store.save_trace_events(checkpoint.experiment_id, generation, events)
            return EvolutionState.PROBING
        return EvolutionState.VALIDATING

    def _probe(self, checkpoint: ExperimentCheckpoint) -> None:
        if checkpoint.config.strategy_id is not StrategyId.PPC:
            raise StoreIntegrityError("only PPC runs may enter the probing state")
        for probe_index, candidate_id in enumerate(checkpoint.current_candidate_ids, start=1):
            existing = self.store.ppc_probe_result(
                checkpoint.experiment_id,
                checkpoint.current_generation,
                probe_index,
            )
            if existing is not None:
                if existing.candidate_id != candidate_id:
                    raise StoreIntegrityError("PPC probe checkpoint points to another candidate")
                continue
            candidate = self.store.get_candidate(candidate_id).version
            if candidate.generation != checkpoint.current_generation:
                raise StoreIntegrityError(
                    "PPC probe candidate does not match the active generation"
                )
            evidence = self._evaluate_train_probe(checkpoint, candidate, probe_index)
            self.store.save_ppc_probe_result(checkpoint.experiment_id, evidence)

    def _evaluate_train_probe(
        self,
        checkpoint: ExperimentCheckpoint,
        candidate: CandidateVersion,
        probe_index: int,
    ) -> PPCProbeEvidence:
        tasks = self._tasks_for_role(checkpoint.config, EvaluationRole.TRAIN)
        if not tasks:
            raise EvolutionEngineError("PPC train probe has no configured train tasks")
        evaluation_key = self._evaluation_key(checkpoint, candidate, EvaluationRole.TRAIN)
        attempt = self.store.latest_completed_attempt(checkpoint.experiment_id, evaluation_key)
        if attempt is not None:
            self._ensure_completed_attempt_within_budget(checkpoint)
        elapsed_ms: int | None = None
        while attempt is None:
            attempt = self._execute_attempt(checkpoint, candidate, tasks, EvaluationRole.TRAIN)
            elapsed_ms = (
                max(0, int(attempt.wall_seconds * 1000))
                if attempt.wall_seconds is not None
                else None
            )

        classifications = tuple(classify_task_failure(result) for result in attempt.task_results)
        run_suffix = checkpoint.experiment_id.removeprefix("experiment-")
        task_events = tuple(
            TraceEvent(
                event_id=(
                    f"trace-{run_suffix}-g{checkpoint.current_generation}-p{probe_index}-"
                    f"task-{canonical_sha256(result.task_id).removeprefix('sha256:')[:12]}"
                ),
                task_id=result.task_id,
                candidate_id=candidate.candidate_id,
                source_attempt_id=attempt.attempt_id,
                stage_id="ppc-probe",
                ordinal=0,
                event_type="task_observed",
                provenance=TraceProvenance.DETERMINISTIC_EVALUATOR,
                role=EvaluationRole.TRAIN,
                observed_fact=classification.observed_fact,
                failure_category=classification.category,
                observation_digest=canonical_sha256(result.model_dump(mode="json")),
                elapsed_ms=(
                    max(0, int(result.wall_seconds * 1000))
                    if result.wall_seconds is not None
                    else None
                ),
                input_tokens=result.input_tokens,
                output_tokens=result.output_tokens,
                cost_usd=result.cost_usd,
            )
            for result, classification in zip(attempt.task_results, classifications, strict=True)
        )
        aggregate_event_id = (
            f"trace-{run_suffix}-g{checkpoint.current_generation}-p{probe_index}-completed"
        )
        if elapsed_ms is None:
            previous_trace = self.store.get_trace_event(aggregate_event_id)
            if previous_trace is not None:
                elapsed_ms = previous_trace.elapsed_ms
        pass_count = sum(result.outcome.value == "pass" for result in attempt.task_results)
        aggregate_event = TraceEvent(
            event_id=aggregate_event_id,
            candidate_id=candidate.candidate_id,
            source_attempt_id=attempt.attempt_id,
            stage_id="ppc-probe",
            ordinal=0,
            event_type="probe_completed",
            provenance=TraceProvenance.DETERMINISTIC_EVALUATOR,
            role=EvaluationRole.TRAIN,
            observed_fact=(
                f"Train probe recorded {pass_count}/"
                f"{len(attempt.task_results)} passing tasks."
            ),
            observation_digest=canonical_sha256(
                [result.model_dump(mode="json") for result in attempt.task_results]
            ),
            elapsed_ms=elapsed_ms,
            input_tokens=self._sum_tokens_if_measured(
                tuple(result.input_tokens for result in attempt.task_results)
            ),
            output_tokens=self._sum_tokens_if_measured(
                tuple(result.output_tokens for result in attempt.task_results)
            ),
            cost_usd=self._sum_costs_if_measured(
                tuple(result.cost_usd for result in attempt.task_results)
            ),
            evidence_refs=tuple(event.event_id for event in task_events),
        )
        events = self.store.save_trace_events(
            checkpoint.experiment_id,
            checkpoint.current_generation,
            (*task_events, aggregate_event),
        )
        score = score_task_results(attempt.task_results)
        return PPCProbeEvidence(
            probe_index=probe_index,
            candidate_id=candidate.candidate_id,
            attempt_id=attempt.attempt_id,
            behavior=candidate.fixture_behavior,
            score=score,
            task_results=attempt.task_results,
            trace_event_ids=tuple(event.event_id for event in events),
            elapsed_ms=elapsed_ms,
        )

    def _compose(self, checkpoint: ExperimentCheckpoint) -> None:
        if checkpoint.config.strategy_id is not StrategyId.PPC:
            raise StoreIntegrityError("only PPC runs may enter the composing state")
        context = self._strategy_context(checkpoint)
        evidence = self.store.ppc_probe_results(
            checkpoint.experiment_id,
            checkpoint.current_generation,
        )
        if len(evidence) != context.max_candidate_variants:
            raise StoreIntegrityError("PPC composition requires every configured Train probe")
        probe_candidates = tuple(
            self.store.get_candidate(item.candidate_id).version for item in evidence
        )
        proposal = self._ppc_strategy_for(checkpoint.config).compose(
            context,
            evidence,
            probe_candidates,
        )
        if checkpoint.frontier_candidate_id is None:
            raise StoreIntegrityError("PPC composition has no parent frontier")
        parent = self.store.get_candidate(checkpoint.frontier_candidate_id).version
        run_suffix = checkpoint.experiment_id.removeprefix("experiment-")
        candidate_id = f"candidate-{run_suffix}-g{checkpoint.current_generation}-composed"
        composed = CandidateVersion(
            candidate_id=candidate_id,
            parent_candidate_id=parent.candidate_id,
            generation=checkpoint.current_generation,
            tree_digest=self._tree_digest(proposal.files, proposal.fixture_behavior),
            files=proposal.files,
            fixture_behavior=proposal.fixture_behavior,
            status=CandidateStatus.PROPOSED,
        )
        self.store.add_candidate(checkpoint.experiment_id, composed)

        winner = max(evidence, key=lambda item: (item.score, -item.probe_index))
        all_probe_refs = tuple(
            trace_id for item in evidence for trace_id in item.trace_event_ids
        )
        lesson_ids = tuple(lesson.lesson_id for lesson in context.train_lessons)
        compare_event = TraceEvent(
            event_id=f"trace-{run_suffix}-g{checkpoint.current_generation}-compare",
            candidate_id=composed.candidate_id,
            stage_id="ppc-compare",
            ordinal=0,
            event_type="behavior_comparison",
            provenance=TraceProvenance.STRATEGY,
            role=EvaluationRole.TRAIN,
            observed_fact=(
                f"Train-only pass-fraction comparison selected probe {winner.probe_index} "
                f"({winner.score:.3f}) from {len(evidence)} probes."
            ),
            observation_digest=canonical_sha256(
                [
                    {
                        "probe_index": item.probe_index,
                        "candidate_id": item.candidate_id,
                        "behavior": item.behavior.value,
                        "train_score": item.score,
                    }
                    for item in evidence
                ]
            ),
            evidence_refs=all_probe_refs,
            lesson_ids=lesson_ids,
        )
        saved_comparison = self.store.save_trace_events(
            checkpoint.experiment_id,
            checkpoint.current_generation,
            (compare_event,),
        )[0]
        composition_event = TraceEvent(
            event_id=f"trace-{run_suffix}-g{checkpoint.current_generation}-composed",
            candidate_id=composed.candidate_id,
            stage_id="ppc-compose",
            ordinal=0,
            event_type="candidate_composed",
            provenance=TraceProvenance.STRATEGY,
            role=EvaluationRole.TRAIN,
            observed_fact=f"Composed a new harness from selected Train probe {winner.probe_index}.",
            observation_digest=composed.tree_digest,
            evidence_refs=(saved_comparison.event_id, *winner.trace_event_ids),
            lesson_ids=lesson_ids,
        )
        self.store.save_trace_events(
            checkpoint.experiment_id,
            checkpoint.current_generation,
            (composition_event,),
        )[0]
        task_trace_ids = tuple(
            event.event_id
            for event in self.store.trace_events_for_generation(
                checkpoint.experiment_id,
                checkpoint.current_generation,
            )
            if event.candidate_id == winner.candidate_id
            and event.event_type == "task_observed"
        )
        lesson = TrainLesson(
            lesson_id=f"lesson-{run_suffix}-g{checkpoint.current_generation}",
            source_generation=checkpoint.current_generation,
            recommended_behavior=winner.behavior,
            observation_summary=winner.lesson_summary,
            task_ids=tuple(result.task_id for result in winner.task_results),
            evidence_trace_ids=task_trace_ids,
        )
        self.store.save_train_lesson(checkpoint.experiment_id, lesson)
        self.store.save_current_candidate_ids(checkpoint.experiment_id, (candidate_id,))

    def _current_candidate_records(
        self,
        checkpoint: ExperimentCheckpoint,
    ) -> tuple[CandidateRecord, ...]:
        if not checkpoint.current_candidate_ids:
            raise StoreIntegrityError("active generation has no candidate checkpoint")
        records = tuple(
            self.store.get_candidate(candidate_id)
            for candidate_id in checkpoint.current_candidate_ids
        )
        if any(
            record.version.generation != checkpoint.current_generation for record in records
        ):
            raise StoreIntegrityError("active candidate checkpoint has a stale generation")
        return records

    def _validate_candidates(self, checkpoint: ExperimentCheckpoint) -> None:
        if checkpoint.frontier_candidate_id is None:
            raise StoreIntegrityError("cannot validate candidates without an active frontier")
        parent = self.store.get_candidate(checkpoint.frontier_candidate_id).version
        allowed = checkpoint.config.mutable_paths
        options = checkpoint.config.strategy_options
        regularization = (
            options.regularization
            if isinstance(options, PPCOptions) and options.regularization.enabled
            else None
        )
        current_ids = set(checkpoint.current_candidate_ids)
        seen_fingerprints = self._previous_candidate_fingerprints(checkpoint, current_ids)
        for record in self._current_candidate_records(checkpoint):
            candidate = record.version
            if candidate.status is CandidateStatus.INVALID:
                continue
            try:
                self._validate_candidate(parent, candidate, allowed)
            except ValueError as exc:
                self.store.mark_candidate_invalid(
                    candidate.candidate_id,
                    f"candidate safety validation failed: {exc}",
                )
                continue
            self._ensure_candidate_snapshot(checkpoint, candidate)
            if regularization is None:
                continue
            diff = candidate_diff_summary(
                {file.path: file.contents for file in parent.files},
                {file.path: file.contents for file in candidate.files},
            )
            reason = self._regularization_rejection_reason(
                diff,
                regularization.max_changed_files,
                regularization.max_changed_lines,
                seen_fingerprints,
            )
            if reason is not None:
                self.store.mark_candidate_invalid(candidate.candidate_id, reason)
            else:
                seen_fingerprints[diff.fingerprint] = candidate.candidate_id

    def _previous_candidate_fingerprints(
        self,
        checkpoint: ExperimentCheckpoint,
        current_ids: set[str],
    ) -> dict[str, str]:
        fingerprints: dict[str, str] = {}
        for record in self.store.list_candidates(checkpoint.experiment_id):
            candidate = record.version
            if (
                candidate.generation == 0
                or candidate.status is CandidateStatus.PROBED
                or candidate.candidate_id in current_ids
                or candidate.parent_candidate_id is None
            ):
                continue
            parent = self.store.get_candidate(candidate.parent_candidate_id).version
            try:
                diff = candidate_diff_summary(
                    {file.path: file.contents for file in parent.files},
                    {file.path: file.contents for file in candidate.files},
                )
            except ValueError:
                continue
            if diff.changed_paths:
                fingerprints.setdefault(diff.fingerprint, candidate.candidate_id)
        return fingerprints

    @staticmethod
    def _regularization_rejection_reason(
        diff: CandidateDiffSummary,
        max_changed_files: int,
        max_changed_lines: int,
        seen_fingerprints: dict[str, str],
    ) -> str | None:
        if len(diff.changed_paths) > max_changed_files:
            return (
                f"regularization rejected candidate: max_changed_files exceeded "
                f"({len(diff.changed_paths)} > {max_changed_files})"
            )
        if diff.changed_lines > max_changed_lines:
            return (
                f"regularization rejected candidate: max_changed_lines exceeded "
                f"({diff.changed_lines} > {max_changed_lines})"
            )
        duplicate_of = seen_fingerprints.get(diff.fingerprint)
        if duplicate_of is not None:
            return (
                "regularization rejected exact duplicate diff "
                f"({diff.fingerprint}; first candidate {duplicate_of})"
            )
        return None

    @staticmethod
    def _validate_candidate(
        parent: CandidateVersion,
        candidate: CandidateVersion,
        allowed_paths: tuple[str, ...],
    ) -> None:
        if candidate.parent_candidate_id != parent.candidate_id:
            raise ValueError("candidate parent does not match the active Hill Climb frontier")
        expected_parent_digest = EvolutionEngine._tree_digest(
            parent.files,
            parent.fixture_behavior,
        )
        if parent.tree_digest != expected_parent_digest:
            raise ValueError("candidate parent snapshot digest does not match its contents")
        expected_candidate_digest = EvolutionEngine._tree_digest(
            candidate.files,
            candidate.fixture_behavior,
        )
        if candidate.tree_digest != expected_candidate_digest:
            raise ValueError("candidate snapshot digest does not match its contents")
        candidate_files = {file.path: file.contents for file in candidate.files}
        parent_files = {file.path: file.contents for file in parent.files}
        validate_candidate_changes(parent_files, candidate_files, allowed_paths)

    def _evaluate_candidates(
        self,
        checkpoint: ExperimentCheckpoint,
        interrupt_after_certifications: int | None,
        created_certifications: int,
    ) -> int:
        created = 0
        records = self._current_candidate_records(checkpoint)
        for record in records:
            if record.version.status is CandidateStatus.INVALID:
                continue
            certification, was_created = self._certify(
                checkpoint,
                record.version,
                EvaluationRole.GATE,
            )
            self.store.save_candidate_score(record.version.candidate_id, certification.score)
            created += int(was_created)
            self._maybe_interrupt(
                created_certifications + created,
                interrupt_after_certifications,
            )
        return created

    def _decide(self, checkpoint: ExperimentCheckpoint) -> None:
        if checkpoint.frontier_candidate_id is None:
            raise StoreIntegrityError("admission requires an active parent candidate")
        parent = self.store.get_candidate(checkpoint.frontier_candidate_id).version
        parent_certification = self.store.certification_for_candidate(
            checkpoint.experiment_id,
            parent.candidate_id,
            EvaluationRole.GATE,
        )
        if parent_certification is None:
            raise StoreIntegrityError("active parent has no certified gate score")

        records = self._current_candidate_records(checkpoint)
        eligible = [
            record
            for record in records
            if record.version.status is not CandidateStatus.INVALID
            and record.version.score is not None
            and record.version.score > parent_certification.score
        ]
        selected = (
            max(
                eligible,
                key=lambda record: (record.version.score or 0.0, record.version.candidate_id),
            )
            if eligible
            else None
        )
        decisions: list[CandidateDecision] = []
        for record in records:
            candidate = record.version
            if candidate.status is CandidateStatus.INVALID:
                decisions.append(
                    CandidateDecision(
                        candidate_id=candidate.candidate_id,
                        status=CandidateStatus.INVALID,
                        reason=candidate.decision_reason or "candidate failed validation",
                    )
                )
            elif selected is not None and candidate.candidate_id == selected.version.candidate_id:
                decisions.append(
                    CandidateDecision(
                        candidate_id=candidate.candidate_id,
                        status=CandidateStatus.ACCEPTED,
                        score=candidate.score,
                        reason="gate pass rate improved over the active parent",
                    )
                )
            elif candidate.score is not None and candidate.score > parent_certification.score:
                decisions.append(
                    CandidateDecision(
                        candidate_id=candidate.candidate_id,
                        status=CandidateStatus.REJECTED,
                        score=candidate.score,
                        reason="another candidate was selected for the single frontier",
                    )
                )
            else:
                score_text = "unavailable" if candidate.score is None else f"{candidate.score:.3f}"
                decisions.append(
                    CandidateDecision(
                        candidate_id=candidate.candidate_id,
                        status=CandidateStatus.REJECTED,
                        score=candidate.score,
                        reason=(
                            f"candidate gate pass rate {score_text} did not exceed parent "
                            f"{parent_certification.score:.3f}"
                        ),
                    )
                )
        next_frontier = selected.version.candidate_id if selected else parent.candidate_id
        self.store.record_decisions(
            checkpoint.experiment_id,
            checkpoint.current_generation,
            next_frontier,
            tuple(decisions),
        )

    def _refresh_training_feedback(self, checkpoint: ExperimentCheckpoint) -> int:
        if checkpoint.frontier_candidate_id is None:
            raise StoreIntegrityError("next generation has no active frontier")
        if checkpoint.training_candidate_id == checkpoint.frontier_candidate_id:
            return 0
        version = self.store.get_candidate(checkpoint.frontier_candidate_id).version
        certification, created = self._certify(
            checkpoint,
            version,
            EvaluationRole.TRAIN,
        )
        del certification
        self.store.save_training_candidate(checkpoint.experiment_id, version.candidate_id)
        return int(created)

    def _ensure_candidate_snapshot(
        self,
        checkpoint: ExperimentCheckpoint,
        candidate: CandidateVersion,
    ) -> CandidateVersion:
        """Create or verify the isolated Git snapshot before any fixture evaluation."""
        candidate = self.store.get_candidate(candidate.candidate_id).version
        expected_digest = self._tree_digest(candidate.files, candidate.fixture_behavior)
        if candidate.tree_digest != expected_digest:
            raise StoreIntegrityError("candidate tree digest does not match its stored files")

        if candidate.parent_candidate_id is None:
            if candidate.generation != 0:
                raise StoreIntegrityError("non-baseline candidate is missing its parent candidate")
            parent_commit = None
            parent_files: dict[str, str] = {}
        else:
            parent = self.store.get_candidate(candidate.parent_candidate_id).version
            parent = self._ensure_candidate_snapshot(checkpoint, parent)
            parent_snapshot = self.store.get_candidate_git_snapshot(parent.candidate_id)
            if parent_snapshot is None:
                raise StoreIntegrityError("candidate parent has no immutable Git snapshot")
            parent_commit = parent_snapshot.commit_id
            self._validate_candidate(parent, candidate, checkpoint.config.mutable_paths)
            parent_files = {file.path: file.contents for file in parent.files}

        candidate_files = {file.path: file.contents for file in candidate.files}
        existing_snapshot = self.store.get_candidate_git_snapshot(candidate.candidate_id)
        if existing_snapshot is not None:
            self.candidate_git.verify_candidate(
                checkpoint.experiment_id,
                candidate.candidate_id,
                candidate.parent_candidate_id,
                existing_snapshot.commit_id,
                existing_snapshot.parent_commit_id,
                existing_snapshot.tree_id,
                existing_snapshot.diff_digest,
                candidate_files,
                checkpoint.config.mutable_paths,
            )
            return candidate

        if candidate.parent_candidate_id is None:
            validate_candidate_changes({}, candidate_files, checkpoint.config.mutable_paths)
        else:
            validate_candidate_changes(
                parent_files,
                candidate_files,
                checkpoint.config.mutable_paths,
            )
        snapshot = self.candidate_git.commit_candidate(
            checkpoint.experiment_id,
            candidate.candidate_id,
            candidate.parent_candidate_id,
            parent_commit,
            candidate_files,
            checkpoint.config.mutable_paths,
        )
        git_record = CandidateGitSnapshotRecord(
            candidate_id=candidate.candidate_id,
            parent_candidate_id=candidate.parent_candidate_id,
            commit_id=snapshot.commit,
            parent_commit_id=snapshot.parent_commit,
            tree_id=snapshot.tree_id,
            diff_digest=snapshot.diff_digest,
            changed_paths=snapshot.changed_paths,
        )
        try:
            self.store.save_candidate_git_snapshot(checkpoint.experiment_id, git_record)
        except JobLeaseLostError:
            raise
        except Exception as exc:
            persisted_snapshot = None
            snapshot_state: SnapshotState = "unknown"
            try:
                persisted_snapshot = self.store.get_candidate_git_snapshot(candidate.candidate_id)
            except Exception:
                # A failed read cannot prove whether SQLite committed the row.
                snapshot_state = "unknown"
            else:
                if persisted_snapshot == git_record:
                    snapshot_state = "succeeded"
                elif persisted_snapshot is None:
                    snapshot_state = "failed"
            if persisted_snapshot == git_record:
                return candidate
            raise CandidateSnapshotError(
                "candidate Git commit and ref were published but "
                "SQLite snapshot registration did not complete consistently",
                operation="sqlite-snapshot-insert",
                error_category=(
                    "snapshot_persistence_failed"
                    if snapshot_state == "failed"
                    else "snapshot_persistence_unknown"
                ),
                completed_stage="snapshot_verification",
                failed_stage="sqlite_registration",
                pending_stage="manual_reconciliation",
                git_commit_state="succeeded",
                candidate_ref_state="succeeded",
                sqlite_snapshot_state=snapshot_state,
            ) from exc
        return candidate

    def _certify(
        self,
        checkpoint: ExperimentCheckpoint,
        candidate: CandidateVersion,
        role: EvaluationRole,
        *,
        baseline_source_results: tuple[TaskResult, ...] = (),
    ) -> tuple[StoredCertification, bool]:
        self._verify_experiment_identity(checkpoint, "certification_start")
        candidate = self._ensure_candidate_snapshot(checkpoint, candidate)
        tasks = self._tasks_for_role(checkpoint.config, role)
        if not tasks:
            raise EvolutionEngineError(f"no {role.value} fixture tasks are configured")
        contract = build_frozen_evaluation_contract(
            checkpoint.config,
            role=role,
            evaluation_identity=checkpoint.evaluation_identity,
        )
        contract_digest = canonical_sha256(contract)
        evaluation_key = self._evaluation_key(checkpoint, candidate, role)
        existing = self.store.find_certification(evaluation_key)
        if existing is not None:
            return existing, False

        attempt = self.store.latest_completed_attempt(checkpoint.experiment_id, evaluation_key)
        if attempt is not None:
            self._ensure_completed_attempt_within_budget(checkpoint)
        while attempt is None:
            attempt = self._execute_attempt(
                checkpoint,
                candidate,
                tasks,
                role,
                baseline_source_results=baseline_source_results,
            )

        score = score_task_results(attempt.task_results)
        self._verify_experiment_identity(checkpoint, "certification_receipt")
        receipt_version: Literal[1, 2, 3, 4] = 1
        if checkpoint.evaluation_identity is not None:
            receipt_version = (
                4
                if checkpoint.evaluation_identity.manifest_version
                == "evoagent-evaluation-identity-v4"
                else 3
            )
        evaluation_identity = checkpoint.evaluation_identity if receipt_version in {3, 4} else None
        receipt_digest = certified_receipt_digest(
            receipt_version=receipt_version,
            evaluation_key=evaluation_key,
            task_results=attempt.task_results,
            score=score,
            evaluation_identity=evaluation_identity,
        )
        evaluation = CertifiedEvaluation(
            evaluation_key=evaluation_key,
            source_attempt_id=attempt.attempt_id,
            role=role,
            task_results=attempt.task_results,
            receipt_digest=receipt_digest,
            receipt_version=receipt_version,
            evaluation_identity=evaluation_identity,
        )
        return self.store.insert_certification(
            checkpoint.experiment_id,
            candidate.candidate_id,
            candidate.tree_digest,
            contract_digest,
            score,
            evaluation,
        )

    def _transition(
        self,
        checkpoint: ExperimentCheckpoint,
        to_state: EvolutionState,
        *,
        generation: int | None = None,
        candidate_id: str | None = None,
        payload: dict[str, str | int | float | bool | None] | None = None,
    ) -> None:
        if to_state not in EVOLUTION_TRANSITIONS[checkpoint.state]:
            raise StoreIntegrityError(
                f"illegal evolution transition {checkpoint.state.value} -> {to_state.value}"
            )
        self.store.transition(
            checkpoint.experiment_id,
            checkpoint.state,
            to_state,
            generation=generation,
            candidate_id=candidate_id,
            payload=payload,
        )

    def _strategy_for(self, config: ExperimentDefinition) -> OptimizationStrategy:
        if self.strategy is not None:
            return self.strategy
        if config.strategy_id is StrategyId.PPC:
            return PPCStrategy()
        return HillClimbStrategy()

    def _ppc_strategy_for(self, config: ExperimentDefinition) -> PPCStrategy:
        strategy = self._strategy_for(config)
        if config.strategy_id is not StrategyId.PPC or not callable(
            getattr(strategy, "compose", None)
        ):
            raise UnsupportedStrategyError("PPC strategy must implement propose and compose")
        return cast(PPCStrategy, strategy)

    def _require_supported_strategy(self, config: ExperimentDefinition) -> None:
        if not any(task.role is EvaluationRole.TRAIN for task in config.dataset.tasks):
            raise UnsupportedStrategyError("M3 strategies require at least one train fixture")
        if (
            config.strategy_id is StrategyId.PPC
            and self.strategy is not None
            and not callable(getattr(self.strategy, "compose", None))
        ):
            raise UnsupportedStrategyError("PPC strategy must implement propose and compose")

    def _evaluation_key(
        self,
        checkpoint: ExperimentCheckpoint,
        candidate: CandidateVersion,
        role: EvaluationRole,
    ) -> str:
        contract = build_frozen_evaluation_contract(
            checkpoint.config,
            role=role,
            evaluation_identity=checkpoint.evaluation_identity,
        )
        return canonical_sha256(
            {
                "evaluation_key_version": 1,
                "candidate_tree_digest": candidate.tree_digest,
                "evaluation_contract_digest": canonical_sha256(contract),
                "role": role.value,
                "replicate_seed": checkpoint.config.evaluation.evaluation_seed,
                "run_scope": checkpoint.experiment_id,
            }
        )

    def _ensure_attempt_budget(
        self,
        checkpoint: ExperimentCheckpoint,
        candidate: CandidateVersion,
        tasks: tuple[TaskFixture, ...],
        role: EvaluationRole,
    ) -> float:
        usage = summarize_usage(
            self.store.list_attempts(checkpoint.experiment_id),
            checkpoint.config,
            self.store.list_provider_requests(checkpoint.experiment_id),
        )
        baseline_gate_reuses_train_output = (
            candidate.generation == 0
            and role is EvaluationRole.GATE
            and checkpoint.config.evaluation.mode is EvaluationMode.REAL
            and checkpoint.config.evaluation.baseline_protocol.is_model_generated
        )
        planned_provider_requests = (
            len(tasks)
            if isinstance(self.evaluator, CodingBenchmarkEvaluator)
            and checkpoint.config.evaluation.mode is EvaluationMode.REAL
            and not baseline_gate_reuses_train_output
            else 0
        )
        reason = budget_stop_reason(
            usage,
            checkpoint.config.budgets,
            before_attempt=True,
            planned_provider_requests=planned_provider_requests,
        )
        if reason is not None:
            raise AttemptBudgetExceeded(reason)
        planned_tokens = self.evaluator.token_usage_upper_bound(tasks, role)
        if planned_tokens is not None and (type(planned_tokens) is not int or planned_tokens < 0):
            raise AttemptBudgetExceeded("evaluator returned an invalid token usage upper bound")
        if baseline_gate_reuses_train_output:
            next_attempt_tokens = 0
        elif checkpoint.config.budgets.unknown_token_policy is UnknownTokenPolicy.STOP:
            if planned_tokens is None:
                raise AttemptBudgetExceeded(
                    "token usage upper bound is unavailable; stopped by "
                    "unknown_token_policy=stop before creating an attempt"
                )
            next_attempt_tokens = planned_tokens
        else:
            next_attempt_tokens = (
                planned_tokens
                if planned_tokens is not None
                else len(tasks) * 2 * checkpoint.config.budgets.unknown_token_reserve
            )
        if usage.tokens_used_for_budget + next_attempt_tokens > (
            checkpoint.config.budgets.max_tokens
        ):
            raise AttemptBudgetExceeded(
                "max_tokens cannot cover the next evaluation usage upper bound or reserve"
            )
        return remaining_wall_seconds(usage, checkpoint.config.budgets)

    def _execute_attempt(
        self,
        checkpoint: ExperimentCheckpoint,
        candidate: CandidateVersion,
        tasks: tuple[TaskFixture, ...],
        role: EvaluationRole,
        *,
        baseline_source_results: tuple[TaskResult, ...] = (),
    ) -> EvaluationAttempt:
        while True:
            self._verify_experiment_identity(checkpoint, f"attempt_{role.value}_start")
            self._ensure_attempt_budget(checkpoint, candidate, tasks, role)
            if (
                not isinstance(self.evaluator, CodingBenchmarkEvaluator)
                and self._evaluation_runner is None
            ):
                self._evaluation_runner = EvaluatorProcessRunner(self.evaluator)
            remaining = self._ensure_attempt_budget(checkpoint, candidate, tasks, role)
            deadline = monotonic() + remaining
            evaluation_key = self._evaluation_key(checkpoint, candidate, role)
            pending = self.store.create_attempt(
                checkpoint.experiment_id,
                candidate.candidate_id,
                evaluation_key,
                role,
            )
            try:
                if isinstance(self.evaluator, CodingBenchmarkEvaluator):
                    request_tracker = _SQLiteProviderRequestTracker(
                        self.store,
                        checkpoint.experiment_id,
                        candidate.candidate_id,
                        pending.attempt_id,
                    )
                    results = self.evaluator.evaluate_with_deadline(
                        candidate,
                        tasks,
                        role,
                        deadline,
                        experiment_id=checkpoint.experiment_id,
                        attempt_id=pending.attempt_id,
                        request_tracker=request_tracker,
                        baseline_source_results=(
                            baseline_source_results
                            if candidate.generation == 0 and role is EvaluationRole.GATE
                            else ()
                        ),
                    )
                else:
                    if self._evaluation_runner is None:
                        raise StoreIntegrityError("evaluation worker was not initialized")
                    results = self._evaluation_runner.evaluate(candidate, tasks, role, deadline)
                    self.evaluator = self._evaluation_runner.evaluator
                self._validate_task_results(tasks, results, role)
            except EvaluationDeadlineExceeded as exc:
                self.store.fail_attempt(pending.attempt_id, "wall-time deadline exceeded")
                raise AttemptBudgetExceeded(
                    "max_wall_seconds exhausted; evaluator worker was terminated and reaped"
                ) from exc
            except EvaluationExecutionError as exc:
                if self._evaluation_runner is not None:
                    self.evaluator = self._evaluation_runner.evaluator
                attempt_error = (
                    exc.diagnostic_record or "retryable deterministic evaluator failure"
                )
                self.store.fail_attempt(
                    pending.attempt_id,
                    attempt_error,
                )
                if not exc.retryable:
                    message = "non-retryable evaluator failure"
                    if exc.diagnostic_record is not None:
                        message = f"{message}; {exc.diagnostic_record}"
                    raise AttemptBudgetExceeded(
                        message,
                        diagnostic_record=exc.diagnostic_record,
                    ) from None
                if self.store.count_provider_requests_for_attempt(pending.attempt_id) > 0:
                    message = (
                        "evaluation failed after a provider request; model calls are not retried"
                    )
                    if exc.diagnostic_record is not None:
                        message = f"{message}; {exc.diagnostic_record}"
                    raise AttemptBudgetExceeded(
                        message,
                        diagnostic_record=exc.diagnostic_record,
                    ) from None
                if self.store.count_attempts(checkpoint.experiment_id) >= (
                    checkpoint.config.budgets.max_attempts
                ):
                    message = "evaluation failed and max_attempts leaves no retry slot"
                    if exc.diagnostic_record is not None:
                        message = f"{message}; {exc.diagnostic_record}"
                    raise AttemptBudgetExceeded(
                        message,
                        diagnostic_record=exc.diagnostic_record,
                    ) from None
                continue
            except Exception as exc:
                if self._evaluation_runner is not None:
                    self.evaluator = self._evaluation_runner.evaluator
                self.store.fail_attempt(
                    pending.attempt_id,
                    _diagnostic_record(exc) or "invalid or failed evaluator result",
                )
                raise
            return self._complete_attempt(checkpoint, pending.attempt_id, results)

    def _close_evaluation_runner(self) -> None:
        if self._evaluation_runner is not None:
            self.evaluator = self._evaluation_runner.evaluator
            self._evaluation_runner.close()
            self._evaluation_runner = None

    def _ensure_completed_attempt_within_budget(
        self,
        checkpoint: ExperimentCheckpoint,
    ) -> None:
        usage = summarize_usage(
            self.store.list_attempts(checkpoint.experiment_id),
            checkpoint.config,
            self.store.list_provider_requests(checkpoint.experiment_id),
        )
        reason = budget_stop_reason(usage, checkpoint.config.budgets, before_attempt=False)
        if reason is not None:
            raise AttemptBudgetExceeded(reason)

    def _complete_attempt(
        self,
        checkpoint: ExperimentCheckpoint,
        attempt_id: str,
        results: tuple[TaskResult, ...],
    ) -> EvaluationAttempt:
        try:
            self._verify_experiment_identity(checkpoint, "attempt_completion")
            attempt = self.store.complete_attempt(attempt_id, results)
        except Exception as exc:
            error = (
                _diagnostic_record(exc)
                or (
                    "model_output_status=persistence_failed"
                    if any(result.code_artifact_id is not None for result in results)
                    else "attempt_status=completion_persistence_failed"
                )
            )
            try:
                self.store.fail_attempt(attempt_id, error)
            except Exception:
                # Leave recovery to the existing lease reconciliation if SQLite itself
                # cannot record the failure now. The original completion error is kept.
                pass
            raise
        self._ensure_completed_attempt_within_budget(checkpoint)
        return attempt

    @staticmethod
    def _sum_tokens_if_measured(values: tuple[int | None, ...]) -> int | None:
        if not values or any(value is None for value in values):
            return None
        return sum(cast(tuple[int, ...], values))

    @staticmethod
    def _sum_costs_if_measured(values: tuple[float | None, ...]) -> float | None:
        if not values or any(value is None for value in values):
            return None
        return sum(cast(tuple[float, ...], values))

    @staticmethod
    def _validate_task_results(
        tasks: tuple[TaskFixture, ...],
        results: tuple[TaskResult, ...],
        role: EvaluationRole,
    ) -> None:
        expected_ids = tuple(task.task_id for task in tasks)
        result_ids = tuple(result.task_id for result in results)
        if result_ids != expected_ids:
            raise StoreIntegrityError("evaluator results must match the frozen task order and IDs")
        if any(result.role is not role for result in results):
            raise StoreIntegrityError("evaluator returned a result for the wrong role")

    @staticmethod
    def _tasks_for_role(
        config: ExperimentDefinition,
        role: EvaluationRole,
    ) -> tuple[TaskFixture, ...]:
        splits = FrozenDatasetSplits(config.dataset)
        if role is EvaluationRole.TRAIN:
            return splits.train_feedback_tasks()
        if role is EvaluationRole.GATE:
            return splits.gate_admission_tasks()
        raise EvolutionEngineError("sealed tasks require a separately authorized final assessment")

    @staticmethod
    def _tree_digest(
        files: tuple[CandidateFile, ...],
        behavior: FixtureBehavior,
    ) -> str:
        return canonical_sha256(
            {
                "candidate_tree_version": 1,
                "files": [file.model_dump(mode="json") for file in files],
                "demo_fixture_behavior": behavior.value,
            }
        )

    @staticmethod
    def _baseline_candidate_id(experiment_id: str) -> str:
        return f"baseline-{experiment_id.removeprefix('experiment-')}"

    @staticmethod
    def _maybe_interrupt(
        created_certifications: int,
        interrupt_after_certifications: int | None,
    ) -> None:
        if (
            interrupt_after_certifications is not None
            and created_certifications >= interrupt_after_certifications
        ):
            raise SimulatedInterruption(
                f"simulated interruption after {created_certifications} new certification(s)"
            )
