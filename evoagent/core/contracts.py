"""Minimal typed contracts for configuration, evaluation, and run provenance."""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from evoagent.core.hashing import canonical_sha256
from evoagent.core.mutation import validate_candidate_file_paths, validate_mutation_allowlist

Digest = Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")]
Identifier = Annotated[
    str,
    Field(min_length=1, max_length=96, pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]*$"),
]


class ContractModel(BaseModel):
    """Base class for immutable, closed-schema M0 contracts."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class StrategyId(StrEnum):
    HILL_CLIMB = "hill_climb"
    PPC = "ppc"


class UnknownTokenPolicy(StrEnum):
    """How a run accounts for token counters that an evaluator did not report."""

    STOP = "stop"
    RESERVE = "reserve"


class TargetId(StrEnum):
    APPROVED_CODING_AGENT = "approved-coding-agent"


class EvaluationRole(StrEnum):
    TRAIN = "train"
    GATE = "gate"
    SEALED = "sealed"


class EvaluationMode(StrEnum):
    DEMO = "DEMO"
    REAL = "REAL"


class FixtureOutcome(StrEnum):
    PASS = "pass"
    FAIL = "fail"


class TaskOutcome(StrEnum):
    PASS = "pass"
    FAIL = "fail"
    TIMEOUT = "timeout"
    INFRA_ERROR = "infra_error"


class AttemptStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCEL_REQUESTED = "cancel_requested"
    CANCELLED = "cancelled"
    INTERRUPTED = "interrupted"


class CandidateStatus(StrEnum):
    PROPOSED = "proposed"
    PROBED = "probed"
    INVALID = "invalid"
    EVALUATED = "evaluated"
    ACCEPTED = "accepted"
    REJECTED = "rejected"


class TraceProvenance(StrEnum):
    ENGINE = "engine"
    STRATEGY = "strategy"
    DETERMINISTIC_EVALUATOR = "deterministic_evaluator"


class FailureCategory(StrEnum):
    NONE = "none"
    BEHAVIORAL_FAILURE = "behavioral_failure"
    TIMEOUT = "timeout"
    INFRASTRUCTURE_ERROR = "infrastructure_error"


class TaskFixture(ContractModel):
    """A safe, deterministic task descriptor; it contains no executable code."""

    task_id: Identifier
    role: EvaluationRole
    input_digest: Digest
    expected_fixture_outcome: FixtureOutcome

    @property
    def content_digest(self) -> str:
        return canonical_sha256(
            {
                "input_digest": self.input_digest,
                "expected_fixture_outcome": self.expected_fixture_outcome,
            }
        )


class DatasetFixture(ContractModel):
    dataset_id: Literal["local-demo-v1"]
    revision: Identifier
    tasks: tuple[TaskFixture, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def reject_duplicate_task_ids(self) -> DatasetFixture:
        task_ids = [task.task_id for task in self.tasks]
        if len(task_ids) != len(set(task_ids)):
            raise ValueError("dataset task_id values must be unique")
        return self

    @property
    def content_digest(self) -> str:
        return canonical_sha256(
            [
                {
                    "task_id": task.task_id,
                    "role": task.role,
                    "content_digest": task.content_digest,
                }
                for task in self.tasks
            ]
        )


class EvaluationTaskIdentity(ContractModel):
    task_id: Identifier
    content_digest: Digest


class DatasetSplitIdentity(ContractModel):
    """Frozen, non-revealing identity for one evaluation split."""

    dataset_id: Identifier
    dataset_revision: Identifier
    role: EvaluationRole
    task_count: int = Field(strict=True, ge=0)
    content_digest: Digest


class ModelSettings(ContractModel):
    temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    top_p: float = Field(default=1.0, gt=0.0, le=1.0)
    max_output_tokens: int = Field(default=1024, strict=True, ge=1, le=1_000_000)


class ModelProfile(ContractModel):
    profile_id: Identifier
    model_id: Identifier
    settings: ModelSettings = Field(default_factory=ModelSettings)


class RuntimeProfile(ContractModel):
    runtime_id: Identifier
    runtime_version: Identifier


class EvaluatorProfile(ContractModel):
    evaluator_id: Identifier
    evaluator_version: Identifier
    metric_id: Identifier
    metric_version: Identifier


class TaskLimits(ContractModel):
    max_wall_seconds: int = Field(default=60, strict=True, ge=1, le=86_400)
    max_tool_calls: int = Field(default=20, strict=True, ge=0, le=10_000)
    max_output_bytes: int = Field(default=100_000, strict=True, ge=1, le=100_000_000)


class EvaluationSettings(ContractModel):
    mode: EvaluationMode = EvaluationMode.DEMO
    role: EvaluationRole = EvaluationRole.GATE
    model: ModelProfile
    runtime: RuntimeProfile
    evaluator: EvaluatorProfile
    task_limits: TaskLimits = Field(default_factory=TaskLimits)
    evaluation_seed: int = Field(default=0, strict=True, ge=0, le=2_147_483_647)


class BudgetLimits(ContractModel):
    max_generations: int = Field(strict=True, ge=1, le=100)
    max_attempts: int = Field(strict=True, ge=1, le=1_000)
    max_wall_seconds: int = Field(strict=True, ge=1, le=86_400)
    max_tokens: int = Field(strict=True, ge=1, le=10_000_000)
    unknown_token_policy: UnknownTokenPolicy = UnknownTokenPolicy.RESERVE
    unknown_token_reserve: int = Field(default=1_024, strict=True, ge=1, le=100_000)

    @model_validator(mode="after")
    def reserve_baseline_and_generation_attempts(self) -> BudgetLimits:
        minimum_attempts = self.max_generations + 1
        if self.max_attempts < minimum_attempts:
            raise ValueError(
                "max_attempts must cover one baseline plus at least one attempt per generation"
            )
        return self


class HillClimbOptions(ContractModel):
    max_candidate_variants: int = Field(default=1, strict=True, ge=1, le=10)


class RegularizationOptions(ContractModel):
    """Candidate filters for the PPC ablation; disabled on the plain PPC config."""

    enabled: bool = False
    max_changed_files: int = Field(default=10, strict=True, ge=1, le=1_000)
    max_changed_lines: int = Field(default=500, strict=True, ge=1, le=100_000)


class PPCOptions(ContractModel):
    probe_count: int = Field(default=2, strict=True, ge=2, le=10)
    regularization: RegularizationOptions = Field(default_factory=RegularizationOptions)


type StrategyOptions = HillClimbOptions | PPCOptions


class ExperimentDefinition(ContractModel):
    name: str = Field(min_length=1, max_length=128)
    strategy_id: StrategyId
    strategy_options: StrategyOptions = Field(default_factory=HillClimbOptions)
    target_id: TargetId
    mutable_paths: tuple[str, ...] = Field(min_length=1)
    dataset: DatasetFixture
    evaluation: EvaluationSettings
    budgets: BudgetLimits
    run_seed: int = Field(default=42, strict=True, ge=0, le=2_147_483_647)
    proposer_profile_id: Identifier = "deterministic-proposer-v1"

    @model_validator(mode="after")
    def validate_configuration_consistency(self) -> ExperimentDefinition:
        if self.strategy_id is StrategyId.PPC:
            if not isinstance(self.strategy_options, PPCOptions):
                raise ValueError("PPC requires PPCOptions with at least two train-only probes")
            train_task_count = sum(
                task.role is EvaluationRole.TRAIN for task in self.dataset.tasks
            )
            if train_task_count == 0:
                raise ValueError("PPC requires at least one train-role fixture")
            minimum_attempts = (
                2
                + self.budgets.max_generations * (self.strategy_options.probe_count + 1)
                + max(0, self.budgets.max_generations - 1)
            )
            if self.budgets.max_attempts < minimum_attempts:
                raise ValueError(
                    "PPC max_attempts must cover a baseline and each generation's probes "
                    "plus gate candidate"
                )
        if self.strategy_id is StrategyId.HILL_CLIMB and not isinstance(
            self.strategy_options, HillClimbOptions
        ):
            raise ValueError("hill_climb requires HillClimbOptions")
        if self.strategy_id is StrategyId.HILL_CLIMB:
            assert isinstance(self.strategy_options, HillClimbOptions)
            if not any(task.role is EvaluationRole.TRAIN for task in self.dataset.tasks):
                raise ValueError("hill_climb requires at least one train-role fixture")
            minimum_attempts = (
                2
                + self.budgets.max_generations * self.strategy_options.max_candidate_variants
                + max(0, self.budgets.max_generations - 1)
            )
            if self.budgets.max_attempts < minimum_attempts:
                raise ValueError(
                    "hill_climb max_attempts must cover train and gate baselines, every "
                    "configured candidate evaluation, and a train refresh between generations"
                )
        if self.evaluation.mode is not EvaluationMode.DEMO:
            raise ValueError("M0 config loading supports DEMO only; REAL mode is not implemented")
        if self.evaluation.role is not EvaluationRole.GATE:
            raise ValueError(
                "experiment certification uses gate; train is feedback-only; "
                "sealed is final-only"
            )
        if not any(task.role is self.evaluation.role for task in self.dataset.tasks):
            raise ValueError("dataset has no tasks for the selected evaluation role")
        self._validate_mutable_paths(self.mutable_paths)
        return self

    @staticmethod
    def _validate_mutable_paths(paths: tuple[str, ...]) -> None:
        validate_mutation_allowlist(paths)


class FrozenEvaluationContract(ContractModel):
    """Frozen evaluation-only properties used for cross-strategy score comparison."""

    contract_version: Literal[1] = 1
    mode: EvaluationMode
    dataset_id: Identifier
    dataset_revision: Identifier
    role: EvaluationRole
    evaluation_tasks: tuple[EvaluationTaskIdentity, ...] = Field(min_length=1)
    model: ModelProfile
    runtime: RuntimeProfile
    evaluator: EvaluatorProfile
    task_limits: TaskLimits
    evaluation_seed: int = Field(strict=True, ge=0, le=2_147_483_647)

    @model_validator(mode="after")
    def reject_duplicate_evaluation_tasks(self) -> FrozenEvaluationContract:
        task_ids = [task.task_id for task in self.evaluation_tasks]
        if len(task_ids) != len(set(task_ids)):
            raise ValueError("evaluation task_id values must be unique")
        return self


class RunManifest(ContractModel):
    """Stable per-run audit data. It intentionally contains strategy and budget settings."""

    manifest_version: Literal[1, 2] = 2
    experiment_name: str
    strategy_id: StrategyId
    strategy_options: StrategyOptions
    target_id: TargetId
    mutable_paths: tuple[str, ...]
    dataset_id: Identifier
    dataset_revision: Identifier
    dataset_content_digest: Digest
    split_identities: tuple[DatasetSplitIdentity, ...] = ()
    evaluation_contract: FrozenEvaluationContract
    budgets: BudgetLimits
    run_seed: int = Field(strict=True, ge=0, le=2_147_483_647)
    proposer_profile_id: Identifier

    @model_validator(mode="after")
    def validate_frozen_splits(self) -> RunManifest:
        roles = tuple(identity.role for identity in self.split_identities)
        if self.manifest_version == 2 and roles != tuple(EvaluationRole):
            raise ValueError("manifest v2 must freeze train, gate, and sealed split identities")
        if len(roles) != len(set(roles)):
            raise ValueError("run manifest split identities must have unique roles")
        return self


class Candidate(ContractModel):
    candidate_id: Identifier
    parent_candidate_id: Identifier | None = None
    tree_digest: Digest
    target_id: TargetId
    changed_paths: tuple[str, ...] = Field(min_length=1)
    status: CandidateStatus

    @field_validator("changed_paths")
    @classmethod
    def reject_protected_candidate_paths(cls, paths: tuple[str, ...]) -> tuple[str, ...]:
        validate_candidate_file_paths(paths)
        return paths


class TaskResult(ContractModel):
    task_id: Identifier
    role: EvaluationRole
    outcome: TaskOutcome
    wall_seconds: float | None = Field(default=None, ge=0.0)
    input_tokens: int | None = Field(default=None, strict=True, ge=0)
    output_tokens: int | None = Field(default=None, strict=True, ge=0)
    cost_usd: float | None = Field(default=None, ge=0.0)


class EvaluationAttempt(ContractModel):
    attempt_id: Identifier
    evaluation_key: Digest
    role: EvaluationRole
    status: AttemptStatus
    task_results: tuple[TaskResult, ...] = ()
    wall_seconds: float | None = Field(default=None, ge=0.0)


class CertifiedEvaluation(ContractModel):
    evaluation_key: Digest
    source_attempt_id: Identifier
    role: EvaluationRole
    task_results: tuple[TaskResult, ...] = Field(min_length=1)
    receipt_digest: Digest

    @model_validator(mode="after")
    def validate_certified_result(self) -> CertifiedEvaluation:
        if any(result.role is not self.role for result in self.task_results):
            raise ValueError("certified evaluation task results must match its role")
        task_ids = [result.task_id for result in self.task_results]
        if len(task_ids) != len(set(task_ids)):
            raise ValueError("certified evaluation task IDs must be unique")
        return self


class TraceEvent(ContractModel):
    event_id: Identifier
    task_id: Identifier | None = None
    candidate_id: Identifier | None = None
    source_attempt_id: Identifier | None = None
    stage_id: Identifier
    ordinal: int = Field(strict=True, ge=0)
    event_type: Identifier
    provenance: TraceProvenance = TraceProvenance.ENGINE
    role: EvaluationRole | None = None
    observed_fact: str | None = Field(default=None, max_length=240)
    failure_category: FailureCategory | None = None
    observation_digest: Digest | None = None
    hypothesis_digest: Digest | None = None
    elapsed_ms: int | None = Field(default=None, strict=True, ge=0)
    input_tokens: int | None = Field(default=None, strict=True, ge=0)
    output_tokens: int | None = Field(default=None, strict=True, ge=0)
    cost_usd: float | None = Field(default=None, ge=0.0)
    evidence_refs: tuple[Identifier, ...] = ()
    lesson_ids: tuple[Identifier, ...] = ()


class Job(ContractModel):
    job_id: Identifier
    status: JobStatus
    attempt_number: int = Field(default=1, strict=True, ge=1)
    stage_checkpoint: Identifier | None = None

