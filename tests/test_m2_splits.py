from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from evoagent.core.config import hash_inputs
from evoagent.core.contracts import (
    DatasetFixture,
    EvaluationRole,
    ExperimentDefinition,
    FixtureOutcome,
    TaskFixture,
)
from evoagent.core.engine import EvolutionEngine, EvolutionEngineError
from evoagent.core.engine_contracts import SealedEvaluationAuthorizationRecord
from evoagent.core.hashing import canonical_sha256
from evoagent.evaluation.sealed_access import SealedAssessmentAccess
from evoagent.evaluation.splits import FrozenDatasetSplits, SplitAccessError
from evoagent.fixtures import demo_config_data, demo_dataset
from evoagent.storage.sqlite_store import SQLiteStore


class DatasetSplitTests(unittest.TestCase):
    def setUp(self) -> None:
        demo = demo_dataset()
        sealed = TaskFixture(
            task_id="sealed-001",
            role=EvaluationRole.SEALED,
            input_digest=canonical_sha256("synthetic sealed fixture"),
            expected_fixture_outcome=FixtureOutcome.PASS,
        )
        self.dataset = DatasetFixture(
            dataset_id=demo.dataset_id,
            revision=demo.revision,
            tasks=(*demo.tasks, sealed),
        )

    def test_split_identities_cover_all_roles_without_exposing_task_ids(self) -> None:
        splits = FrozenDatasetSplits(self.dataset)
        self.assertEqual(tuple(item.role for item in splits.identities), tuple(EvaluationRole))
        self.assertEqual([item.task_count for item in splits.identities], [1, 2, 1])
        manifest_payload = [item.model_dump(mode="json") for item in splits.identities]
        self.assertNotIn("sealed-001", str(manifest_payload))
        self.assertEqual(len(splits.train_feedback_tasks()), 1)
        self.assertEqual(len(splits.gate_admission_tasks()), 2)

    def test_split_changes_are_audited_without_contaminating_gate_comparability(self) -> None:
        first_payload = demo_config_data()
        first_payload["dataset"]["tasks"].append(
            TaskFixture(
                task_id="sealed-001",
                role=EvaluationRole.SEALED,
                input_digest=canonical_sha256("sealed content"),
                expected_fixture_outcome=FixtureOutcome.PASS,
            ).model_dump(mode="json")
        )
        second_payload = demo_config_data()
        changed_sealed = TaskFixture(
            task_id="sealed-001",
            role=EvaluationRole.SEALED,
            input_digest=canonical_sha256("changed sealed content"),
            expected_fixture_outcome=FixtureOutcome.FAIL,
        )
        second_payload["dataset"]["tasks"].append(changed_sealed.model_dump(mode="json"))
        first = hash_inputs(ExperimentDefinition.model_validate(first_payload))
        second = hash_inputs(ExperimentDefinition.model_validate(second_payload))

        self.assertNotEqual(first[0], second[0])
        self.assertEqual(first[1], second[1])

class SealedAssessmentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temporary = tempfile.TemporaryDirectory(prefix="evoagent-sealed-")
        database = Path(cls.temporary.name) / "experiment.sqlite3"
        cls.store = SQLiteStore(database)
        payload = demo_config_data()
        payload["dataset"]["tasks"].append(
            TaskFixture(
                task_id="sealed-001",
                role=EvaluationRole.SEALED,
                input_digest=canonical_sha256("synthetic sealed fixture"),
                expected_fixture_outcome=FixtureOutcome.PASS,
            ).model_dump(mode="json")
        )
        cls.config = ExperimentDefinition.model_validate(payload)
        cls.engine = EvolutionEngine(cls.store)
        cls.experiment_id = cls.engine.create_experiment(cls.config)
        cls.checkpoint = cls.engine.run(cls.experiment_id)
        cls.candidate_id = cls.checkpoint.frontier_candidate_id
        if cls.candidate_id is None:
            raise AssertionError("completed DEMO has no final frontier")
        cls.access = SealedAssessmentAccess(cls.store, cls.engine.candidate_git)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.store.close()
        cls.temporary.cleanup()

    def test_self_created_authorization_does_not_open_sealed_tasks(self) -> None:
        snapshot = self.store.get_candidate_git_snapshot(self.candidate_id)
        self.assertIsNotNone(snapshot)
        assert snapshot is not None
        fabricated = SealedEvaluationAuthorizationRecord(
            authorization_id="self-approved",
            experiment_id=self.experiment_id,
            candidate_id=self.candidate_id,
            candidate_tree_digest=self.store.get_candidate(self.candidate_id).version.tree_digest,
            git_commit=snapshot.commit_id,
            authorized_at="caller-supplied",
        )
        with self.assertRaises(SplitAccessError):
            self.access.sealed_tasks_for_final(
                self.experiment_id,
                self.candidate_id,
                fabricated,  # type: ignore[arg-type]
            )
        with self.assertRaises(SplitAccessError):
            self.access.sealed_tasks_for_final(
                self.experiment_id,
                self.candidate_id,
                "not-persisted",
            )

    def test_forged_and_mismatched_git_receipts_are_rejected(self) -> None:
        snapshot = self.store.get_candidate_git_snapshot(self.candidate_id)
        self.assertIsNotNone(snapshot)
        assert snapshot is not None
        forged = snapshot.model_copy(update={"commit_id": "a" * 40})
        with patch.object(self.store, "get_candidate_git_snapshot", return_value=forged):
            with self.assertRaises(SplitAccessError):
                self.access.freeze_accepted_candidate(self.experiment_id, self.candidate_id)

        mismatched = snapshot.model_copy(update={"candidate_id": "candidate-other"})
        with patch.object(self.store, "get_candidate_git_snapshot", return_value=mismatched):
            with self.assertRaises(SplitAccessError):
                self.access.freeze_accepted_candidate(self.experiment_id, self.candidate_id)
        self.assertIsNone(
            self.store.get_final_candidate_freeze(self.experiment_id, self.candidate_id)
        )

    def test_persisted_freeze_and_explicit_authorization_open_sealed_tasks(self) -> None:
        frozen = self.access.freeze_accepted_candidate(self.experiment_id, self.candidate_id)
        self.assertEqual(
            self.store.get_final_candidate_freeze(self.experiment_id, self.candidate_id),
            frozen,
        )
        with self.assertRaises(SplitAccessError):
            self.access.sealed_tasks_for_final(
                self.experiment_id,
                self.candidate_id,
                "not-yet-authorized",
            )

        authorization = self.access.authorize_sealed_assessment(
            self.experiment_id,
            self.candidate_id,
            "user-approved-final-assessment",
        )
        self.assertEqual(
            self.store.get_sealed_assessment_authorization(
                self.experiment_id,
                self.candidate_id,
                authorization.authorization_id,
            ),
            authorization,
        )
        tasks = self.access.sealed_tasks_for_final(
            self.experiment_id,
            self.candidate_id,
            authorization.authorization_id,
        )
        self.assertEqual(tuple(task.task_id for task in tasks), ("sealed-001",))

    def test_rejected_candidate_cannot_be_frozen_and_engine_keeps_sealed_closed(self) -> None:
        rejected = next(
            record.version
            for record in self.store.list_candidates(self.experiment_id)
            if record.version.status.value == "rejected"
        )
        with self.assertRaises(SplitAccessError):
            self.access.freeze_accepted_candidate(self.experiment_id, rejected.candidate_id)
        with self.assertRaises(EvolutionEngineError):
            self.engine._tasks_for_role(self.config, EvaluationRole.SEALED)
