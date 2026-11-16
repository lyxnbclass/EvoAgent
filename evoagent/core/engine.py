"""Explicit, resumable deterministic Hill Climb state machine."""

from __future__ import annotations

import hashlib
import os
import tempfile
from pathlib import Path
from typing import Any

from evoagent.analysis import analyze_training_feedback
from evoagent.core.config import (
    build_frozen_evaluation_contract,
    build_run_manifest,
)
from evoagent.core.contracts import (
    CandidateStatus,
    CertifiedEvaluation,
    EvaluationRole,
    ExperimentDefinition,
    StrategyId,
    TaskFixture,
    TaskResult,
)
from evoagent.core.engine_contracts import (
    EVOLUTION_TRANSITIONS,
    CandidateDecision,
    CandidateFile,
    CandidateGitSnapshotRecord,
    CandidateVersion,
    EvolutionState,
    FixtureBehavior,
    StrategyContext,
    StrategyParent,
    TrainingFeedback,
)
from evoagent.core.hashing import canonical_sha256, run_manifest_hash, score_comparability_key
from evoagent.core.mutation import default_candidate_file_path, validate_candidate_changes
from evoagent.evaluation.fake import (
    DeterministicFixtureEvaluator,
    EvaluationExecutionError,
    score_task_results,
)
from evoagent.evaluation.splits import FrozenDatasetSplits
from evoagent.storage.candidate_git import CandidateGitStore
from evoagent.storage.sqlite_store import (
    ExperimentCheckpoint,
    SQLiteStore,
    StoredCertification,
    StoreIntegrityError,
)
from evoagent.strategies.hill_climb import HillClimbStrategy, OptimizationStrategy


class EvolutionEngineError(RuntimeError):
    """An evolution run could not continue safely."""


class UnsupportedStrategyError(EvolutionEngineError):
    """M1 intentionally supports the Hill Climb strategy only."""


class AttemptBudgetExceeded(EvolutionEngineError):
    """The configured total evaluation-attempt budget has been consumed."""


class SimulatedInterruption(EvolutionEngineError):
    """Test hook used to model a process interruption at a durable boundary."""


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
    """Run one persistent, single-frontier Hill Climb experiment."""

    def __init__(
        self,
        store: SQLiteStore,
        *,
        strategy: OptimizationStrategy | None = None,
        evaluator: DeterministicFixtureEvaluator | None = None,
        candidate_repository_root: str | Path | None = None,
    ) -> None:
        self.store = store
        self.strategy = strategy or HillClimbStrategy()
        self.evaluator = evaluator or DeterministicFixtureEvaluator()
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
        self._require_hill_climb(config)
        manifest = build_run_manifest(config)
        return self.store.create_experiment(
            config,
            run_manifest_hash(manifest),
            score_comparability_key(manifest.evaluation_contract),
        )

    def run(
        self,
        experiment_id: str,
        *,
        interrupt_after_certifications: int | None = None,
    ) -> ExperimentCheckpoint:
        """Run or resume until completion; interruption injection is for recovery tests."""
        if interrupt_after_certifications is not None and interrupt_after_certifications < 1:
            raise ValueError("interrupt_after_certifications must be positive")
        try:
            checkpoint = self._prepare_run(experiment_id)
            if checkpoint.state in {EvolutionState.COMPLETED, EvolutionState.FAILED}:
                return checkpoint
            return self._run_until_terminal(experiment_id, interrupt_after_certifications)
        except SimulatedInterruption:
            checkpoint = self.store.get_experiment(experiment_id)
            self.store.mark_interrupted(experiment_id, checkpoint.state)
            raise
        except AttemptBudgetExceeded as exc:
            self.store.fail_experiment(experiment_id, str(exc))
            raise
        except Exception as exc:
            checkpoint = self.store.get_experiment(experiment_id)
            if checkpoint.state not in {EvolutionState.COMPLETED, EvolutionState.FAILED}:
                self.store.fail_experiment(
                    experiment_id,
                    type(exc).__name__,
                )
            raise

    def _prepare_run(self, experiment_id: str) -> ExperimentCheckpoint:
        checkpoint = self.store.get_experiment(experiment_id)
        self._require_hill_climb(checkpoint.config)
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
    ) -> ExperimentCheckpoint:
        created_certifications = 0
        while True:
            checkpoint = self.store.get_experiment(experiment_id)
            if checkpoint.state is EvolutionState.COMPLETED:
                return checkpoint
            if checkpoint.state is EvolutionState.FAILED:
                raise EvolutionEngineError(checkpoint.last_error or "experiment has failed")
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
            self._propose(checkpoint)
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
        return {
            "experiment": checkpoint,
            "candidates": candidates,
            "attempts": attempts,
            "certifications": certifications,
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
        for role in (EvaluationRole.TRAIN, EvaluationRole.GATE):
            certification, was_created = self._certify(
                checkpoint,
                baseline,
                role,
            )
            created += int(was_created)
            if role is EvaluationRole.GATE:
                self.store.save_candidate_score(baseline_id, certification.score)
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
        max_variants = getattr(options, "max_candidate_variants", 0)
        if max_variants < 1:
            raise UnsupportedStrategyError("Hill Climb candidate budget is unavailable")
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
        )

    def _propose(self, checkpoint: ExperimentCheckpoint) -> None:
        generation = checkpoint.current_generation
        context = self._strategy_context(checkpoint)
        proposals = self.strategy.propose(context)
        if not proposals:
            raise EvolutionEngineError("strategy produced no candidate proposals")
        if len(proposals) > context.max_candidate_variants:
            raise EvolutionEngineError("strategy exceeded max_candidate_variants")
        candidate_ids = []
        run_suffix = checkpoint.experiment_id.removeprefix("experiment-")
        for index, proposal in enumerate(proposals, start=1):
            candidate_id = f"candidate-{run_suffix}-g{generation}-v{index}"
            version = CandidateVersion(
                candidate_id=candidate_id,
                parent_candidate_id=context.parent.candidate_id,
                generation=generation,
                tree_digest=self._tree_digest(proposal.files, proposal.fixture_behavior),
                files=proposal.files,
                fixture_behavior=proposal.fixture_behavior,
                status=CandidateStatus.PROPOSED,
            )
            self.store.add_candidate(checkpoint.experiment_id, version)
            candidate_ids.append(candidate_id)
        self.store.save_current_candidate_ids(checkpoint.experiment_id, tuple(candidate_ids))

    def _validate_candidates(self, checkpoint: ExperimentCheckpoint) -> None:
        if checkpoint.frontier_candidate_id is None:
            raise StoreIntegrityError("cannot validate candidates without an active frontier")
        parent = self.store.get_candidate(checkpoint.frontier_candidate_id).version
        allowed = checkpoint.config.mutable_paths
        for record in self.store.candidates_for_generation(
            checkpoint.experiment_id,
            checkpoint.current_generation,
        ):
            candidate = record.version
            if candidate.status is CandidateStatus.INVALID:
                continue
            try:
                self._validate_candidate(parent, candidate, allowed)
            except ValueError as exc:
                self.store.mark_candidate_invalid(candidate.candidate_id, str(exc))
                continue
            self._ensure_candidate_snapshot(checkpoint, candidate)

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
        records = self.store.candidates_for_generation(
            checkpoint.experiment_id,
            checkpoint.current_generation,
        )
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

        records = self.store.candidates_for_generation(
            checkpoint.experiment_id,
            checkpoint.current_generation,
        )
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
                        reason="a higher-scoring candidate was selected for the single frontier",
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
        self.store.save_candidate_git_snapshot(checkpoint.experiment_id, git_record)
        return candidate

    def _certify(
        self,
        checkpoint: ExperimentCheckpoint,
        candidate: CandidateVersion,
        role: EvaluationRole,
    ) -> tuple[StoredCertification, bool]:
        candidate = self._ensure_candidate_snapshot(checkpoint, candidate)
        tasks = self._tasks_for_role(checkpoint.config, role)
        if not tasks:
            raise EvolutionEngineError(f"no {role.value} fixture tasks are configured")
        contract = build_frozen_evaluation_contract(checkpoint.config, role=role)
        contract_digest = canonical_sha256(contract)
        evaluation_key = canonical_sha256(
            {
                "evaluation_key_version": 1,
                "candidate_tree_digest": candidate.tree_digest,
                "evaluation_contract_digest": contract_digest,
                "role": role.value,
                "replicate_seed": checkpoint.config.evaluation.evaluation_seed,
                "run_scope": checkpoint.experiment_id,
            }
        )
        existing = self.store.find_certification(evaluation_key)
        if existing is not None:
            return existing, False

        attempt = self.store.latest_completed_attempt(checkpoint.experiment_id, evaluation_key)
        while attempt is None:
            if self.store.count_attempts(checkpoint.experiment_id) >= (
                checkpoint.config.budgets.max_attempts
            ):
                raise AttemptBudgetExceeded(
                    "max_attempts exhausted; every failed attempt and retry consumes one slot"
                )
            pending = self.store.create_attempt(
                checkpoint.experiment_id,
                candidate.candidate_id,
                evaluation_key,
                role,
            )
            try:
                results = self.evaluator.evaluate(candidate, tasks, role)
                self._validate_task_results(tasks, results, role)
            except EvaluationExecutionError:
                self.store.fail_attempt(
                    pending.attempt_id,
                    "retryable deterministic evaluator failure",
                )
                if self.store.count_attempts(checkpoint.experiment_id) >= (
                    checkpoint.config.budgets.max_attempts
                ):
                    raise AttemptBudgetExceeded(
                        "evaluation failed and max_attempts leaves no retry slot"
                    ) from None
                continue
            except Exception:
                self.store.fail_attempt(pending.attempt_id, "invalid or failed evaluator result")
                raise
            attempt = self.store.complete_attempt(pending.attempt_id, results)

        score = score_task_results(attempt.task_results)
        receipt_digest = canonical_sha256(
            {
                "receipt_version": 1,
                "evaluation_key": evaluation_key,
                "task_results": [result.model_dump(mode="json") for result in attempt.task_results],
                "score": score,
            }
        )
        evaluation = CertifiedEvaluation(
            evaluation_key=evaluation_key,
            source_attempt_id=attempt.attempt_id,
            role=role,
            task_results=attempt.task_results,
            receipt_digest=receipt_digest,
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

    def _require_hill_climb(self, config: ExperimentDefinition) -> None:
        if config.strategy_id is not StrategyId.HILL_CLIMB:
            raise UnsupportedStrategyError("M1 implements deterministic Hill Climb only")
        if not any(task.role is EvaluationRole.TRAIN for task in config.dataset.tasks):
            raise UnsupportedStrategyError("M1 Hill Climb requires at least one train fixture")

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
