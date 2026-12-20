"""Resource accounting for search attempts and final Gate evaluation attempts."""

from __future__ import annotations

from dataclasses import dataclass

from evoagent.core.contracts import (
    AttemptStatus,
    BudgetLimits,
    EvaluationAttempt,
    EvaluationRole,
    ExperimentDefinition,
    ProviderRequestRecord,
    ProviderRequestStatus,
    UnknownTokenPolicy,
)


@dataclass(frozen=True, slots=True)
class UsageBucket:
    """Persisted measurements grouped by their role in an experiment."""

    attempts: int
    provider_requests: int
    wall_seconds: float | None
    input_tokens: int | None
    output_tokens: int | None
    cost_usd: float | None
    reserved_tokens: int
    unknown_token_fields: int
    known_tokens_for_budget: int


@dataclass(frozen=True, slots=True)
class RunUsage:
    """Normalized search/final-evaluation usage and token-budget consumption."""

    search: UsageBucket
    final_evaluation: UsageBucket
    attempts: int
    provider_requests: int
    wall_seconds: float | None
    tokens_used_for_budget: int
    unknown_token_fields: int


def summarize_usage(
    attempts: tuple[EvaluationAttempt, ...],
    config: ExperimentDefinition,
    provider_requests: tuple[ProviderRequestRecord, ...] | None = None,
) -> RunUsage:
    """Aggregate stored Train work as search and Gate work as final evaluation."""
    search = _summarize_bucket(
        tuple(attempt for attempt in attempts if attempt.role is EvaluationRole.TRAIN),
        config,
        _role_requests(attempts, provider_requests, EvaluationRole.TRAIN),
    )
    final = _summarize_bucket(
        tuple(attempt for attempt in attempts if attempt.role is EvaluationRole.GATE),
        config,
        _role_requests(attempts, provider_requests, EvaluationRole.GATE),
    )
    all_wall = tuple(attempt.wall_seconds for attempt in attempts)
    wall_seconds = _sum_float_known(all_wall)
    return RunUsage(
        search=search,
        final_evaluation=final,
        attempts=len(attempts),
        provider_requests=search.provider_requests + final.provider_requests,
        wall_seconds=wall_seconds,
        tokens_used_for_budget=(
            search.known_tokens_for_budget
            + search.reserved_tokens
            + final.known_tokens_for_budget
            + final.reserved_tokens
        ),
        unknown_token_fields=search.unknown_token_fields + final.unknown_token_fields,
    )


def budget_stop_reason(
    usage: RunUsage,
    limits: BudgetLimits,
    *,
    before_attempt: bool,
    planned_provider_requests: int = 0,
) -> str | None:
    """Return a concrete stop reason for the next or just-completed attempt."""
    if usage.unknown_token_fields and limits.unknown_token_policy is UnknownTokenPolicy.STOP:
        return "token usage is unknown; stopped by unknown_token_policy=stop"
    if usage.tokens_used_for_budget > limits.max_tokens or (
        before_attempt and usage.tokens_used_for_budget >= limits.max_tokens
    ):
        return "max_tokens exhausted; known usage and configured unknown-token reserves count"
    if usage.wall_seconds is None and usage.attempts:
        return "wall_seconds usage is unavailable; stopped instead of treating it as zero"
    if usage.wall_seconds is not None and (
        usage.wall_seconds > limits.max_wall_seconds
        or (before_attempt and usage.wall_seconds >= limits.max_wall_seconds)
    ):
        return "max_wall_seconds exhausted across persisted evaluation attempts"
    if before_attempt and usage.attempts >= limits.max_attempts:
        return "max_attempts exhausted; every failed attempt and retry consumes one slot"
    if planned_provider_requests < 0:
        raise ValueError("planned provider request count cannot be negative")
    if before_attempt and (
        usage.provider_requests + planned_provider_requests > limits.max_provider_requests
    ):
        return "max_provider_requests exhausted; request reservations count before HTTP"
    return None


def remaining_wall_seconds(usage: RunUsage, limits: BudgetLimits) -> float:
    """Return the wall-time allowance for the next attempt after persisted work."""
    if usage.wall_seconds is None:
        raise ValueError("wall_seconds usage is unavailable")
    return max(0.0, limits.max_wall_seconds - usage.wall_seconds)


def _summarize_bucket(
    attempts: tuple[EvaluationAttempt, ...],
    config: ExperimentDefinition,
    provider_requests: tuple[ProviderRequestRecord, ...],
) -> UsageBucket:
    expected_tasks = (
        sum(task.role is attempts[0].role for task in config.dataset.tasks) if attempts else 0
    )
    input_values: list[int | None] = []
    output_values: list[int | None] = []
    cost_values: list[float | None] = []
    wall_values = tuple(attempt.wall_seconds for attempt in attempts)
    unknown_fields = 0

    if config.evaluation.mode.value == "REAL":
        if not provider_requests and any(
            result.tool_call_count
            for attempt in attempts
            for result in attempt.task_results
        ):
            # Pre-v13 REAL records did not have a request ledger; successful TaskResults
            # remain a safe lower bound for their completed provider calls.
            input_values.extend(
                result.input_tokens
                for attempt in attempts
                for result in attempt.task_results
                for _ in range(result.tool_call_count)
            )
            output_values.extend(
                result.output_tokens
                for attempt in attempts
                for result in attempt.task_results
                for _ in range(result.tool_call_count)
            )
            unknown_fields = sum(value is None for value in input_values) + sum(
                value is None for value in output_values
            )
            request_count = sum(
                result.tool_call_count
                for attempt in attempts
                for result in attempt.task_results
            )
        else:
            request_count = 0
            reserved_tokens = 0
            for request in provider_requests:
                if (
                    request.status is ProviderRequestStatus.FAILED
                    and request.dispatched_at is None
                    and not request.outcome_unknown
                ):
                    continue
                input_values.append(request.input_tokens)
                output_values.append(request.output_tokens)
                unknown_fields += int(request.input_tokens is None) + int(
                    request.output_tokens is None
                )
                if request.dispatched_at is not None:
                    request_count += 1
                if request.input_tokens is None:
                    reserved_tokens += (
                        request.input_token_reserve
                        if request.input_token_reserve is not None
                        else config.budgets.unknown_token_reserve
                    )
                if request.output_tokens is None:
                    reserved_tokens += (
                        request.output_token_limit
                        if request.output_token_limit is not None
                        else config.budgets.unknown_token_reserve
                    )
        if not provider_requests:
            reserved_tokens = (
                unknown_fields * config.budgets.unknown_token_reserve
                if config.budgets.unknown_token_policy is UnknownTokenPolicy.RESERVE
                else 0
            )
        elif config.budgets.unknown_token_policy is UnknownTokenPolicy.STOP:
            reserved_tokens = 0
        known_tokens_for_budget = sum(
            value for value in (*input_values, *output_values) if value is not None
        )
        return UsageBucket(
            attempts=len(attempts),
            provider_requests=request_count,
            wall_seconds=_sum_float_known(wall_values),
            input_tokens=_sum_int_known(tuple(input_values)),
            output_tokens=_sum_int_known(tuple(output_values)),
            cost_usd=None,
            reserved_tokens=reserved_tokens,
            unknown_token_fields=unknown_fields,
            known_tokens_for_budget=known_tokens_for_budget,
        )

    for attempt in attempts:
        if attempt.status is not AttemptStatus.COMPLETED or not attempt.task_results:
            unknown_fields += expected_tasks * 2
            input_values.extend([None] * expected_tasks)
            output_values.extend([None] * expected_tasks)
            cost_values.extend([None] * expected_tasks)
            continue
        for result in attempt.task_results:
            input_values.append(result.input_tokens)
            output_values.append(result.output_tokens)
            cost_values.append(result.cost_usd)
            unknown_fields += int(result.input_tokens is None) + int(result.output_tokens is None)

    reserved_tokens = (
        unknown_fields * config.budgets.unknown_token_reserve
        if config.budgets.unknown_token_policy is UnknownTokenPolicy.RESERVE
        else 0
    )
    known_tokens_for_budget = sum(
        value for value in (*input_values, *output_values) if value is not None
    )
    return UsageBucket(
        attempts=len(attempts),
        provider_requests=0,
        wall_seconds=_sum_float_known(wall_values),
        input_tokens=_sum_int_known(tuple(input_values)),
        output_tokens=_sum_int_known(tuple(output_values)),
        cost_usd=_sum_float_known(tuple(cost_values)),
        reserved_tokens=reserved_tokens,
        unknown_token_fields=unknown_fields,
        known_tokens_for_budget=known_tokens_for_budget,
    )


def _role_requests(
    attempts: tuple[EvaluationAttempt, ...],
    records: tuple[ProviderRequestRecord, ...] | None,
    role: EvaluationRole,
) -> tuple[ProviderRequestRecord, ...]:
    attempt_ids = {attempt.attempt_id for attempt in attempts if attempt.role is role}
    if records is None:
        return ()
    return tuple(
        record
        for record in records
        if record.role is role and record.attempt_id in attempt_ids
    )


def _sum_int_known(values: tuple[int | None, ...]) -> int | None:
    if not values:
        return 0
    if any(value is None for value in values):
        return None
    return sum(value for value in values if value is not None)


def _sum_float_known(values: tuple[float | None, ...]) -> float | None:
    if not values:
        return 0.0
    if any(value is None for value in values):
        return None
    return sum(value for value in values if value is not None)
