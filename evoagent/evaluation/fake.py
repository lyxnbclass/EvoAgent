"""Non-executable deterministic fixture evaluator for M1 DEMO runs."""

from __future__ import annotations

from evoagent.core.contracts import (
    EvaluationRole,
    FixtureOutcome,
    TaskFixture,
    TaskOutcome,
    TaskResult,
)
from evoagent.core.engine_contracts import CandidateVersion, FixtureBehavior


class EvaluationExecutionError(RuntimeError):
    """An evaluator failure with explicit retryability and optional safe diagnostics."""

    def __init__(
        self,
        message: str,
        *,
        retryable: bool = True,
        diagnostic_record: str | None = None,
    ) -> None:
        super().__init__(message)
        self.retryable = retryable
        self.diagnostic_record = diagnostic_record


class DeterministicFixtureEvaluator:
    """Evaluate fixture outcomes without executing candidate or task code."""

    def __init__(self, *, fail_first_attempts: int = 0) -> None:
        if fail_first_attempts < 0:
            raise ValueError("fail_first_attempts must be non-negative")
        self._failures_remaining = fail_first_attempts

    def token_usage_upper_bound(
        self,
        tasks: tuple[TaskFixture, ...],
        role: EvaluationRole,
    ) -> int | None:
        """Return a bound for budget-accounted tokens, or None when usage is unknown."""
        del tasks, role
        return None

    def evaluate(
        self,
        candidate: CandidateVersion,
        tasks: tuple[TaskFixture, ...],
        role: EvaluationRole,
    ) -> tuple[TaskResult, ...]:
        if role is EvaluationRole.SEALED:
            raise ValueError("M1 does not evaluate sealed tasks")
        if not tasks or any(task.role is not role for task in tasks):
            raise ValueError("fixture tasks must match the requested evaluation role")
        if self._failures_remaining:
            self._failures_remaining -= 1
            raise EvaluationExecutionError("injected deterministic fixture retry")

        results = []
        for task in tasks:
            outcome = self._outcome(candidate.fixture_behavior, task.expected_fixture_outcome)
            results.append(TaskResult(task_id=task.task_id, role=role, outcome=outcome))
        return tuple(results)

    @staticmethod
    def _outcome(behavior: FixtureBehavior, baseline: FixtureOutcome) -> TaskOutcome:
        if behavior is FixtureBehavior.IMPROVE:
            return TaskOutcome.PASS
        if behavior is FixtureBehavior.REGRESS:
            return TaskOutcome.FAIL
        return TaskOutcome(baseline.value)


def score_task_results(results: tuple[TaskResult, ...]) -> float:
    """Return the transparent pass fraction; non-pass results remain in the denominator."""
    if not results:
        raise ValueError("cannot score an empty task result set")
    return sum(result.outcome is TaskOutcome.PASS for result in results) / len(results)
