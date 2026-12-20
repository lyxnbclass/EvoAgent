"""Trusted orchestration for the pinned, sandboxed coding benchmark."""

from __future__ import annotations

import ast
import json
import time
from collections.abc import Callable

from evoagent.core.contracts import (
    BaselineProtocol,
    EvaluationIdentityManifest,
    EvaluationRole,
    ModelProfile,
    ProviderRequestStatus,
    TaskFixture,
    TaskLimits,
    TaskOutcome,
    TaskResult,
)
from evoagent.core.engine_contracts import CandidateVersion
from evoagent.core.hashing import canonical_sha256
from evoagent.evaluation.coding_tasks import (
    CodingTaskSpec,
    coding_public_context,
    coding_task,
    coding_task_digest,
)
from evoagent.evaluation.execution import EvaluationDeadlineExceeded
from evoagent.evaluation.fake import EvaluationExecutionError
from evoagent.evaluation.scoring import CodingSandbox, score_coding_task_source
from evoagent.runtime.provider import (
    CodingModelProvider,
    ModelProviderError,
    ProviderFailureDiagnostic,
    ProviderRequestTracker,
    ProviderToolCall,
    provider_input_token_reserve,
)
from evoagent.runtime.sandbox import (
    DockerSandbox,
    SandboxError,
    SandboxLimits,
)
from evoagent.storage.model_artifacts import (
    ModelOutputArtifactError,
    ModelOutputArtifactRef,
    ModelOutputArtifactStore,
)


class CodingBenchmarkEvaluator:
    """Translate model tool calls into isolated task runs and opaque task scores."""

    def __init__(
        self,
        profile: ModelProfile,
        task_limits: TaskLimits,
        image_digest: str,
        *,
        provider: CodingModelProvider,
        sandbox: CodingSandbox | None = None,
        artifact_store: ModelOutputArtifactStore | None = None,
        progress: Callable[[str], None] | None = None,
        baseline_protocol: BaselineProtocol = BaselineProtocol.MODEL_GENERATED_SHARED_CONTEXT,
        evaluation_identity: EvaluationIdentityManifest | None = None,
    ) -> None:
        if profile.provider_id != "openai-compatible":
            raise ValueError("coding benchmark requires an openai-compatible model profile")
        if not image_digest.startswith("sha256:"):
            raise ValueError("coding benchmark requires a frozen container image digest")
        self.profile = profile
        self.task_limits = task_limits
        self.image_digest = image_digest
        self.provider = provider
        self.artifact_store = artifact_store
        self.baseline_protocol = baseline_protocol
        self.evaluation_identity = evaluation_identity
        self._identity_validator: Callable[[str], None] | None = None
        self._job_scope: tuple[str, str] | None = None
        self._frozen_public_contexts = (
            {
                item.logical_task_id: item
                for item in evaluation_identity.public_task_contexts
            }
            if evaluation_identity is not None
            else None
        )
        self.sandbox = sandbox or DockerSandbox(
            "python:3.12-slim-bookworm",
            limits=SandboxLimits(runtime_seconds=min(5, task_limits.max_wall_seconds)),
            required_image_id=image_digest,
        )
        self.progress = progress

    def bind_job_scope(self, experiment_id: str, job_id: str) -> None:
        """Bind sandbox cleanup labels to the durable job currently being executed."""
        scope = (experiment_id, job_id)
        if self._job_scope not in (None, scope):
            raise ValueError("coding evaluator job scope cannot be rebound")
        binder = getattr(self.sandbox, "bind_execution_scope", None)
        if callable(binder):
            binder(experiment_id, job_id)
        self._job_scope = scope

    def bind_evaluation_identity(
        self,
        identity: EvaluationIdentityManifest,
        *,
        identity_validator: Callable[[str], None] | None = None,
    ) -> None:
        """Bind prompts to the experiment's persisted public context exactly once."""
        if not self.baseline_protocol.uses_shared_public_context:
            raise ValueError("frozen public contexts are only valid for protocol v2")
        if self.evaluation_identity is not None and self.evaluation_identity != identity:
            raise ValueError("coding evaluator identity cannot be rebound")
        self.evaluation_identity = identity
        self._frozen_public_contexts = {
            item.logical_task_id: item for item in identity.public_task_contexts
        }
        if identity_validator is not None:
            self._identity_validator = identity_validator

    def _verify_execution_identity(self, phase: str) -> None:
        if self._identity_validator is not None:
            self._identity_validator(phase)

    def validate_ready(self, task_fixtures: tuple[TaskFixture, ...] = ()) -> None:
        self.validate_task_fixtures(task_fixtures)
        self.provider.validate_ready()
        report = self.sandbox.smoke()
        if report.image_id != self.image_digest:
            raise SandboxError("container image does not match the frozen evaluation runtime")

    @staticmethod
    def validate_task_fixtures(task_fixtures: tuple[TaskFixture, ...]) -> None:
        for fixture in task_fixtures:
            specification = coding_task(fixture.task_id)
            if fixture.input_digest != coding_task_digest(specification):
                raise EvaluationExecutionError(
                    "configured coding task digest does not match the pinned scorer",
                    retryable=False,
                    diagnostic_record="model_output_status=task_digest_mismatch",
                )

    def token_usage_upper_bound(
        self,
        tasks: tuple[TaskFixture, ...],
        role: EvaluationRole,
    ) -> int | None:
        del tasks, role
        # Provider input-token accounting and price data are not guaranteed by the API.
        return None

    def evaluate(
        self,
        candidate: CandidateVersion,
        tasks: tuple[TaskFixture, ...],
        role: EvaluationRole,
    ) -> tuple[TaskResult, ...]:
        return self.evaluate_with_deadline(candidate, tasks, role, float("inf"))

    def evaluate_with_deadline(
        self,
        candidate: CandidateVersion,
        tasks: tuple[TaskFixture, ...],
        role: EvaluationRole,
        deadline: float,
        *,
        experiment_id: str | None = None,
        attempt_id: str | None = None,
        request_tracker: ProviderRequestTracker | None = None,
        baseline_source_results: tuple[TaskResult, ...] = (),
    ) -> tuple[TaskResult, ...]:
        if role is EvaluationRole.SEALED:
            raise ValueError("the coding evaluator does not run sealed assessments")
        if not tasks or any(task.role is not role for task in tasks):
            raise ValueError("coding tasks must match the requested evaluation role")
        self.validate_task_fixtures(tasks)
        will_generate_model_code = candidate.generation > 0 or (
            candidate.generation == 0
            and self.baseline_protocol.is_model_generated
            and role is EvaluationRole.TRAIN
        )
        if self.task_limits.max_tool_calls < 1 and will_generate_model_code:
            raise EvaluationExecutionError("coding task profile permits no model tool call")
        if will_generate_model_code and (experiment_id is None) != (attempt_id is None):
            raise ValueError("provider request context requires both experiment and attempt IDs")
        return tuple(
            self._evaluate_task(
                candidate,
                task,
                coding_task(task.task_id),
                role,
                deadline,
                experiment_id=experiment_id,
                attempt_id=attempt_id,
                request_tracker=request_tracker,
                baseline_source_results=baseline_source_results,
            )
            for task in tasks
        )

    def _evaluate_task(
        self,
        candidate: CandidateVersion,
        task: TaskFixture,
        specification: CodingTaskSpec,
        role: EvaluationRole,
        deadline: float,
        *,
        experiment_id: str | None,
        attempt_id: str | None,
        request_tracker: ProviderRequestTracker | None,
        baseline_source_results: tuple[TaskResult, ...],
    ) -> TaskResult:
        started = time.monotonic()
        task_deadline = min(deadline, started + self.task_limits.max_wall_seconds)
        input_tokens: int | None = None
        output_tokens: int | None = None
        tool_call_count = 0
        response_digest: str | None = None
        artifact_reference = None
        artifact_origin_attempt_id: str | None = None
        artifact_origin_task_id: str | None = None
        source = specification.baseline_source
        use_reference_baseline = (
            candidate.generation == 0
            and self.baseline_protocol is BaselineProtocol.REFERENCE
        )
        reuse_train_baseline = (
            candidate.generation == 0
            and self.baseline_protocol.is_model_generated
            and role is EvaluationRole.GATE
        )
        generate_model_output = not use_reference_baseline and not reuse_train_baseline
        if generate_model_output:
            self._verify_execution_identity("before_provider_request")
            tool_call = self._request_solution(
                candidate,
                specification,
                task_deadline,
                role=role,
                experiment_id=experiment_id,
                attempt_id=attempt_id,
                request_tracker=request_tracker,
            )
            source = _solution_from_tool_call(tool_call, self.task_limits.max_output_bytes)
            _validate_python_source(source)
            if attempt_id is not None:
                artifact_origin_attempt_id = attempt_id
                artifact_origin_task_id = task.task_id
            if self.artifact_store is None:
                raise EvaluationExecutionError(
                    "model-generated code cannot be scored without artifact storage",
                    retryable=False,
                    diagnostic_record="model_output_status=persistence_failed",
                )
            self._verify_execution_identity("before_artifact_persistence")
            try:
                artifact_reference = self.artifact_store.put_source(source)
                stored_bytes = self.artifact_store.read_bytes(artifact_reference)
            except ModelOutputArtifactError:
                raise EvaluationExecutionError(
                    "model-generated code artifact could not be verified",
                    retryable=False,
                    diagnostic_record="model_output_status=persistence_failed",
                ) from None
            source_bytes = source.encode("utf-8", errors="strict")
            if stored_bytes != source_bytes:
                raise EvaluationExecutionError(
                    "stored model output differs from the source selected for execution",
                    retryable=False,
                    diagnostic_record="model_output_status=integrity_failure",
                )
            self._verify_execution_identity("after_artifact_persistence")
            source = stored_bytes.decode("utf-8", errors="strict")
            input_tokens = tool_call.input_tokens
            output_tokens = tool_call.output_tokens
            tool_call_count = 1
            response_digest = canonical_sha256(
                {"tool_name": tool_call.name, "source": source}
            )
        elif reuse_train_baseline:
            self._verify_execution_identity("before_baseline_artifact_read")
            source_result = self._train_baseline_result(specification, baseline_source_results)
            source, artifact_reference = self._load_verified_source(source_result)
            self._verify_execution_identity("after_baseline_artifact_read")
            artifact_origin_attempt_id = source_result.code_artifact_origin_attempt_id
            artifact_origin_task_id = source_result.code_artifact_origin_task_id
            response_digest = source_result.model_response_digest
        self._verify_execution_identity("before_scoring")
        outcome = self._score_cases(source, specification, task_deadline)
        elapsed = max(0.0, time.monotonic() - started)
        if self.progress is not None:
            self.progress(task.task_id)
        return TaskResult(
            task_id=task.task_id,
            role=task.role,
            outcome=outcome,
            wall_seconds=elapsed,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=None,
            tool_call_count=tool_call_count,
            model_response_digest=response_digest,
            code_artifact_id=(
                artifact_reference.artifact_id if artifact_reference is not None else None
            ),
            code_artifact_sha256=(
                artifact_reference.digest if artifact_reference is not None else None
            ),
            code_artifact_size_bytes=(
                artifact_reference.byte_length if artifact_reference is not None else None
            ),
            code_artifact_status=(
                "stored_and_verified" if artifact_reference is not None else None
            ),
            task_content_digest=(
                coding_task_digest(specification) if artifact_reference is not None else None
            ),
            code_artifact_origin_attempt_id=artifact_origin_attempt_id,
            code_artifact_origin_task_id=artifact_origin_task_id,
        )

    @staticmethod
    def _train_baseline_result(
        gate_task: CodingTaskSpec,
        train_results: tuple[TaskResult, ...],
    ) -> TaskResult:
        matches = tuple(
            result
            for result in train_results
            if result.role is EvaluationRole.TRAIN
            and coding_task(result.task_id).logical_task_id == gate_task.logical_task_id
        )
        if len(matches) != 1:
            raise EvaluationExecutionError(
                "model baseline Gate has no unique matching Train output",
                retryable=False,
                diagnostic_record="model_output_status=baseline_train_artifact_missing",
            )
        result = matches[0]
        if (
            result.code_artifact_status != "stored_and_verified"
            or result.code_artifact_id is None
            or result.code_artifact_sha256 is None
            or result.code_artifact_size_bytes is None
            or result.code_artifact_origin_attempt_id is None
            or result.code_artifact_origin_task_id != result.task_id
        ):
            raise EvaluationExecutionError(
                "model baseline Train output has incomplete artifact evidence",
                retryable=False,
                diagnostic_record="model_output_status=baseline_train_artifact_invalid",
            )
        return result

    def _load_verified_source(
        self,
        result: TaskResult,
    ) -> tuple[str, ModelOutputArtifactRef]:
        if self.artifact_store is None or result.code_artifact_sha256 is None:
            raise EvaluationExecutionError(
                "model baseline output cannot be read without persistent artifact storage",
                retryable=False,
                diagnostic_record="model_output_status=persistence_failed",
            )
        reference = ModelOutputArtifactRef(
            artifact_id=result.code_artifact_id or "",
            digest=result.code_artifact_sha256,
            byte_length=result.code_artifact_size_bytes or 0,
            storage_path=ModelOutputArtifactStore.storage_path_for_digest(
                result.code_artifact_sha256
            ),
        )
        try:
            stored_bytes = self.artifact_store.read_bytes(reference)
            source = stored_bytes.decode("utf-8", errors="strict")
            _validate_python_source(source)
        except (ModelOutputArtifactError, UnicodeDecodeError, EvaluationExecutionError):
            raise EvaluationExecutionError(
                "model baseline output failed its artifact integrity check",
                retryable=False,
                diagnostic_record="model_output_status=artifact_integrity_failure",
            ) from None
        return source, reference

    def _request_solution(
        self,
        candidate: CandidateVersion,
        task: CodingTaskSpec,
        deadline: float,
        *,
        role: EvaluationRole,
        experiment_id: str | None,
        attempt_id: str | None,
        request_tracker: ProviderRequestTracker | None,
    ) -> ProviderToolCall:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise EvaluationDeadlineExceeded("coding task attempt deadline expired")
        candidate_prompt = "\n".join(
            item.contents for item in candidate.files if item.path.startswith("target/prompts/")
        )
        system_prompt = (
            f"{candidate_prompt}\n\n"
            "Complete only the requested Python function. Respond with exactly one "
            "submit_code tool call containing a complete Python source module. Do not "
            "request, infer, or reveal private scorer tests. Use no network or third-party "
            "packages."
        )
        if self._frozen_public_contexts is None:
            public_context = coding_public_context(task, self.baseline_protocol)
            statement = public_context.statement
            examples = tuple(
                (value, expected) for value, expected in public_context.public_examples
            )
            function_name = public_context.function_name
        else:
            frozen_context = self._frozen_public_contexts.get(task.logical_task_id)
            if frozen_context is None:
                raise EvaluationExecutionError(
                    "frozen public task context is missing",
                    retryable=False,
                    diagnostic_record="evaluation_identity_status=public_context_missing",
                )
            statement = frozen_context.statement
            examples = tuple((item.input, item.output) for item in frozen_context.examples)
            function_name = frozen_context.function_name
        examples_text = "".join(
            f"\nExample: {function_name}({value!r}) returns {expected!r}."
            for value, expected in examples
        )
        user_prompt = f"{statement}{examples_text}"
        input_token_reserve = provider_input_token_reserve(
            self.profile,
            system_prompt,
            user_prompt,
        )
        request_id: str | None = None
        if request_tracker is not None:
            try:
                self.provider.validate_ready()
                if experiment_id is None or attempt_id is None:
                    raise EvaluationExecutionError(
                        "persisted provider request context is incomplete",
                        retryable=False,
                        diagnostic_record="provider_request_status=context_invalid",
                    )
                request_id = request_tracker.reserve(
                    task.task_id,
                    role,
                    input_token_reserve=input_token_reserve,
                    output_token_limit=self.profile.settings.max_output_tokens,
                )
                request_tracker.mark_dispatched(request_id)
            except ModelProviderError as exc:
                raise EvaluationExecutionError(
                    "coding task model request failed preflight",
                    retryable=False,
                    diagnostic_record=(
                        exc.diagnostic_record or "provider_failure category=unknown"
                    ),
                ) from None
        try:
            call = self.provider.request_tool_call(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                timeout_seconds=min(self.profile.request_timeout_seconds, remaining),
            )
        except ModelProviderError as exc:
            if request_id is not None and request_tracker is not None:
                diagnostic = exc.diagnostic
                request_tracker.settle(
                    request_id,
                    status=ProviderRequestStatus.FAILED,
                    failure_category=diagnostic.category if diagnostic is not None else None,
                    http_status=diagnostic.http_status if diagnostic is not None else None,
                    outcome_unknown=True,
                )
            raise EvaluationExecutionError(
                "coding task model request failed",
                retryable=False,
                diagnostic_record=(
                    f"model_output_status=provider_failed; {exc.diagnostic_record}"
                    if exc.diagnostic_record is not None
                    else "model_output_status=provider_failed"
                ),
            ) from None
        if request_id is not None and request_tracker is not None:
            request_tracker.settle(
                request_id,
                status=ProviderRequestStatus.SUCCEEDED,
                input_tokens=call.input_tokens,
                output_tokens=call.output_tokens,
            )
        self._verify_execution_identity("provider_response_received")
        if call.name != "submit_code":
            raise EvaluationExecutionError(
                "model returned an unsupported coding tool call",
                retryable=False,
                diagnostic_record="model_output_status=invalid_response; "
                + ProviderFailureDiagnostic("invalid_response", "tool_arguments").to_record(),
            )
        return call

    def _score_cases(
        self,
        source: str,
        task: CodingTaskSpec,
        deadline: float,
    ) -> TaskOutcome:
        return score_coding_task_source(
            source,
            task,
            sandbox=self.sandbox,
            image_digest=self.image_digest,
            task_limits=self.task_limits,
            deadline=deadline,
        )


def build_real_evaluator(
    profile: ModelProfile,
    task_limits: TaskLimits,
    image_reference: str,
    image_digest: str,
    artifact_store: ModelOutputArtifactStore,
    baseline_protocol: BaselineProtocol = BaselineProtocol.MODEL_GENERATED_SHARED_CONTEXT,
) -> CodingBenchmarkEvaluator:
    """Build the host-side real evaluator without copying credentials into its config."""
    from evoagent.runtime.provider import OpenAICompatibleProvider

    sandbox = DockerSandbox(
        image_reference,
        limits=SandboxLimits(runtime_seconds=min(5, task_limits.max_wall_seconds)),
        required_image_id=image_digest,
    )
    return CodingBenchmarkEvaluator(
        profile,
        task_limits,
        image_digest,
        provider=OpenAICompatibleProvider(profile),
        sandbox=sandbox,
        artifact_store=artifact_store,
        baseline_protocol=baseline_protocol,
    )


def _solution_from_tool_call(call: ProviderToolCall, max_output_bytes: int) -> str:
    try:
        arguments = json.loads(call.arguments)
        if not isinstance(arguments, dict) or set(arguments) != {"source"}:
            raise ValueError("tool arguments have an unsupported shape")
        source = arguments["source"]
        if not isinstance(source, str) or len(source.encode("utf-8")) > max_output_bytes:
            raise ValueError("tool source exceeds its output limit")
        if not source.strip():
            raise EvaluationExecutionError(
                "model returned an empty code module",
                retryable=False,
                diagnostic_record="model_output_status=empty_response",
            )
        return source
    except EvaluationExecutionError:
        raise
    except (json.JSONDecodeError, UnicodeEncodeError, ValueError):
        raise EvaluationExecutionError(
            "model returned invalid submit_code arguments",
            retryable=False,
            diagnostic_record="model_output_status=invalid_response; "
            + ProviderFailureDiagnostic("invalid_response", "tool_arguments").to_record(),
        ) from None


def _validate_python_source(source: str) -> None:
    try:
        ast.parse(source, mode="exec")
    except (SyntaxError, ValueError, RecursionError):
        raise EvaluationExecutionError(
            "model returned syntactically invalid Python code",
            retryable=False,
            diagnostic_record="model_output_status=invalid_code",
        ) from None


