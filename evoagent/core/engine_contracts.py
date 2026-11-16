"""Typed contracts for the deterministic M1 evolution loop."""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import Field, field_validator, model_validator

from evoagent.core.contracts import (
    CandidateStatus,
    ContractModel,
    Digest,
    EvaluationRole,
    FailureCategory,
    Identifier,
    TaskOutcome,
    TaskResult,
)
from evoagent.core.mutation import validate_candidate_file_paths


class EvolutionState(StrEnum):
    INITIALIZED = "initialized"
    BASELINING = "baselining"
    ANALYZING = "analyzing"
    PROPOSING = "proposing"
    PROBING = "probing"
    COMPOSING = "composing"
    VALIDATING = "validating"
    EVALUATING = "evaluating"
    DECIDING = "deciding"
    RECORDED = "recorded"
    NEXT_GENERATION = "next_generation"
    INTERRUPTED = "interrupted"
    FAILED = "failed"
    COMPLETED = "completed"


EVOLUTION_TRANSITIONS: dict[EvolutionState, frozenset[EvolutionState]] = {
    EvolutionState.INITIALIZED: frozenset({EvolutionState.BASELINING, EvolutionState.FAILED}),
    EvolutionState.BASELINING: frozenset(
        {EvolutionState.ANALYZING, EvolutionState.INTERRUPTED, EvolutionState.FAILED}
    ),
    EvolutionState.ANALYZING: frozenset(
        {EvolutionState.PROPOSING, EvolutionState.INTERRUPTED, EvolutionState.FAILED}
    ),
    EvolutionState.PROPOSING: frozenset(
        {
            EvolutionState.PROBING,
            EvolutionState.VALIDATING,
            EvolutionState.INTERRUPTED,
            EvolutionState.FAILED,
        }
    ),
    EvolutionState.PROBING: frozenset(
        {EvolutionState.COMPOSING, EvolutionState.INTERRUPTED, EvolutionState.FAILED}
    ),
    EvolutionState.COMPOSING: frozenset(
        {EvolutionState.VALIDATING, EvolutionState.INTERRUPTED, EvolutionState.FAILED}
    ),
    EvolutionState.VALIDATING: frozenset(
        {EvolutionState.EVALUATING, EvolutionState.INTERRUPTED, EvolutionState.FAILED}
    ),
    EvolutionState.EVALUATING: frozenset(
        {EvolutionState.DECIDING, EvolutionState.INTERRUPTED, EvolutionState.FAILED}
    ),
    EvolutionState.DECIDING: frozenset(
        {EvolutionState.RECORDED, EvolutionState.INTERRUPTED, EvolutionState.FAILED}
    ),
    EvolutionState.RECORDED: frozenset(
        {EvolutionState.NEXT_GENERATION, EvolutionState.COMPLETED, EvolutionState.FAILED}
    ),
    EvolutionState.NEXT_GENERATION: frozenset(
        {EvolutionState.ANALYZING, EvolutionState.INTERRUPTED, EvolutionState.FAILED}
    ),
    EvolutionState.INTERRUPTED: frozenset(
        {
            EvolutionState.BASELINING,
            EvolutionState.ANALYZING,
            EvolutionState.PROPOSING,
            EvolutionState.PROBING,
            EvolutionState.COMPOSING,
            EvolutionState.VALIDATING,
            EvolutionState.EVALUATING,
            EvolutionState.DECIDING,
            EvolutionState.NEXT_GENERATION,
            EvolutionState.FAILED,
        }
    ),
    EvolutionState.FAILED: frozenset(),
    EvolutionState.COMPLETED: frozenset(),
}


class FixtureBehavior(StrEnum):
    BASELINE = "baseline"
    IMPROVE = "improve"
    REGRESS = "regress"


class PublicTrainTask(ContractModel):
    """A train task descriptor without its protected expected outcome."""

    task_id: Identifier
    input_digest: Digest
    role: Literal[EvaluationRole.TRAIN] = EvaluationRole.TRAIN


class TrainingFeedback(ContractModel):
    """Train-only evaluator observations visible to the optimization strategy."""

    tasks: tuple[PublicTrainTask, ...] = Field(min_length=1)
    results: tuple[TaskResult, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_train_only_feedback(self) -> TrainingFeedback:
        if any(result.role is not EvaluationRole.TRAIN for result in self.results):
            raise ValueError("strategy feedback may contain train results only")
        task_ids = {task.task_id for task in self.tasks}
        result_ids = {result.task_id for result in self.results}
        if task_ids != result_ids:
            raise ValueError("training feedback tasks and results must have matching IDs")
        return self

    @property
    def passed_count(self) -> int:
        return sum(result.outcome is TaskOutcome.PASS for result in self.results)

    @property
    def task_count(self) -> int:
        return len(self.results)


class CandidateFile(ContractModel):
    path: str = Field(min_length=1, max_length=240)
    contents: str = Field(max_length=100_000)


class CandidateVersion(ContractModel):
    candidate_id: Identifier
    parent_candidate_id: Identifier | None = None
    generation: int = Field(strict=True, ge=0)
    tree_digest: Digest
    files: tuple[CandidateFile, ...] = Field(min_length=1)
    fixture_behavior: FixtureBehavior
    status: CandidateStatus
    score: float | None = Field(default=None, ge=0.0, le=1.0)
    decision_reason: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def validate_snapshot_digest(self) -> CandidateVersion:
        paths = [file.path for file in self.files]
        if paths != sorted(paths) or len(paths) != len(set(paths)):
            raise ValueError("candidate files must have unique paths in sorted order")
        return self


class CandidateGitSnapshotRecord(ContractModel):
    """Immutable Git provenance stored separately from the candidate content snapshot."""

    candidate_id: Identifier
    parent_candidate_id: Identifier | None = None
    commit_id: str = Field(pattern=r"^[0-9a-f]{40,64}$")
    parent_commit_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{40,64}$")
    tree_id: str = Field(pattern=r"^[0-9a-f]{40,64}$")
    diff_digest: Digest
    changed_paths: tuple[str, ...] = Field(min_length=1)

    @field_validator("changed_paths")
    @classmethod
    def validate_changed_paths(cls, paths: tuple[str, ...]) -> tuple[str, ...]:
        if paths != tuple(sorted(paths)):
            raise ValueError("Git diff paths must be sorted")
        validate_candidate_file_paths(paths)
        return paths

    @model_validator(mode="after")
    def validate_parent_identity(self) -> CandidateGitSnapshotRecord:
        if self.parent_candidate_id is None and self.parent_commit_id is not None:
            raise ValueError("baseline Git snapshot cannot have a parent commit")
        if self.parent_candidate_id is not None and self.parent_commit_id is None:
            raise ValueError("child Git snapshot must record its parent commit")
        return self


class FinalCandidateFreezeRecord(ContractModel):
    """Persisted binding between an accepted frontier and its verified Git snapshot."""

    experiment_id: Identifier
    candidate_id: Identifier
    candidate_tree_digest: Digest
    git_commit: str = Field(pattern=r"^[0-9a-f]{40,64}$")
    git_tree_id: str = Field(pattern=r"^[0-9a-f]{40,64}$")
    diff_digest: Digest
    created_at: str = Field(min_length=1)


class SealedEvaluationAuthorizationRecord(ContractModel):
    """Persisted explicit approval for one frozen final candidate assessment."""

    authorization_id: Identifier
    experiment_id: Identifier
    candidate_id: Identifier
    candidate_tree_digest: Digest
    git_commit: str = Field(pattern=r"^[0-9a-f]{40,64}$")
    authorized_at: str = Field(min_length=1)


class CandidateProposal(ContractModel):
    files: tuple[CandidateFile, ...] = Field(min_length=1)
    fixture_behavior: FixtureBehavior


class StrategyParent(ContractModel):
    """Candidate content identity without evaluator scores or admission decisions."""

    candidate_id: Identifier
    generation: int = Field(strict=True, ge=0)
    tree_digest: Digest
    files: tuple[CandidateFile, ...] = Field(min_length=1)


class FailureClassification(ContractModel):
    task_id: Identifier
    role: EvaluationRole
    outcome: TaskOutcome
    category: FailureCategory
    observed_fact: str = Field(min_length=1, max_length=240)


class TrainLesson(ContractModel):
    lesson_id: Identifier
    source_generation: int = Field(strict=True, ge=1)
    source_role: Literal[EvaluationRole.TRAIN] = EvaluationRole.TRAIN
    recommended_behavior: FixtureBehavior
    observation_summary: str = Field(min_length=1, max_length=240)
    task_ids: tuple[Identifier, ...] = Field(min_length=1)
    evidence_trace_ids: tuple[Identifier, ...] = Field(min_length=1)


class PPCProbeEvidence(ContractModel):
    probe_index: int = Field(strict=True, ge=1)
    candidate_id: Identifier
    attempt_id: Identifier
    role: Literal[EvaluationRole.TRAIN] = EvaluationRole.TRAIN
    behavior: FixtureBehavior
    score: float = Field(ge=0.0, le=1.0)
    task_results: tuple[TaskResult, ...] = Field(min_length=1)
    trace_event_ids: tuple[Identifier, ...] = Field(min_length=1)
    elapsed_ms: int | None = Field(default=None, strict=True, ge=0)

    @model_validator(mode="after")
    def validate_train_evidence(self) -> PPCProbeEvidence:
        if any(result.role is not EvaluationRole.TRAIN for result in self.task_results):
            raise ValueError("PPC probe evidence must contain train results only")
        if len({result.task_id for result in self.task_results}) != len(self.task_results):
            raise ValueError("PPC probe task results must have unique task IDs")
        return self

    @property
    def lesson_summary(self) -> str:
        """Render the lesson conclusion directly from persisted probe outcomes."""
        pass_count = sum(result.outcome is TaskOutcome.PASS for result in self.task_results)
        return (
            f"Train probe {self.probe_index} ({self.behavior.value}) passed "
            f"{pass_count}/{len(self.task_results)} tasks under the recorded "
            "pass-fraction comparison."
        )


class StrategyContext(ContractModel):
    """The complete optimizer input; it deliberately has no gate or sealed labels."""

    generation: int = Field(strict=True, ge=1)
    parent: StrategyParent
    training_feedback: TrainingFeedback
    mutable_paths: tuple[str, ...] = Field(min_length=1)
    max_candidate_variants: int = Field(strict=True, ge=1, le=10)
    run_seed: int = Field(strict=True, ge=0, le=2_147_483_647)
    train_lessons: tuple[TrainLesson, ...] = ()


class CandidateDecision(ContractModel):
    candidate_id: Identifier
    status: Literal[CandidateStatus.ACCEPTED, CandidateStatus.REJECTED, CandidateStatus.INVALID]
    score: float | None = Field(default=None, ge=0.0, le=1.0)
    reason: str = Field(min_length=1, max_length=500)


class StateEventView(ContractModel):
    sequence: int = Field(strict=True, ge=1)
    trace_id: Identifier
    from_state: EvolutionState | None
    to_state: EvolutionState
    generation: int = Field(strict=True, ge=0)
    candidate_id: Identifier | None = None
    payload: dict[str, str | int | float | bool | None] = Field(default_factory=dict)
    occurred_at: str = Field(min_length=1)
