from __future__ import annotations

import os
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from evoagent.core.contracts import CandidateStatus
from evoagent.core.engine import EvolutionEngine
from evoagent.core.engine_contracts import CandidateFile, CandidateProposal, FixtureBehavior
from evoagent.fixtures import demo_experiment
from evoagent.storage.sqlite_store import SQLiteStore


class TraversalProposalStrategy:
    def propose(self, context):
        del context
        return (
            CandidateProposal(
                files=(
                    CandidateFile(
                        path="target/prompts/../evaluator.py",
                        contents="protected edit",
                    ),
                ),
                fixture_behavior=FixtureBehavior.IMPROVE,
            ),
        )


class M2EngineBoundaryTests(unittest.TestCase):
    def test_m1_demo_completes_under_a_long_database_parent_path(self) -> None:
        with tempfile.TemporaryDirectory(prefix="evoagent-long-db-") as temporary:
            temp_root = Path(temporary)
            database_parent_length = 275
            component_prefix = f"evoagent-review-shelltemp-{uuid.uuid4().hex}-"
            component_length = database_parent_length - len(str(temp_root)) - 1
            component = component_prefix + "x" * (component_length - len(component_prefix))
            self.assertLess(len(component), 255)
            database_parent = temp_root / component
            database_parent.mkdir()
            database = database_parent / "m1-demo.sqlite3"
            self.assertGreater(len(str(database)), 260)
            cache_directory = Path.cwd() / ".pytest_cache"
            with tempfile.TemporaryDirectory(
                prefix="m2-longpath-localdata-",
                dir=cache_directory,
            ) as local_data:
                with patch.dict(os.environ, {"LOCALAPPDATA": local_data}):
                    with SQLiteStore(database) as store:
                        engine = EvolutionEngine(store)
                        self.assertNotEqual(engine.candidate_git.root, database_parent / ".cand")
                        self.assertLessEqual(
                            len(
                                str(
                                    engine.candidate_git.root
                                    / f"experiment-{'0' * 32}"
                                    / ".git"
                                    / "objects"
                                    / "ff"
                                    / ("f" * 38)
                                ).encode("utf-16-le")
                            )
                            // 2,
                            255,
                        )
                        experiment_id = engine.create_experiment(demo_experiment())
                        checkpoint = engine.run(experiment_id)

                        attempts = store.list_attempts(experiment_id)
                        certifications = store.list_certifications(experiment_id)
                        self.assertEqual(checkpoint.state.value, "completed")
                        self.assertEqual(len(attempts), 5)
                        self.assertTrue(
                            all(attempt.status.value == "completed" for attempt in attempts)
                        )
                        self.assertEqual(len(certifications), 5)
                        self.assertEqual(
                            len({item.evaluation.evaluation_key for item in certifications}),
                            5,
                        )

    def test_invalid_actual_diff_is_rejected_before_any_candidate_evaluation(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            database = Path(temporary) / "experiment.sqlite3"
            with SQLiteStore(database) as store:
                engine = EvolutionEngine(store, strategy=TraversalProposalStrategy())
                experiment_id = engine.create_experiment(demo_experiment())
                checkpoint = engine.run(experiment_id)

                invalid = [
                    record.version
                    for record in store.list_candidates(experiment_id)
                    if record.version.status is CandidateStatus.INVALID
                ]
                self.assertEqual(checkpoint.state.value, "completed")
                self.assertGreaterEqual(len(invalid), 1)
                self.assertTrue(
                    all(
                        store.get_candidate_git_snapshot(candidate.candidate_id) is None
                        for candidate in invalid
                    )
                )
                self.assertEqual(store.count_attempts(experiment_id), 2)
                self.assertEqual(store.certification_count(experiment_id), 2)

    def test_valid_demo_candidates_have_verified_git_lineage(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            database = Path(temporary) / "experiment.sqlite3"
            with SQLiteStore(database) as store:
                engine = EvolutionEngine(store)
                experiment_id = engine.create_experiment(demo_experiment())
                engine.run(experiment_id)
                candidates = [record.version for record in store.list_candidates(experiment_id)]

                self.assertEqual(len(candidates), 3)
                snapshots = {
                    candidate.candidate_id: store.get_candidate_git_snapshot(candidate.candidate_id)
                    for candidate in candidates
                }
                self.assertTrue(all(snapshot is not None for snapshot in snapshots.values()))
                baseline = next(candidate for candidate in candidates if candidate.generation == 0)
                self.assertIsNone(snapshots[baseline.candidate_id].parent_commit_id)
                for candidate in candidates:
                    if candidate.parent_candidate_id is not None:
                        parent = next(
                            item
                            for item in candidates
                            if item.candidate_id == candidate.parent_candidate_id
                        )
                        self.assertEqual(
                            snapshots[candidate.candidate_id].parent_commit_id,
                            snapshots[parent.candidate_id].commit_id,
                        )
