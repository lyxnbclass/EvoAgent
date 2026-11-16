"""Deterministic, evidence-grounded analysis for optimization strategies."""

from __future__ import annotations

from evoagent.core.contracts import (
    CertifiedEvaluation,
    EvaluationRole,
    FailureCategory,
    TaskFixture,
    TaskOutcome,
    TaskResult,
)
from evoagent.core.engine_contracts import (
    FailureClassification,
    PublicTrainTask,
    TrainingFeedback,
)


def analyze_training_feedback(
    tasks: tuple[TaskFixture, ...],
    evaluation: CertifiedEvaluation,
) -> TrainingFeedback:
    """Build optimizer feedback from train data only, dropping expected labels."""
    train_tasks = tuple(task for task in tasks if task.role is EvaluationRole.TRAIN)
    if not train_tasks or evaluation.role is not EvaluationRole.TRAIN:
        raise ValueError("training analysis requires a certified train evaluation")
    return TrainingFeedback(
        tasks=tuple(
            PublicTrainTask(task_id=task.task_id, input_digest=task.input_digest)
            for task in train_tasks
        ),
        results=evaluation.task_results,
    )


def classify_task_failure(result: TaskResult) -> FailureClassification:
    """Map a recorded outcome to a deterministic fact, without adding a hypothesis."""
    categories = {
        TaskOutcome.PASS: FailureCategory.NONE,
        TaskOutcome.FAIL: FailureCategory.BEHAVIORAL_FAILURE,
        TaskOutcome.TIMEOUT: FailureCategory.TIMEOUT,
        TaskOutcome.INFRA_ERROR: FailureCategory.INFRASTRUCTURE_ERROR,
    }
    category = categories[result.outcome]
    return FailureClassification(
        task_id=result.task_id,
        role=result.role,
        outcome=result.outcome,
        category=category,
        observed_fact=(
            f"Recorded {result.role.value} outcome={result.outcome.value}; "
            f"failure_category={category.value}."
        ),
    )
