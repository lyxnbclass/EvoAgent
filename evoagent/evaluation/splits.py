"""Frozen identities and explicitly separated access to evaluation data splits."""

from __future__ import annotations

from evoagent.core.contracts import (
    DatasetFixture,
    DatasetSplitIdentity,
    EvaluationRole,
    TaskFixture,
)
from evoagent.core.hashing import canonical_sha256


class SplitAccessError(PermissionError):
    """A split was requested outside its permitted evaluation phase."""


class FrozenDatasetSplits:
    """Role-separated immutable task views with non-revealing split digests."""

    def __init__(self, dataset: DatasetFixture) -> None:
        self.dataset_id = dataset.dataset_id
        self.dataset_revision = dataset.revision
        self._tasks = {
            role: tuple(task for task in dataset.tasks if task.role is role)
            for role in EvaluationRole
        }
        self.identities = tuple(self._identity(role) for role in EvaluationRole)

    def train_feedback_tasks(self) -> tuple[TaskFixture, ...]:
        """Return train tasks for feedback paths only."""
        return self._tasks[EvaluationRole.TRAIN]

    def gate_admission_tasks(self) -> tuple[TaskFixture, ...]:
        """Return gate tasks to the trusted evaluator for admission scoring."""
        return self._tasks[EvaluationRole.GATE]

    def _sealed_tasks_after_trusted_authorization(self) -> tuple[TaskFixture, ...]:
        """Internal data access for the SQLite- and Git-checking assessment service."""
        return self._tasks[EvaluationRole.SEALED]

    def _identity(self, role: EvaluationRole) -> DatasetSplitIdentity:
        tasks = self._tasks[role]
        return DatasetSplitIdentity(
            dataset_id=self.dataset_id,
            dataset_revision=self.dataset_revision,
            role=role,
            task_count=len(tasks),
            content_digest=canonical_sha256(
                {
                    "split_manifest_version": 1,
                    "dataset_id": self.dataset_id,
                    "dataset_revision": self.dataset_revision,
                    "role": role,
                    "tasks": [
                        {"task_id": task.task_id, "content_digest": task.content_digest}
                        for task in tasks
                    ],
                }
            ),
        )
