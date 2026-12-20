"""Minimal typed contracts for configuration, evaluation, and run provenance."""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from evoagent.core.hashing import canonical_sha256
from evoagent.core.mutation import validate_candidate_file_paths, validate_mutation_allowlist

EVALUATION_IDENTITY_SOURCE_FILES_V2 = tuple(
    sorted(
        (
            "evoagent/core/config.py",
            "evoagent/core/contracts.py",
            "evoagent/core/engine.py",
            "evoagent/core/hashing.py",
            "evoagent/evaluation/coding_benchmark.py",
            "evoagent/evaluation/coding_tasks.py",
            "evoagent/evaluation/execution.py",
            "evoagent/evaluation/offline_replay.py",
            "evoagent/evaluation/receipts.py",
            "evoagent/evaluation/scorer_identity.py",
            "evoagent/evaluation/scoring.py",
            "evoagent/runtime/provider.py",
            "evoagent/runtime/sandbox.py",
            "evoagent/storage/candidate_git.py",
            "evoagent/storage/model_artifacts.py",
            "evoagent/storage/sqlite_store.py",
            "evoagent/worker.py",
        )
    )
)
EVALUATION_IDENTITY_SOURCE_FILES_V3 = tuple(
    sorted(
        (
            *EVALUATION_IDENTITY_SOURCE_FILES_V2,
            "evoagent/core/budgets.py",
            "evoagent/core/engine_contracts.py",
            "evoagent/evaluation/splits.py",
        )
    )
)
EVALUATION_IDENTITY_SOURCE_FILES_V4 = ()
_EVALUATION_IDENTITY_SOURCE_FILES = {
    "evoagent-evaluation-identity-v2": EVALUATION_IDENTITY_SOURCE_FILES_V2,
    "evoagent-evaluation-identity-v3": EVALUATION_IDENTITY_SOURCE_FILES_V3,
}

Digest = Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")]
Identifier = Annotated[
    str,
    Field(min_length=1, max_length=96, pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]*$"),
]
ProviderFailureCategory = Literal[
    "missing_key", "http_error", "connection_error", "timeout", "invalid_response"
]
_REGISTERED_DATASET_IDS = frozenset({"local-demo-v1", "evoagent-coding-mini-v1"})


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


class ProviderRequestStatus(StrEnum):
    """Durable lifecycle for one potentially billable model HTTP request."""

    RESERVED = "reserved"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class BaselineProtocol(StrEnum):
    """How a run defines its generation-zero baseline."""

    REFERENCE = "reference-v1"
    MODEL_GENERATED_TRAIN_ONCE = "model-generated-train-once-v1"
    MODEL_GENERATED_SHARED_CONTEXT = "model-generated-shared-context-v2"

    @property
    def is_model_generated(self) -> bool:
        return self in {
            BaselineProtocol.MODEL_GENERATED_TRAIN_ONCE,
            BaselineProtocol.MODEL_GENERATED_SHARED_CONTEXT,
        }

    @property
    def uses_shared_public_context(self) -> bool:
        return self is BaselineProtocol.MODEL_GENERATED_SHARED_CONTEXT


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
    dataset_id: Identifier
    revision: Identifier
    tasks: tuple[TaskFixture, ...] = Field(min_length=1)

    @field_validator("dataset_id")
    @classmethod
    def require_registered_dataset(cls, value: str) -> str:
        if value not in _REGISTERED_DATASET_IDS:
            raise ValueError("dataset_id is not a registered dataset")
        return value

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
    provider_id: Literal["deterministic", "openai-compatible"] = Field(
        default="deterministic",
        exclude_if=lambda value: value == "deterministic",
    )
    provider_endpoint: str | None = Field(default=None, exclude_if=lambda value: value is None)
    request_timeout_seconds: int = Field(
        default=20,
        strict=True,
        ge=1,
        le=600,
        exclude_if=lambda value: value == 20,
    )
    settings: ModelSettings = Field(default_factory=ModelSettings)

    @model_validator(mode="after")
    def validate_provider_profile(self) -> ModelProfile:
        if self.provider_id == "deterministic":
            if self.provider_endpoint is not None:
                raise ValueError("deterministic profiles cannot configure provider credentials")
            return self
        if self.provider_endpoint is None:
            raise ValueError("openai-compatible profiles require provider_endpoint")
        parsed = urlsplit(self.provider_endpoint)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or any(ord(character) < 0x21 for character in self.provider_endpoint)
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("provider_endpoint must be an HTTPS URL without credentials or query")
        return self


class RuntimeProfile(ContractModel):
    runtime_id: Identifier
    runtime_version: Identifier
    container_image: str | None = Field(default=None, exclude_if=lambda value: value is None)
    container_image_digest: Digest | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
    )

    @field_validator("container_image")
    @classmethod
    def validate_container_image(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not value or len(value) > 255 or any(ord(char) < 0x21 for char in value):
            raise ValueError("container_image must be a non-empty local image reference")
        if any(char in value for char in "\\\\;$`|&<>\"' "):
            raise ValueError("container_image contains unsupported characters")
        return value

    @model_validator(mode="after")
    def require_image_reference_for_digest(self) -> RuntimeProfile:
        if self.container_image_digest is not None and self.container_image is None:
            raise ValueError("container_image_digest requires container_image")
        return self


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
    baseline_protocol: BaselineProtocol = BaselineProtocol.REFERENCE


class BudgetLimits(ContractModel):
    max_generations: int = Field(strict=True, ge=1, le=100)
    max_attempts: int = Field(strict=True, ge=1, le=1_000)
    max_provider_requests: int = Field(default=1_000, strict=True, ge=1, le=100_000)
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
        if self.evaluation.mode is EvaluationMode.DEMO:
            if self.evaluation.model.provider_id != "deterministic":
                raise ValueError("DEMO mode requires the deterministic model profile")
        else:
            if self.evaluation.model.provider_id != "openai-compatible":
                raise ValueError("REAL mode requires an openai-compatible provider profile")
            if self.evaluation.runtime.container_image is None:
                raise ValueError("REAL mode requires a pinned local container image profile")
            if self.evaluation.task_limits.max_tool_calls < 1:
                raise ValueError("REAL mode requires at least one allowed model tool call")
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


class PublicTaskExample(ContractModel):
    """One immutable example explicitly permitted in model prompts."""

    input: str = Field(min_length=1, max_length=1_000)
    output: str = Field(min_length=1, max_length=1_000)


class PublicTaskContext(ContractModel):
    """Recoverable public task material; never includes scorer cases or answers."""

    context_version: Identifier
    logical_task_id: Identifier
    statement: str = Field(min_length=1, max_length=8_000)
    examples: tuple[PublicTaskExample, ...] = Field(max_length=100)
    function_name: Identifier
    function_signature: str = Field(min_length=1, max_length=500)


class FrozenEvaluationContract(ContractModel):
    """Frozen evaluation-only properties used for cross-strategy score comparison."""

    contract_version: Literal[2, 3, 4, 5] = 2
    mode: EvaluationMode
    baseline_protocol: BaselineProtocol = BaselineProtocol.REFERENCE
    dataset_id: Identifier
    dataset_revision: Identifier
    role: EvaluationRole
    evaluation_tasks: tuple[EvaluationTaskIdentity, ...] = Field(min_length=1)
    model: ModelProfile
    runtime: RuntimeProfile
    evaluator: EvaluatorProfile
    task_limits: TaskLimits
    evaluation_seed: int = Field(strict=True, ge=0, le=2_147_483_647)
    scorer_identity_digest: Digest | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
    )
    evaluation_identity_digest: Digest | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
    )
    source_bundle_digest: Digest | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
    )

    @model_validator(mode="after")
    def reject_duplicate_evaluation_tasks(self) -> FrozenEvaluationContract:
        task_ids = [task.task_id for task in self.evaluation_tasks]
        if len(task_ids) != len(set(task_ids)):
            raise ValueError("evaluation task_id values must be unique")
        if self.contract_version == 5 and (
            self.evaluation_identity_digest is None or self.source_bundle_digest is None
        ):
            raise ValueError("frozen evaluation contract v5 must bind a source bundle")
        if self.contract_version < 5 and self.source_bundle_digest is not None:
            raise ValueError("legacy evaluation contracts cannot contain a source bundle")
        return self


class RunManifest(ContractModel):
    """Stable per-run audit data. It intentionally contains strategy and budget settings."""

    manifest_version: Literal[1, 2, 3, 4, 5] = 3
    experiment_name: str
    strategy_id: StrategyId
    strategy_options: StrategyOptions
    target_id: TargetId
    mutable_paths: tuple[str, ...]
    dataset_id: Identifier
    dataset_revision: Identifier
    dataset_content_digest: Digest
    split_identities: tuple[DatasetSplitIdentity, ...] = ()
    public_task_contexts: tuple[PublicTaskContext, ...] = ()
    evaluation_contract: FrozenEvaluationContract
    budgets: BudgetLimits
    run_seed: int = Field(strict=True, ge=0, le=2_147_483_647)
    proposer_profile_id: Identifier
    source_bundle_digest: Digest | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
    )
    source_manifest_digest: Digest | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
    )

    @model_validator(mode="after")
    def validate_frozen_splits(self) -> RunManifest:
        roles = tuple(identity.role for identity in self.split_identities)
        if self.manifest_version == 2 and roles != tuple(EvaluationRole):
            raise ValueError("manifest v2 must freeze train, gate, and sealed split identities")
        if len(roles) != len(set(roles)):
            raise ValueError("run manifest split identities must have unique roles")
        if self.manifest_version == 4 and not self.public_task_contexts:
            raise ValueError("run manifest v4 must contain frozen public task contexts")
        if self.manifest_version == 5 and (
            not self.public_task_contexts
            or self.source_bundle_digest is None
            or self.source_manifest_digest is None
            or self.evaluation_contract.source_bundle_digest != self.source_bundle_digest
        ):
            raise ValueError("run manifest v5 must bind a complete frozen source bundle")
        if self.manifest_version < 5 and (
            self.source_bundle_digest is not None or self.source_manifest_digest is not None
        ):
            raise ValueError("legacy run manifests cannot contain a source bundle")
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
    tool_call_count: int = Field(default=0, strict=True, ge=0, exclude_if=lambda value: value == 0)
    model_response_digest: Digest | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
    )
    code_artifact_id: Identifier | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
    )
    code_artifact_sha256: Digest | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
    )
    code_artifact_size_bytes: int | None = Field(
        default=None,
        strict=True,
        ge=1,
        le=100_000,
        exclude_if=lambda value: value is None,
    )
    code_artifact_status: Literal["stored_and_verified"] | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
    )
    task_content_digest: Digest | None = Field(default=None, exclude_if=lambda value: value is None)
    code_artifact_origin_attempt_id: Identifier | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
    )
    code_artifact_origin_task_id: Identifier | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
    )

    @model_validator(mode="after")
    def validate_code_artifact_reference(self) -> TaskResult:
        reference_fields = (
            self.code_artifact_id,
            self.code_artifact_sha256,
            self.code_artifact_size_bytes,
            self.code_artifact_status,
            self.task_content_digest,
        )
        if all(value is None for value in reference_fields):
            return self
        if any(value is None for value in reference_fields):
            raise ValueError("model-generated task results require a complete artifact reference")
        assert self.code_artifact_sha256 is not None
        expected_id = f"artifact-{self.code_artifact_sha256.removeprefix('sha256:')}"
        if self.code_artifact_id != expected_id:
            raise ValueError("model-generated task result artifact ID does not match its digest")
        if (self.code_artifact_origin_attempt_id is None) != (
            self.code_artifact_origin_task_id is None
        ):
            raise ValueError("model-generated task origin requires both attempt and task IDs")
        return self


class ProviderRequestRecord(ContractModel):
    """Safe, persisted accounting for one provider request reservation."""

    request_id: Identifier
    experiment_id: Identifier
    candidate_id: Identifier
    attempt_id: Identifier
    task_id: Identifier
    role: EvaluationRole
    status: ProviderRequestStatus
    input_tokens: int | None = Field(default=None, strict=True, ge=0)
    output_tokens: int | None = Field(default=None, strict=True, ge=0)
    input_token_reserve: int | None = Field(default=None, strict=True, ge=0)
    output_token_limit: int | None = Field(default=None, strict=True, ge=0)
    dispatched_at: str | None = None
    outcome_unknown: bool = False
    failure_category: ProviderFailureCategory | None = None
    http_status: int | None = Field(default=None, strict=True, ge=100, le=599)
    created_at: str
    finished_at: str | None = None


class ModelOutputArtifactEvidence(ContractModel):
    """Immutable database association between source bytes and one evaluation attempt."""

    evidence_id: Identifier
    artifact_id: Identifier
    artifact_sha256: Digest
    byte_length: int = Field(strict=True, ge=1, le=100_000)
    storage_path: str = Field(pattern=r"^sha256/[0-9a-f]{2}/[0-9a-f]{64}\.py$")
    experiment_id: Identifier
    candidate_id: Identifier
    attempt_id: Identifier
    task_id: Identifier
    role: EvaluationRole
    task_content_digest: Digest
    provenance_json: dict[str, object]


class ScorerSourceFile(ContractModel):
    """Content identity for one complete scorer source module."""

    path: str = Field(min_length=1, max_length=240)
    source_digest: Digest
    byte_length: int = Field(strict=True, ge=1)


class ScorerIdentity(ContractModel):
    """Immutable source and frozen evaluation settings for a receipt."""

    manifest_version: Literal["evoagent-scorer-source-manifest-v1"]
    files: tuple[ScorerSourceFile, ...] = Field(min_length=1)
    evaluation_config_digest: Digest
    digest: Digest

    @model_validator(mode="after")
    def validate_identity_digest(self) -> ScorerIdentity:
        expected = canonical_sha256(
            {
                "manifest_version": self.manifest_version,
                "files": [item.model_dump(mode="json") for item in self.files],
                "evaluation_config_digest": self.evaluation_config_digest,
            }
        )
        if self.digest != expected:
            raise ValueError("scorer identity digest does not match its manifest")
        paths = tuple(item.path for item in self.files)
        if paths != tuple(sorted(paths)) or len(paths) != len(set(paths)):
            raise ValueError("scorer identity files must be uniquely sorted")
        return self


class EvaluationIdentityManifest(ContractModel):
    """Frozen source, scorer configuration, and public-prompt identity."""

    manifest_version: Literal[
        "evoagent-evaluation-identity-v2",
        "evoagent-evaluation-identity-v3",
        "evoagent-evaluation-identity-v4",
    ]
    files: tuple[ScorerSourceFile, ...] = Field(min_length=1)
    evaluation_config_digest: Digest
    public_context_digest: Digest
    public_task_contexts: tuple[PublicTaskContext, ...] = Field(min_length=1)
    source_bundle_digest: Digest | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
    )
    source_manifest_digest: Digest | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
    )
    source_bundle_ref: str | None = Field(
        default=None,
        pattern=r"^sha256/[0-9a-f]{2}/[0-9a-f]{64}\.zip$",
        exclude_if=lambda value: value is None,
    )
    digest: Digest

    @model_validator(mode="after")
    def validate_evaluation_identity(self) -> EvaluationIdentityManifest:
        paths = tuple(item.path for item in self.files)
        if self.manifest_version != "evoagent-evaluation-identity-v4":
            expected_paths = _EVALUATION_IDENTITY_SOURCE_FILES[self.manifest_version]
            if paths != expected_paths:
                raise ValueError("evaluation identity files do not match the versioned manifest")
        elif paths != tuple(sorted(paths)) or len(paths) != len(set(paths)):
            raise ValueError("source bundle files must be uniquely sorted")
        v4_bundle_fields = (
            self.source_bundle_digest,
            self.source_manifest_digest,
            self.source_bundle_ref,
        )
        if self.manifest_version == "evoagent-evaluation-identity-v4":
            if (
                self.source_bundle_digest is None
                or self.source_manifest_digest is None
                or self.source_bundle_ref is None
            ):
                raise ValueError("evaluation identity v4 requires a complete source bundle ref")
            expected_ref = (
                f"sha256/{self.source_bundle_digest.removeprefix('sha256:')[:2]}/"
                f"{self.source_bundle_digest.removeprefix('sha256:')}.zip"
            )
            if self.source_bundle_ref != expected_ref:
                raise ValueError("source bundle reference does not match its digest")
            expected_source_manifest = canonical_sha256(
                {
                    "bundle_version": "evoagent-python-source-bundle-v1",
                    "files": [item.model_dump(mode="json") for item in self.files],
                }
            )
            if self.source_manifest_digest != expected_source_manifest:
                raise ValueError("source bundle manifest digest does not match file entries")
        elif any(value is not None for value in v4_bundle_fields):
            raise ValueError("legacy evaluation identities cannot contain a source bundle")
        contexts = tuple(
            sorted(self.public_task_contexts, key=lambda item: item.logical_task_id)
        )
        if contexts != self.public_task_contexts:
            raise ValueError("public task contexts must be sorted by logical task ID")
        context_digest = canonical_sha256(
            [item.model_dump(mode="json") for item in self.public_task_contexts]
        )
        if context_digest != self.public_context_digest:
            raise ValueError("public context digest does not match frozen context contents")
        payload: dict[str, object] = {
            "manifest_version": self.manifest_version,
            "files": [item.model_dump(mode="json") for item in self.files],
            "evaluation_config_digest": self.evaluation_config_digest,
            "public_context_digest": self.public_context_digest,
            "public_task_contexts": [
                item.model_dump(mode="json") for item in self.public_task_contexts
            ],
        }
        if self.manifest_version == "evoagent-evaluation-identity-v4":
            payload.update(
                {
                    "source_bundle_digest": self.source_bundle_digest,
                    "source_manifest_digest": self.source_manifest_digest,
                    "source_bundle_ref": self.source_bundle_ref,
                }
            )
        expected = canonical_sha256(payload)
        if self.digest != expected:
            raise ValueError("evaluation identity digest does not match its manifest")
        return self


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
    receipt_version: Literal[1, 2, 3, 4] = 1
    scorer_identity: ScorerIdentity | None = None
    evaluation_identity: EvaluationIdentityManifest | None = None

    @model_validator(mode="after")
    def validate_certified_result(self) -> CertifiedEvaluation:
        if any(result.role is not self.role for result in self.task_results):
            raise ValueError("certified evaluation task results must match its role")
        task_ids = [result.task_id for result in self.task_results]
        if len(task_ids) != len(set(task_ids)):
            raise ValueError("certified evaluation task IDs must be unique")
        if self.receipt_version == 1 and (
            self.scorer_identity is not None or self.evaluation_identity is not None
        ):
            raise ValueError("receipt version 1 cannot contain identity manifests")
        if self.receipt_version == 2 and (
            self.scorer_identity is None or self.evaluation_identity is not None
        ):
            raise ValueError("receipt version 2 requires only a legacy scorer identity")
        if self.receipt_version == 3 and (
            self.evaluation_identity is None
            or self.scorer_identity is not None
            or self.evaluation_identity.manifest_version == "evoagent-evaluation-identity-v4"
        ):
            raise ValueError("receipt version 3 requires a legacy evaluation identity")
        if self.receipt_version == 4 and (
            self.evaluation_identity is None
            or self.evaluation_identity.manifest_version != "evoagent-evaluation-identity-v4"
            or self.scorer_identity is not None
        ):
            raise ValueError("receipt version 4 requires a source-bundle evaluation identity")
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

