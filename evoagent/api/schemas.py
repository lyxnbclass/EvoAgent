"""Typed, privacy-conscious response models for the local dashboard API."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from evoagent.core.contracts import (
    BudgetLimits,
    Identifier,
    RegularizationOptions,
    StrategyId,
    TargetId,
)


class APIModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ErrorDetail(APIModel):
    code: str
    message: str
    details: dict[str, object] = Field(default_factory=dict)
    request_id: str


class ErrorEnvelope(APIModel):
    error: ErrorDetail


class StrategyRegistryItem(APIModel):
    id: StrategyId
    label: str
    regularization_available: bool


class StrategyRegistryResponse(APIModel):
    data: tuple[StrategyRegistryItem, ...]


class DatasetRegistryItem(APIModel):
    id: str
    revision: str
    mode: str
    split_counts: dict[str, int]
    digest: str


class DatasetRegistryResponse(APIModel):
    data: tuple[DatasetRegistryItem, ...]


class ExperimentCreateRequest(APIModel):
    name: str = Field(min_length=1, max_length=128)
    dataset_id: Identifier = "local-demo-v1"
    model_profile_id: Identifier = "deterministic-evaluator-v1"
    strategy: StrategyId
    regularization: RegularizationOptions = Field(default_factory=RegularizationOptions)
    target_id: TargetId = TargetId.APPROVED_CODING_AGENT
    budgets: BudgetLimits
    seed: int = Field(default=42, strict=True, ge=0, le=2_147_483_647)


class ExperimentCreatedResponse(APIModel):
    experiment_id: str
    name: str
    strategy: StrategyId
    mode: str
    status: str
    run_manifest_hash: str
    score_comparability_key: str


class EnqueueRunResponse(APIModel):
    run_id: str
    job_id: str
    status: str
    run_manifest_hash: str
    score_comparability_key: str
    mode: str


class EmptyRunRequest(APIModel):
    """Run and resume currently accept no options beyond their path and key."""


class JobView(APIModel):
    job_id: str
    experiment_id: str
    operation: str
    status: str
    attempt_number: int
    stage_checkpoint: str | None
    progress: dict[str, object]
    heartbeat_at: str | None
    created_at: str
    updated_at: str
    error: str | None


class ScoreSummary(APIModel):
    split: str = "gate"
    successes: int = Field(ge=0)
    task_count: int = Field(ge=0)
    score: float | None = Field(default=None, ge=0.0, le=1.0)
    measurement_status: str = "measured"


class UsageBucketView(APIModel):
    attempts: int = Field(ge=0)
    provider_requests: int = Field(ge=0)
    wall_seconds: float | None = Field(default=None, ge=0.0)
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    cost_usd: float | None = Field(default=None, ge=0.0)
    reserved_tokens: int = Field(ge=0)


class UsageSummary(APIModel):
    attempts: int = Field(ge=0)
    provider_requests: int = Field(ge=0)
    wall_seconds: float | None = Field(default=None, ge=0.0)
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    cost_usd: float | None = Field(default=None, ge=0.0)
    reserved_tokens: int = Field(ge=0)
    tokens_accounted_for_budget: int = Field(ge=0)
    search: UsageBucketView
    final_evaluation: UsageBucketView


class BudgetView(APIModel):
    max_generations: int
    max_attempts: int
    max_provider_requests: int
    max_wall_seconds: int
    max_tokens: int
    unknown_token_policy: str
    unknown_token_reserve: int


class ExperimentListItem(APIModel):
    experiment_id: str
    name: str
    strategy: str
    mode: str
    dataset_id: str
    dataset_revision: str
    model_profile_id: str
    model_id: str
    status: str
    current_generation: int
    created_at: str
    updated_at: str
    latest_gate_score: ScoreSummary
    run_manifest_hash: str
    score_comparability_key: str


class ExperimentListResponse(APIModel):
    data: tuple[ExperimentListItem, ...]
    page: int
    page_size: int
    total: int


class ExperimentDetail(APIModel):
    experiment_id: str
    name: str
    strategy: str
    strategy_options: dict[str, object]
    mode: str
    dataset_id: str
    dataset_revision: str
    split_counts: dict[str, int]
    model_profile_id: str
    model_id: str
    model_settings: dict[str, object]
    runtime_id: str
    runtime_version: str
    evaluator_id: str
    evaluator_version: str
    metric_id: str
    metric_version: str
    evaluation_seed: int
    status: str
    current_generation: int
    created_at: str
    updated_at: str
    frontier_candidate_id: str | None
    run_manifest_hash: str
    score_comparability_key: str
    gate_score: ScoreSummary
    budget: BudgetView
    usage: UsageSummary
    sealed_access: str = "final-only"
    last_error: str | None
    latest_job: JobView | None = None


class CandidateView(APIModel):
    candidate_id: str
    parent_candidate_id: str | None
    generation: int
    status: str
    gate_score: ScoreSummary
    decision_reason: str | None
    changed_paths: tuple[str, ...]
    git_commit: str | None
    git_tree_id: str | None
    diff_digest: str | None


class CandidateListResponse(APIModel):
    data: tuple[CandidateView, ...]


class GenerationView(APIModel):
    generation: int
    state: str | None
    candidates: tuple[CandidateView, ...]


class GenerationListResponse(APIModel):
    data: tuple[GenerationView, ...]


class TaskOutcomeView(APIModel):
    candidate_id: str
    generation: int
    role: str
    source_kind: str
    probe_index: int | None
    task_id: str
    outcome: str
    wall_seconds: float | None
    input_tokens: int | None
    output_tokens: int | None
    cost_usd: float | None
    tool_call_count: int
    model_response_digest: str | None
    score: float


class TaskListResponse(APIModel):
    data: tuple[TaskOutcomeView, ...]
    page: int
    page_size: int
    total: int


class TimelineEvent(APIModel):
    event_id: str
    kind: str
    occurred_at: str | None
    generation: int
    candidate_id: str | None
    from_state: str | None
    to_state: str | None
    stage_id: str | None
    event_type: str | None
    role: str | None
    observed_fact: str | None
    failure_category: str | None
    elapsed_ms: int | None
    evidence_refs: tuple[str, ...] = ()
    lesson_ids: tuple[str, ...] = ()


class EventListResponse(APIModel):
    data: tuple[TimelineEvent, ...]


class RunSummary(APIModel):
    run_id: str
    experiment_id: str
    status: str
    phase: str
    mode: str
    current_generation: int
    max_generations: int
    run_manifest_hash: str
    score_comparability_key: str
    gate_score: ScoreSummary
    usage: UsageSummary
    last_error: str | None


class RunSummaryResponse(APIModel):
    data: RunSummary


class ComparisonRequest(APIModel):
    run_ids: tuple[Identifier, ...] = Field(min_length=2, max_length=20)
    require_equal_budget: bool = False


class ComparisonRun(APIModel):
    run_id: str
    experiment_id: str
    name: str
    strategy: str
    mode: str
    status: str
    run_manifest_hash: str
    score_comparability_key: str
    gate_score: ScoreSummary
    usage: UsageSummary
    budget: BudgetView
    search_budget_fingerprint: str
    task_outcomes: dict[str, str]


class ComparisonResponse(APIModel):
    score_comparability_key: str
    gate_scores_comparable: bool
    search_budgets_identical: bool
    equal_budget_comparison: bool
    require_equal_budget: bool
    differing_evaluation_fields: tuple[str, ...]
    runs: tuple[ComparisonRun, ...]
