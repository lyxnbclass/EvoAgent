"""Deterministic, non-executable fixture builders for M0 tests and examples."""

from __future__ import annotations

from typing import Any

from evoagent.core.contracts import (
    DatasetFixture,
    EvaluationMode,
    EvaluationRole,
    ExperimentDefinition,
    FixtureOutcome,
    StrategyId,
    TargetId,
    TaskFixture,
)
from evoagent.core.hashing import canonical_sha256


def demo_dataset() -> DatasetFixture:
    return DatasetFixture(
        dataset_id="local-demo-v1",
        revision="1",
        tasks=(
            TaskFixture(
                task_id="train-001",
                role=EvaluationRole.TRAIN,
                input_digest=canonical_sha256("synthetic demo training fixture 1"),
                expected_fixture_outcome=FixtureOutcome.PASS,
            ),
            TaskFixture(
                task_id="gate-001",
                role=EvaluationRole.GATE,
                input_digest=canonical_sha256("synthetic demo gate fixture 1"),
                expected_fixture_outcome=FixtureOutcome.PASS,
            ),
            TaskFixture(
                task_id="gate-002",
                role=EvaluationRole.GATE,
                input_digest=canonical_sha256("synthetic demo gate fixture 2"),
                expected_fixture_outcome=FixtureOutcome.FAIL,
            ),
        ),
    )


def demo_config_data(
    strategy_id: str = StrategyId.HILL_CLIMB.value,
    *,
    regularization_enabled: bool = False,
) -> dict[str, Any]:
    strategy_options: dict[str, Any]
    if strategy_id == StrategyId.PPC.value:
        strategy_options = {
            "probe_count": 2,
            "regularization": {
                "enabled": regularization_enabled,
                "max_changed_files": 10,
                "max_changed_lines": 500,
            },
        }
    else:
        strategy_options = {"max_candidate_variants": 1}
    return {
        "name": (
            "demo-hill-climb"
            if strategy_id == StrategyId.HILL_CLIMB.value
            else "demo-ppc-regularization"
            if regularization_enabled
            else "demo-ppc"
        ),
        "strategy_id": strategy_id,
        "strategy_options": strategy_options,
        "target_id": TargetId.APPROVED_CODING_AGENT.value,
        "mutable_paths": ["target/prompts/agent.md"],
        "dataset": demo_dataset().model_dump(mode="json"),
        "evaluation": {
            "mode": EvaluationMode.DEMO.value,
            "role": EvaluationRole.GATE.value,
            "model": {
                "profile_id": "deterministic-evaluator-v1",
                "model_id": "fake-deterministic-v1",
                "settings": {
                    "temperature": 0.0,
                    "top_p": 1.0,
                    "max_output_tokens": 1024,
                },
            },
            "runtime": {
                "runtime_id": "fixture-runtime-v1",
                "runtime_version": "1",
            },
            "evaluator": {
                "evaluator_id": "fixture-evaluator-v1",
                "evaluator_version": "1",
                "metric_id": "task-pass-rate",
                "metric_version": "1",
            },
            "task_limits": {
                "max_wall_seconds": 60,
                "max_tool_calls": 20,
                "max_output_bytes": 100_000,
            },
            "evaluation_seed": 101,
        },
        "budgets": {
            "max_generations": 2,
            "max_attempts": 10,
            "max_wall_seconds": 300,
            "max_tokens": 50_000,
            "unknown_token_policy": "reserve",
            "unknown_token_reserve": 1_024,
        },
        "run_seed": 42,
        "proposer_profile_id": "deterministic-proposer-v1",
    }


def demo_experiment(
    strategy_id: StrategyId = StrategyId.HILL_CLIMB,
    *,
    regularization_enabled: bool = False,
) -> ExperimentDefinition:
    return ExperimentDefinition.model_validate(
        demo_config_data(strategy_id.value, regularization_enabled=regularization_enabled)
    )

