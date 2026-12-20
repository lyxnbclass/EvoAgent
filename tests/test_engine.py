from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from evoagent.core.contracts import (
    CandidateStatus,
    EvaluationRole,
    ExperimentDefinition,
    TaskFixture,
    TaskOutcome,
    TaskResult,
)
from evoagent.core.engine import (
    AttemptBudgetExceeded,
    EvolutionEngine,
    SimulatedInterruption,
)
from evoagent.core.engine_contracts import (
    CandidateProposal,
    CandidateVersion,
    EvolutionState,
    StrategyContext,
)
from evoagent.evaluation.fake import (
    DeterministicFixtureEvaluator,
    EvaluationExecutionError,
)
from evoagent.fixtures import demo_config_data, demo_experiment
from evoagent.storage.sqlite_store import SQLiteStore, StoreIntegrityError
from evoagent.strategies.hill_climb import HillClimbStrategy


class RecordingStrategy:
    def __init__(self) -> None:
        self.delegate = HillClimbStrategy()
        self.contexts: list[StrategyContext] = []

    def propose(self, context: StrategyContext):
        self.contexts.append(context)
        return self.delegate.propose(context)


class DuplicateProposalStrategy:
    def propose(self, context: StrategyContext) -> tuple[CandidateProposal, ...]:
        proposal = HillClimbStrategy().propose(context)[0]
        return proposal, proposal


class InvalidResultEvaluator(DeterministicFixtureEvaluator):
    def evaluate(
        self,
        candidate: CandidateVersion,
        tasks: tuple[TaskFixture, ...],
        role: EvaluationRole,
    ) -> tuple[TaskResult, ...]:
        return ()


class SimulatedProcessDeath(BaseException):
    pass


class CrashingEvaluator(DeterministicFixtureEvaluator):
    def evaluate(
        self,
        candidate: CandidateVersion,
        tasks: tuple[TaskFixture, ...],
        role: EvaluationRole,
    ) -> tuple[TaskResult, ...]:
        raise SimulatedProcessDeath()


class CrashingCandidateStore(SQLiteStore):
    def __init__(self, database: Path) -> None:
        super().__init__(database)
        self.crash_after_first_child = True

    def add_candidate(self, experiment_id: str, version: CandidateVersion) -> None:
        super().add_candidate(experiment_id, version)
        if version.generation == 1 and self.crash_after_first_child:
            self.crash_after_first_child = False
            raise SimulatedInterruption("simulated crash during proposal persistence")


class LeakyFailureEvaluator(DeterministicFixtureEvaluator):
    def __init__(self) -> None:
        super().__init__()
        self.failed_once = False

    def evaluate(
        self,
        candidate: CandidateVersion,
        tasks: tuple[TaskFixture, ...],
        role: EvaluationRole,
    ) -> tuple[TaskResult, ...]:
        if not self.failed_once:
            self.failed_once = True
            raise EvaluationExecutionError("gate-001=hidden-label")
        return super().evaluate(candidate, tasks, role)


class EvolutionEngineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.database = Path(self.temp_dir.name) / "evoagent.sqlite3"

    def test_demo_records_baseline_accepted_and_rejected_candidates(self) -> None:
        with SQLiteStore(self.database) as store:
            engine = EvolutionEngine(store)
            experiment_id = engine.create_experiment(demo_experiment())
            checkpoint = engine.run(experiment_id)

            self.assertEqual(checkpoint.state, EvolutionState.COMPLETED)
            candidates = store.list_candidates(experiment_id)
            self.assertEqual(len(candidates), 3)
            by_generation = {record.version.generation: record for record in candidates}
            self.assertEqual(by_generation[0].version.status, CandidateStatus.ACCEPTED)
            self.assertEqual(by_generation[1].version.status, CandidateStatus.ACCEPTED)
            self.assertEqual(by_generation[2].version.status, CandidateStatus.REJECTED)
            self.assertEqual(by_generation[0].version.score, 0.5)
            self.assertEqual(by_generation[1].version.score, 1.0)
            self.assertEqual(by_generation[2].version.score, 0.0)
            self.assertEqual(
                checkpoint.frontier_candidate_id,
                by_generation[1].version.candidate_id,
                "a rejected later candidate must leave the accepted frontier unchanged",
            )

            certifications = store.list_certifications(experiment_id)
            keys = [item.evaluation.evaluation_key for item in certifications]
            self.assertEqual(len(keys), len(set(keys)))
            self.assertEqual(store.certification_count(experiment_id), 5)
            self.assertLessEqual(
                store.count_attempts(experiment_id),
                checkpoint.config.budgets.max_attempts,
            )
            self.assertTrue(
                all(item.evaluation.role is not EvaluationRole.SEALED for item in certifications)
            )
            events = store.list_events(experiment_id)
            states = {event.to_state for event in events}
            self.assertEqual(len({event.trace_id for event in events}), 1)
            self.assertTrue(events[0].trace_id.startswith("trace-"))
            self.assertTrue(
                {
                    EvolutionState.BASELINING,
                    EvolutionState.ANALYZING,
                    EvolutionState.PROPOSING,
                    EvolutionState.VALIDATING,
                    EvolutionState.EVALUATING,
                    EvolutionState.DECIDING,
                    EvolutionState.RECORDED,
                    EvolutionState.NEXT_GENERATION,
                    EvolutionState.COMPLETED,
                }.issubset(states)
            )

    def test_gate_and_sealed_labels_are_not_in_strategy_input(self) -> None:
        payload = demo_config_data()
        payload["dataset"]["tasks"].append(
            {
                "task_id": "sealed-001",
                "role": "sealed",
                "input_digest": "sha256:" + "c" * 64,
                "expected_fixture_outcome": "fail",
            }
        )
        config = ExperimentDefinition.model_validate(payload)
        strategy = RecordingStrategy()

        with SQLiteStore(self.database) as store:
            engine = EvolutionEngine(store, strategy=strategy)
            experiment_id = engine.create_experiment(config)
            engine.run(experiment_id)

            self.assertEqual(len(strategy.contexts), 2)
            for context in strategy.contexts:
                serialized = json.dumps(context.model_dump(mode="json"), sort_keys=True)
                self.assertNotIn("gate-001", serialized)
                self.assertNotIn("gate-002", serialized)
                self.assertNotIn("sealed-001", serialized)
                self.assertNotIn("expected_fixture_outcome", serialized)
                self.assertNotIn('"score"', serialized)
                self.assertNotIn('"status"', serialized)
                self.assertTrue(
                    all(
                        task.role is EvaluationRole.TRAIN
                        for task in context.training_feedback.tasks
                    )
                )
                self.assertTrue(
                    all(
                        result.role is EvaluationRole.TRAIN
                        for result in context.training_feedback.results
                    )
                )
            self.assertTrue(
                all(
                    item.evaluation.role is not EvaluationRole.SEALED
                    for item in store.list_certifications(experiment_id)
                )
            )

    def test_restart_after_certification_reuses_receipt_without_duplicate(self) -> None:
        with SQLiteStore(self.database) as store:
            engine = EvolutionEngine(store)
            experiment_id = engine.create_experiment(demo_experiment())
            with self.assertRaises(SimulatedInterruption):
                engine.run(experiment_id, interrupt_after_certifications=2)
            self.assertEqual(store.get_experiment(experiment_id).state, EvolutionState.INTERRUPTED)
            self.assertEqual(store.certification_count(experiment_id), 2)

        with SQLiteStore(self.database) as reopened_store:
            checkpoint = EvolutionEngine(reopened_store).run(experiment_id)
            self.assertEqual(checkpoint.state, EvolutionState.COMPLETED)
            certifications = reopened_store.list_certifications(experiment_id)
            keys = [item.evaluation.evaluation_key for item in certifications]
            self.assertEqual(len(keys), len(set(keys)))
            self.assertEqual(len(certifications), 5)
            attempts = reopened_store.list_attempts(experiment_id)
            self.assertEqual(len(attempts), 5)
            baseline_id = reopened_store.list_candidates(experiment_id)[0].version.candidate_id
            baseline_source_ids = {
                certification.evaluation.source_attempt_id
                for role in (EvaluationRole.TRAIN, EvaluationRole.GATE)
                if (
                    certification := reopened_store.certification_for_candidate(
                        experiment_id,
                        baseline_id,
                        role,
                    )
                )
                is not None
            }
            baseline_attempts = [
                item for item in attempts if item.attempt_id in baseline_source_ids
            ]
            self.assertEqual(len(baseline_attempts), 2)

    def test_restart_recovers_running_attempt_after_process_death(self) -> None:
        with SQLiteStore(self.database) as store:
            engine = EvolutionEngine(store, evaluator=CrashingEvaluator())
            experiment_id = engine.create_experiment(demo_experiment())
            with self.assertRaises(SimulatedProcessDeath):
                engine.run(experiment_id)
            self.assertEqual(store.get_experiment(experiment_id).state, EvolutionState.BASELINING)
            self.assertEqual(store.list_attempts(experiment_id)[0].status.value, "running")

        with SQLiteStore(self.database) as reopened_store:
            checkpoint = EvolutionEngine(reopened_store).run(experiment_id)
            self.assertEqual(checkpoint.state, EvolutionState.COMPLETED)
            attempts = reopened_store.list_attempts(experiment_id)
            self.assertEqual(len(attempts), 6)
            self.assertEqual(sum(attempt.status.value == "failed" for attempt in attempts), 1)
            certifications = reopened_store.list_certifications(experiment_id)
            self.assertEqual(len(certifications), 5)
            keys = [record.evaluation.evaluation_key for record in certifications]
            self.assertEqual(len(keys), len(set(keys)))

    def test_restart_recreates_all_proposals_after_partial_generation_write(self) -> None:
        payload = demo_config_data()
        payload["strategy_options"]["max_candidate_variants"] = 2
        payload["budgets"]["max_attempts"] = 7
        config = ExperimentDefinition.model_validate(payload)

        with CrashingCandidateStore(self.database) as store:
            engine = EvolutionEngine(store)
            experiment_id = engine.create_experiment(config)
            with self.assertRaises(SimulatedInterruption):
                engine.run(experiment_id)
            self.assertEqual(store.get_experiment(experiment_id).state, EvolutionState.INTERRUPTED)
            self.assertEqual(len(store.candidates_for_generation(experiment_id, 1)), 1)

        with SQLiteStore(self.database) as reopened_store:
            checkpoint = EvolutionEngine(reopened_store).run(experiment_id)
            self.assertEqual(checkpoint.state, EvolutionState.COMPLETED)
            self.assertEqual(len(reopened_store.candidates_for_generation(experiment_id, 1)), 2)
            self.assertEqual(len(reopened_store.candidates_for_generation(experiment_id, 2)), 2)
            self.assertEqual(reopened_store.count_attempts(experiment_id), 7)
            self.assertEqual(reopened_store.certification_count(experiment_id), 7)

    def test_store_rejects_illegal_state_changes_and_repeated_recovery_is_idempotent(self) -> None:
        with SQLiteStore(self.database) as store:
            engine = EvolutionEngine(store)
            experiment_id = engine.create_experiment(demo_experiment())
            with self.assertRaises(StoreIntegrityError):
                store.transition(
                    experiment_id,
                    EvolutionState.INITIALIZED,
                    EvolutionState.COMPLETED,
                )
            self.assertEqual(store.get_experiment(experiment_id).state, EvolutionState.INITIALIZED)
            with self.assertRaises(sqlite3.IntegrityError):
                store._connection.execute(
                    "UPDATE experiments SET state = ? WHERE experiment_id = ?",
                    (EvolutionState.COMPLETED.value, experiment_id),
                )

            store.transition(
                experiment_id,
                EvolutionState.INITIALIZED,
                EvolutionState.BASELINING,
            )
            with self.assertRaises(StoreIntegrityError):
                store.mark_interrupted(experiment_id, EvolutionState.DECIDING)
            self.assertEqual(store.get_experiment(experiment_id).state, EvolutionState.BASELINING)
            store.mark_interrupted(experiment_id, EvolutionState.BASELINING)
            with self.assertRaises(StoreIntegrityError):
                store.transition(
                    experiment_id,
                    EvolutionState.INTERRUPTED,
                    EvolutionState.DECIDING,
                )
            with self.assertRaises(sqlite3.IntegrityError):
                store._connection.execute(
                    "UPDATE experiments SET state = 'deciding' WHERE experiment_id = ?",
                    (experiment_id,),
                )
            event_count = len(store.list_events(experiment_id))
            store.mark_interrupted(experiment_id, EvolutionState.BASELINING)
            self.assertEqual(len(store.list_events(experiment_id)), event_count)
            with self.assertRaises(StoreIntegrityError):
                store.mark_interrupted(experiment_id, EvolutionState.ANALYZING)
            self.assertEqual(
                EvolutionEngine(store).run(experiment_id).state, EvolutionState.COMPLETED
            )

    def test_completed_attempt_is_idempotent_but_cannot_be_replaced(self) -> None:
        with SQLiteStore(self.database) as store:
            engine = EvolutionEngine(store)
            experiment_id = engine.create_experiment(demo_experiment())
            engine.run(experiment_id)
            attempt = store.list_attempts(experiment_id)[0]
            replay = store.complete_attempt(attempt.attempt_id, attempt.task_results)
            self.assertEqual(replay.task_results, attempt.task_results)
            changed = (attempt.task_results[0].model_copy(update={"outcome": TaskOutcome.FAIL}),)
            with self.assertRaises(StoreIntegrityError):
                store.complete_attempt(attempt.attempt_id, changed)
            with self.assertRaises(sqlite3.IntegrityError):
                store._connection.execute(
                    "UPDATE evaluation_attempts SET task_results_json = '[]' WHERE attempt_id = ?",
                    (attempt.attempt_id,),
                )

    def test_migrations_preserve_and_protect_receipts(self) -> None:
        for old_version in (1, 2, 3, 4, 5, 6, 7):
            with self.subTest(old_version=old_version):
                self._check_receipt_migration(old_version)

    def _check_receipt_migration(self, old_version: int) -> None:
        database = Path(self.temp_dir.name) / f"v{old_version}.sqlite3"
        with SQLiteStore(database) as store:
            engine = EvolutionEngine(store)
            experiment_id = engine.create_experiment(demo_experiment())
            engine.run(experiment_id)
            certifications = store.list_certifications(experiment_id)
            attempts = store.list_attempts(experiment_id)
            events = store.list_events(experiment_id)
            if old_version <= 5:
                for trigger in (
                    "final_candidate_freeze_insert_guard",
                    "final_candidate_freeze_no_replace",
                    "final_candidate_freeze_no_update",
                    "final_candidate_freeze_no_delete",
                    "frozen_candidate_must_remain_accepted",
                    "sealed_authorization_insert_guard",
                    "sealed_authorization_no_replace",
                    "sealed_authorization_no_update",
                    "sealed_authorization_no_delete",
                ):
                    store._connection.execute(f"DROP TRIGGER {trigger}")
                store._connection.execute("DROP TABLE sealed_assessment_authorizations")
                store._connection.execute("DROP TABLE final_candidate_freezes")
            ppc_triggers = (
                "lesson_evidence_insert_guard",
                "lesson_evidence_no_replace",
                "lesson_evidence_no_update",
                "lesson_evidence_no_delete",
                "lesson_insert_guard",
                "lesson_no_replace",
                "lesson_no_update",
                "lesson_no_delete",
                "ppc_probe_insert_guard",
                "ppc_probe_no_replace",
                "ppc_probe_no_update",
                "ppc_probe_no_delete",
                "trace_event_insert_guard",
                "trace_event_no_replace",
                "trace_event_no_update",
                "trace_event_no_delete",
            )
            if old_version <= 6:
                for trigger in ppc_triggers:
                    store._connection.execute(f"DROP TRIGGER {trigger}")
                for table in ("lesson_evidence", "lessons", "ppc_probe_results", "trace_events"):
                    store._connection.execute(f"DROP TABLE {table}")
            else:
                store._connection.execute("ALTER TABLE trace_events DROP COLUMN task_id")
            if old_version < 4:
                for trigger in (
                    "certified_evaluations_no_replace",
                    "evaluation_attempts_no_replace",
                    "experiment_resume_state_guard",
                ):
                    store._connection.execute(f"DROP TRIGGER {trigger}")
            if old_version < 3:
                for trigger in (
                    "experiment_state_transition_guard",
                    "attempt_identity_immutable",
                    "attempt_terminal_immutable",
                    "attempt_no_delete",
                    "attempt_status_transition_guard",
                ):
                    store._connection.execute(f"DROP TRIGGER {trigger}")
                store._connection.execute("DROP TABLE allowed_state_transitions")
            if old_version == 1:
                store._connection.execute("DROP INDEX events_by_trace")
                store._connection.execute("ALTER TABLE state_events DROP COLUMN trace_id")
            if old_version <= 4:
                for trigger in (
                    "candidate_git_snapshot_insert_guard",
                    "candidate_git_snapshot_no_replace",
                    "candidate_git_snapshot_no_update",
                    "candidate_git_snapshot_no_delete",
                ):
                    store._connection.execute(f"DROP TRIGGER {trigger}")
                store._connection.execute("DROP TABLE candidate_git_snapshots")
            store._connection.execute(f"PRAGMA user_version = {old_version}")

        with SQLiteStore(database) as store:
            self.assertEqual(store._connection.execute("PRAGMA user_version").fetchone()[0], 15)
            self.assertIsNotNone(
                store._connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' "
                    "AND name='candidate_git_snapshots'"
                ).fetchone()
            )
            for table in ("final_candidate_freezes", "sealed_assessment_authorizations"):
                self.assertIsNotNone(
                    store._connection.execute(
                        "SELECT name FROM sqlite_master WHERE type='table' AND name = ?",
                        (table,),
                    ).fetchone()
                )
            # An ordinary SQLite connection does not enable recursive_triggers.
            with closing(sqlite3.connect(database)) as direct_db, direct_db:
                for statement in (
                    "UPDATE certified_evaluations SET score = 0.75",
                    "DELETE FROM certified_evaluations",
                    "INSERT OR REPLACE INTO certified_evaluations "
                    "SELECT * FROM certified_evaluations LIMIT 1",
                    "INSERT OR REPLACE INTO evaluation_attempts "
                    "SELECT * FROM evaluation_attempts LIMIT 1",
                ):
                    with self.assertRaises(sqlite3.IntegrityError):
                        direct_db.execute(statement)
            self.assertEqual(store.list_certifications(experiment_id), certifications)
            self.assertEqual(store.list_attempts(experiment_id), attempts)
            self.assertEqual(store.list_events(experiment_id), events)

    def test_identical_candidates_share_a_single_certification(self) -> None:
        payload = demo_config_data()
        payload["strategy_options"]["max_candidate_variants"] = 2
        payload["budgets"]["max_attempts"] = 7
        config = ExperimentDefinition.model_validate(payload)
        with SQLiteStore(self.database) as store:
            engine = EvolutionEngine(store, strategy=DuplicateProposalStrategy())
            experiment_id = engine.create_experiment(config)
            checkpoint = engine.run(experiment_id)
            first, second = store.candidates_for_generation(experiment_id, 1)
            first_gate = store.certification_for_candidate(
                experiment_id, first.version.candidate_id, EvaluationRole.GATE
            )
            self.assertIsNotNone(first_gate)
            self.assertEqual(
                first_gate,
                store.certification_for_candidate(
                    experiment_id, second.version.candidate_id, EvaluationRole.GATE
                ),
            )
            self.assertEqual(store.certification_count(experiment_id), 5)
            self.assertEqual(store.count_attempts(experiment_id), 5)
            self.assertEqual(checkpoint.frontier_candidate_id, second.version.candidate_id)

    def test_equal_score_loser_reason_does_not_claim_a_higher_score(self) -> None:
        payload = demo_config_data()
        payload["strategy_options"]["max_candidate_variants"] = 2
        payload["budgets"]["max_attempts"] = 7
        config = ExperimentDefinition.model_validate(payload)

        with SQLiteStore(self.database) as store:
            engine = EvolutionEngine(store, strategy=DuplicateProposalStrategy())
            experiment_id = engine.create_experiment(config)
            checkpoint = engine.run(experiment_id)
            first, second = store.candidates_for_generation(experiment_id, 1)

            self.assertEqual(first.version.score, second.version.score)
            self.assertGreater(first.version.score, 0.5)
            self.assertEqual(first.version.status, CandidateStatus.REJECTED)
            self.assertEqual(second.version.status, CandidateStatus.ACCEPTED)
            self.assertEqual(checkpoint.frontier_candidate_id, second.version.candidate_id)
            self.assertEqual(
                first.version.decision_reason,
                "another candidate was selected for the single frontier",
            )

    def test_invalid_result_closes_active_attempt_without_certifying(self) -> None:
        with SQLiteStore(self.database) as store:
            engine = EvolutionEngine(store, evaluator=InvalidResultEvaluator())
            experiment_id = engine.create_experiment(demo_experiment())
            with self.assertRaises(StoreIntegrityError):
                engine.run(experiment_id)
            self.assertEqual(store.get_experiment(experiment_id).state, EvolutionState.FAILED)
            self.assertEqual(store.certification_count(experiment_id), 0)
            attempts = store.list_attempts(experiment_id)
            self.assertEqual([attempt.status.value for attempt in attempts], ["failed"])

    def test_evaluator_exception_text_is_not_written_to_attempts_or_events(self) -> None:
        with SQLiteStore(self.database) as store:
            engine = EvolutionEngine(store, evaluator=LeakyFailureEvaluator())
            experiment_id = engine.create_experiment(demo_experiment())
            engine.run(experiment_id)
            stored_errors = store._connection.execute(
                "SELECT error FROM evaluation_attempts WHERE error IS NOT NULL"
            ).fetchall()
            event_text = json.dumps(
                [event.model_dump(mode="json") for event in store.list_events(experiment_id)]
            )
            self.assertEqual(len(stored_errors), 1)
            self.assertNotIn("gate-001", str(stored_errors[0]["error"]))
            self.assertNotIn("gate-001", event_text)

    def test_failed_evaluation_retry_consumes_attempt_but_certifies_once(self) -> None:
        with SQLiteStore(self.database) as store:
            engine = EvolutionEngine(
                store,
                evaluator=DeterministicFixtureEvaluator(fail_first_attempts=1),
            )
            experiment_id = engine.create_experiment(demo_experiment())
            engine.run(experiment_id)
            attempts = store.list_attempts(experiment_id)
            failed = [attempt for attempt in attempts if attempt.status.value == "failed"]
            self.assertEqual(len(failed), 1)
            same_key = [
                attempt
                for attempt in attempts
                if attempt.evaluation_key == failed[0].evaluation_key
            ]
            self.assertEqual(len(same_key), 2)
            self.assertEqual(store.certification_count(experiment_id), 5)
            self.assertLessEqual(len(attempts), demo_experiment().budgets.max_attempts)

    def test_two_variants_run_with_explicit_seven_attempt_budget(self) -> None:
        payload = demo_config_data()
        payload["strategy_options"]["max_candidate_variants"] = 2
        payload["budgets"]["max_attempts"] = 7
        config = ExperimentDefinition.model_validate(payload)
        with SQLiteStore(self.database) as store:
            engine = EvolutionEngine(store)
            experiment_id = engine.create_experiment(config)
            engine.run(experiment_id)
            self.assertEqual(store.count_attempts(experiment_id), 7)
            decisions = [
                record.version.status
                for record in store.list_candidates(experiment_id)
                if record.version.generation > 0
            ]
            self.assertIn(CandidateStatus.ACCEPTED, decisions)
            self.assertIn(CandidateStatus.REJECTED, decisions)

    def test_retry_never_exceeds_exact_attempt_budget(self) -> None:
        payload = demo_config_data()
        payload["budgets"]["max_attempts"] = 5
        config = ExperimentDefinition.model_validate(payload)
        with SQLiteStore(self.database) as store:
            engine = EvolutionEngine(
                store,
                evaluator=DeterministicFixtureEvaluator(fail_first_attempts=1),
            )
            experiment_id = engine.create_experiment(config)
            with self.assertRaises(AttemptBudgetExceeded):
                engine.run(experiment_id)
            self.assertEqual(store.get_experiment(experiment_id).state, EvolutionState.FAILED)
            self.assertEqual(store.count_attempts(experiment_id), 5)
            self.assertLessEqual(store.count_attempts(experiment_id), config.budgets.max_attempts)


if __name__ == "__main__":
    unittest.main()
