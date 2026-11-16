"""Trusted final-assessment workflow for sealed evaluation tasks."""

from __future__ import annotations

from evoagent.core.contracts import CandidateStatus, EvaluationRole, TaskFixture
from evoagent.core.engine_contracts import (
    CandidateGitSnapshotRecord,
    CandidateVersion,
    EvolutionState,
    FinalCandidateFreezeRecord,
    SealedEvaluationAuthorizationRecord,
)
from evoagent.evaluation.splits import FrozenDatasetSplits, SplitAccessError
from evoagent.storage.candidate_git import CandidateGitStore, CandidateSnapshotError
from evoagent.storage.sqlite_store import ExperimentCheckpoint, SQLiteStore


class SealedAssessmentAccess:
    """Open sealed tasks only after persisted admission, freeze, and explicit approval."""

    def __init__(self, store: SQLiteStore, candidate_git: CandidateGitStore) -> None:
        self.store = store
        self.candidate_git = candidate_git

    def freeze_accepted_candidate(
        self,
        experiment_id: str,
        candidate_id: str,
    ) -> FinalCandidateFreezeRecord:
        """Verify the completed accepted frontier and persist its final freeze."""
        self._verified_final_candidate(experiment_id, candidate_id)
        return self.store.save_final_candidate_freeze(experiment_id, candidate_id)

    def authorize_sealed_assessment(
        self,
        experiment_id: str,
        candidate_id: str,
        authorization_id: str,
    ) -> SealedEvaluationAuthorizationRecord:
        """Persist an explicit approval after rechecking the final candidate snapshot."""
        self._verified_final_candidate(experiment_id, candidate_id)
        if self.store.get_final_candidate_freeze(experiment_id, candidate_id) is None:
            raise SplitAccessError("sealed assessment requires a persisted final freeze")
        try:
            return self.store.create_sealed_assessment_authorization(
                experiment_id,
                candidate_id,
                authorization_id,
            )
        except ValueError as exc:
            raise SplitAccessError(
                "sealed authorization is invalid or not bound to the freeze"
            ) from exc

    def sealed_tasks_for_final(
        self,
        experiment_id: str,
        candidate_id: str,
        authorization_id: str,
    ) -> tuple[TaskFixture, ...]:
        """Return sealed tasks only for a persisted, matching authorization ID."""
        if not isinstance(authorization_id, str):
            raise SplitAccessError("sealed access requires a persisted authorization ID")
        checkpoint, candidate, snapshot = self._verified_final_candidate(
            experiment_id,
            candidate_id,
        )
        frozen = self.store.get_final_candidate_freeze(experiment_id, candidate_id)
        authorization = self.store.get_sealed_assessment_authorization(
            experiment_id,
            candidate_id,
            authorization_id,
        )
        if frozen is None or authorization is None:
            raise SplitAccessError(
                "sealed data requires a persisted final freeze and authorization"
            )
        if not self._freeze_matches(frozen, candidate, snapshot):
            raise SplitAccessError(
                "persisted final freeze does not match the verified Git snapshot"
            )
        if (
            authorization.candidate_tree_digest != frozen.candidate_tree_digest
            or authorization.git_commit != frozen.git_commit
        ):
            raise SplitAccessError("sealed authorization does not match the persisted final freeze")
        splits = FrozenDatasetSplits(checkpoint.config.dataset)
        return splits._sealed_tasks_after_trusted_authorization()

    def _verified_final_candidate(
        self,
        experiment_id: str,
        candidate_id: str,
    ) -> tuple[ExperimentCheckpoint, CandidateVersion, CandidateGitSnapshotRecord]:
        try:
            checkpoint = self.store.get_experiment(experiment_id)
        except KeyError as exc:
            raise SplitAccessError("unknown experiment for sealed assessment") from exc
        if (
            checkpoint.state is not EvolutionState.COMPLETED
            or checkpoint.frontier_candidate_id != candidate_id
        ):
            raise SplitAccessError("sealed assessment requires the completed final frontier")
        candidate_record = next(
            (
                record
                for record in self.store.list_candidates(experiment_id)
                if record.version.candidate_id == candidate_id
            ),
            None,
        )
        if (
            candidate_record is None
            or candidate_record.version.status is not CandidateStatus.ACCEPTED
        ):
            raise SplitAccessError("sealed assessment requires an accepted persisted candidate")
        if (
            self.store.certification_for_candidate(
                experiment_id,
                candidate_id,
                EvaluationRole.GATE,
            )
            is None
        ):
            raise SplitAccessError("sealed assessment requires a persisted Gate certification")
        snapshot = self.store.get_candidate_git_snapshot(candidate_id)
        if snapshot is None or snapshot.candidate_id != candidate_id:
            raise SplitAccessError("candidate has no matching persisted Git snapshot")
        candidate = candidate_record.version
        if snapshot.parent_candidate_id != candidate.parent_candidate_id:
            raise SplitAccessError("candidate Git snapshot has a mismatched parent identity")
        try:
            self.candidate_git.verify_candidate(
                experiment_id,
                candidate_id,
                candidate.parent_candidate_id,
                snapshot.commit_id,
                snapshot.parent_commit_id,
                snapshot.tree_id,
                snapshot.diff_digest,
                {file.path: file.contents for file in candidate.files},
                checkpoint.config.mutable_paths,
            )
        except CandidateSnapshotError as exc:
            raise SplitAccessError("candidate Git snapshot failed verification") from exc
        frozen = self.store.get_final_candidate_freeze(experiment_id, candidate_id)
        if frozen is not None and not self._freeze_matches(frozen, candidate, snapshot):
            raise SplitAccessError(
                "persisted final freeze does not match the verified Git snapshot"
            )
        return checkpoint, candidate, snapshot

    @staticmethod
    def _freeze_matches(
        frozen: FinalCandidateFreezeRecord,
        candidate: CandidateVersion,
        snapshot: CandidateGitSnapshotRecord,
    ) -> bool:
        return (
            frozen.candidate_id == candidate.candidate_id
            and frozen.candidate_tree_digest == candidate.tree_digest
            and frozen.git_commit == snapshot.commit_id
            and frozen.git_tree_id == snapshot.tree_id
            and frozen.diff_digest == snapshot.diff_digest
        )
