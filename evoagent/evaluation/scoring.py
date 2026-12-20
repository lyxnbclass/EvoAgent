"""Shared deterministic scoring path for live and offline coding evaluations."""

from __future__ import annotations

import time
from typing import Protocol

from evoagent.core.contracts import TaskLimits, TaskOutcome
from evoagent.evaluation.coding_tasks import CodingCase, CodingTaskSpec
from evoagent.evaluation.execution import EvaluationDeadlineExceeded
from evoagent.evaluation.fake import EvaluationExecutionError
from evoagent.runtime.sandbox import (
    SandboxCallResult,
    SandboxError,
    SandboxSmokeReport,
)


class CodingSandbox(Protocol):
    def smoke(self) -> SandboxSmokeReport: ...

    def run_callable(
        self,
        *,
        source: str,
        function_name: str,
        argument: object,
        image_digest: str,
        timeout_seconds: float,
        max_payload_bytes: int = 100_000,
    ) -> SandboxCallResult: ...


def score_coding_task_source(
    source: str,
    task: CodingTaskSpec,
    *,
    sandbox: CodingSandbox,
    image_digest: str,
    task_limits: TaskLimits,
    deadline: float,
) -> TaskOutcome:
    """Score exact source bytes through the pinned isolated callable runner."""
    for case in task.cases:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return TaskOutcome.TIMEOUT
        try:
            result = sandbox.run_callable(
                source=source,
                function_name=task.function_name,
                argument=case.value,
                image_digest=image_digest,
                timeout_seconds=min(task_limits.max_wall_seconds, remaining),
                max_payload_bytes=task_limits.max_output_bytes,
            )
        except EvaluationDeadlineExceeded:
            return TaskOutcome.TIMEOUT
        except SandboxError as exc:
            raise EvaluationExecutionError("restricted coding task execution failed") from exc
        if result.status == "timeout":
            return TaskOutcome.TIMEOUT
        if not _case_passed(result, case):
            return TaskOutcome.FAIL
    return TaskOutcome.PASS


def _case_passed(result: SandboxCallResult, case: CodingCase) -> bool:
    if case.expected_exception is not None:
        return result.status == "raised" and result.exception_type == case.expected_exception
    return result.status == "returned" and result.value == case.expected
