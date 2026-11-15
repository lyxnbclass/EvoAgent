"""Train-only analysis used to form the M1 Hill Climb strategy context."""

from __future__ import annotations

from evoagent.core.contracts import CertifiedEvaluation, EvaluationRole, TaskFixture
from evoagent.core.engine_contracts import PublicTrainTask, TrainingFeedback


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
