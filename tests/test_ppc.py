from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from evoagent.analysis import classify_task_failure
from evoagent.core.contracts import (
    CandidateStatus,
    EvaluationRole,
    ExperimentDefinition,
    FailureCategory,
    TaskOutcome,
    TaskResult,
    TraceEvent,
    TraceProvenance,
)
from evoagent.core.engine import EvolutionEngine
from evoagent.core.engine_contracts import (
    CandidateFile,
    CandidateVersion,
    EvolutionState,
    FixtureBehavior,
    StrategyContext,
    TrainLesson,
)
from evoagent.evaluation.fake import DeterministicFixtureEvaluator, score_task_results
from evoagent.fixtures import demo_config_data
from evoagent.storage.sqlite_store import SQLiteStore, StoreIntegrityError
from evoagent.strategies.ppc import PPCStrategy


class RecordingPPCStrategy(PPCStrategy):
    def __init__(self) -> None:
        self.contexts: list[StrategyContext] = []

    def propose(self, context: StrategyContext):
        self.contexts.append(context)
        return super().propose(context)


class SimulatedProcessDeath(BaseException):
    pass


class CrashOnSecondProbeEvaluator(DeterministicFixtureEvaluator):
    def __init__(self) -> None:
        super().__init__()
        self.crashed = False

    def evaluate(self, candidate, tasks, role):
        if (
            candidate.generation == 1
            and candidate.candidate_id.endswith("-p2")
            and not self.crashed
        ):
            self.crashed = True
            raise SimulatedProcessDeath()
        return super().evaluate(candidate, tasks, role)


class PPCEngineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.database = Path(self.temp_dir.name) / "evoagent-ppc.sqlite3"

    def test_train_probes_compose_gate_candidate_and_reuse_persistent_lesson(self) -> None:
        payload = demo_config_data("ppc")
        payload["dataset"]["tasks"].append(
            {
                "task_id": "sealed-001",
                "role": "sealed",
                "input_digest": "sha256:" + "c" * 64,
                "expected_fixture_outcome": "fail",
            }
        )
        ppc_config = ExperimentDefinition.model_validate(payload)
        hc_payload = demo_config_data("hill_climb")
        hc_payload["dataset"]["tasks"].append(payload["dataset"]["tasks"][-1])
        hc_config = ExperimentDefinition.model_validate(hc_payload)
        strategy = RecordingPPCStrategy()

        with SQLiteStore(self.database) as store:
            ppc_engine = EvolutionEngine(store, strategy=strategy)
            ppc_id = ppc_engine.create_experiment(ppc_config)
            ppc_checkpoint = ppc_engine.run(ppc_id)
            self.assertEqual(ppc_checkpoint.state, EvolutionState.COMPLETED)

            hc_engine = EvolutionEngine(store)
            hc_id = hc_engine.create_experiment(hc_config)
            hc_checkpoint = hc_engine.run(hc_id)
            self.assertEqual(hc_checkpoint.state, EvolutionState.COMPLETED)
            self.assertEqual(ppc_checkpoint.comparability_key, hc_checkpoint.comparability_key)

            for generation in (1, 2):
                probes = store.ppc_probe_results(ppc_id, generation)
                self.assertEqual(len(probes), 2)
                self.assertTrue(all(probe.role is EvaluationRole.TRAIN for probe in probes))
                self.assertTrue(
                    all(
                        result.role is EvaluationRole.TRAIN
                        for probe in probes
                        for result in probe.task_results
                    )
                )
                generation_candidates = store.candidates_for_generation(ppc_id, generation)
                self.assertEqual(
                    sum(
                        item.version.status is CandidateStatus.PROBED
                        for item in generation_candidates
                    ),
                    2,
                )
                composed = [
                    item
                    for item in generation_candidates
                    if item.version.status in {CandidateStatus.ACCEPTED, CandidateStatus.REJECTED}
                ]
                self.assertEqual(len(composed), 1)
                self.assertIsNotNone(
                    store.certification_for_candidate(
                        ppc_id,
                        composed[0].version.candidate_id,
                        EvaluationRole.GATE,
                    )
                )
                for probe in probes:
                    self.assertIsNone(
                        store.certification_for_candidate(
                            ppc_id,
                            probe.candidate_id,
                            EvaluationRole.GATE,
                        )
                    )

            events = store.list_trace_events(ppc_id)
            self.assertGreater(len(events), 0)
            self.assertTrue(all(event.role is EvaluationRole.TRAIN for event in events))
            self.assertTrue(
                all(
                    event.task_id in {"train-001", None}
                    for event in events
                )
            )
            self.assertTrue(
                any(
                    event.event_type == "probe_completed"
                    and event.provenance is TraceProvenance.DETERMINISTIC_EVALUATOR
                    and event.elapsed_ms is not None
                    and event.input_tokens is None
                    and event.output_tokens is None
                    and event.cost_usd is None
                    for event in events
                )
            )
            self.assertTrue(
                {
                    EvolutionState.PROBING,
                    EvolutionState.COMPOSING,
                }.issubset({event.to_state for event in store.list_events(ppc_id)})
            )

            self.assertEqual(len(strategy.contexts), 2)
            first_context, second_context = strategy.contexts
            self.assertEqual(first_context.train_lessons, ())
            self.assertEqual(len(second_context.train_lessons), 1)
            lesson = second_context.train_lessons[0]
            self.assertEqual(lesson.source_role, EvaluationRole.TRAIN)
            self.assertEqual(lesson.source_generation, 1)
            first_generation_probes = store.ppc_probe_results(ppc_id, 1)
            lesson_traces = tuple(
                store.get_trace_event(trace_id) for trace_id in lesson.evidence_trace_ids
            )
            self.assertEqual(len(lesson_traces), 1)
            self.assertEqual(lesson_traces[0].event_type, "task_observed")
            self.assertEqual(lesson_traces[0].task_id, "train-001")
            self.assertEqual(
                lesson_traces[0].source_attempt_id,
                first_generation_probes[1].attempt_id,
            )
            self.assertEqual(lesson.observation_summary, first_generation_probes[1].lesson_summary)
            lesson_ids = {lesson.lesson_id}
            gen2_proposal_events = [
                event
                for event in events
                if event.event_type == "probe_proposed" and event.event_id.startswith("trace-")
                and "-g2-" in event.event_id
            ]
            self.assertEqual(len(gen2_proposal_events), 2)
            self.assertTrue(
                all(set(event.lesson_ids) == lesson_ids for event in gen2_proposal_events)
            )

            with_lesson = PPCStrategy().propose(second_context)
            without_lesson_context = second_context.model_copy(update={"train_lessons": ()})
            without_lesson = PPCStrategy().propose(without_lesson_context)
            self.assertEqual(
                [proposal.fixture_behavior.value for proposal in with_lesson],
                ["improve", "regress"],
            )
            self.assertEqual(
                [proposal.fixture_behavior.value for proposal in without_lesson],
                ["regress", "improve"],
            )
            self.assertNotEqual(
                with_lesson[0].files[0].contents,
                without_lesson[0].files[0].contents,
            )

            for context in strategy.contexts:
                context_json = json.dumps(context.model_dump(mode="json"), sort_keys=True)
                for hidden_value in (
                    "gate-001",
                    "gate-002",
                    "sealed-001",
                    "expected_fixture_outcome",
                ):
                    self.assertNotIn(hidden_value, context_json)
            self.assertTrue(
                all(
                    result.role is not EvaluationRole.SEALED
                    for attempt in store.list_attempts(ppc_id)
                    for result in attempt.task_results
                )
            )
            self.assertTrue(
                all(
                    certification.evaluation.role is not EvaluationRole.SEALED
                    for certification in store.list_certifications(ppc_id)
                )
            )
            self.assertEqual(store.count_attempts(ppc_id), 9)
            self.assertEqual(store.certification_count(ppc_id), 5)
            self.assertTrue(
                all(
                    record.score == score_task_results(record.evaluation.task_results)
                    for record in store.list_certifications(ppc_id)
                )
            )

            receipt_snapshot = tuple(
                (
                    record.evaluation.evaluation_key,
                    record.evaluation.receipt_digest,
                    record.evaluation.source_attempt_id,
                )
                for record in store.list_certifications(ppc_id)
            )
            with self.assertRaises(sqlite3.IntegrityError):
                store._connection.execute(
                    "UPDATE certified_evaluations SET score = 0.0 WHERE experiment_id = ?",
                    (ppc_id,),
                )
            with self.assertRaises(sqlite3.IntegrityError):
                store._connection.execute(
                    "INSERT OR REPLACE INTO certified_evaluations "
                    "SELECT * FROM certified_evaluations WHERE experiment_id = ? LIMIT 1",
                    (ppc_id,),
                )
            with self.assertRaises(sqlite3.IntegrityError):
                store._connection.execute(
                    "DELETE FROM certified_evaluations WHERE experiment_id = ?",
                    (ppc_id,),
                )
            self.assertEqual(
                receipt_snapshot,
                tuple(
                    (
                        record.evaluation.evaluation_key,
                        record.evaluation.receipt_digest,
                        record.evaluation.source_attempt_id,
                    )
                    for record in store.list_certifications(ppc_id)
                ),
            )

            with self.assertRaises(sqlite3.IntegrityError):
                store._connection.execute(
                    "INSERT INTO trace_events (event_id, experiment_id, generation, "
                    "candidate_id, role, ordinal, event_json, created_at) "
                    "VALUES (?, ?, ?, ?, 'gate', ?, '{}', 'now')",
                    (
                        "forbidden-gate-trace",
                        ppc_id,
                        1,
                        composed[0].version.candidate_id,
                        999999,
                    ),
                )

        with SQLiteStore(self.database) as reopened:
            self.assertEqual(len(reopened.ppc_probe_results(ppc_id, 2)), 2)
            self.assertEqual(len(reopened.list_train_lessons(ppc_id)), 2)
            self.assertEqual(len(reopened.list_trace_events(ppc_id)), len(events))
            self.assertEqual(
                tuple(
                    record.evaluation.receipt_digest
                    for record in reopened.list_certifications(ppc_id)
                ),
                tuple(snapshot[1] for snapshot in receipt_snapshot),
            )

    def test_persistence_rejects_hidden_unbound_and_forged_train_evidence(self) -> None:
        payload = demo_config_data("ppc")
        payload["dataset"]["tasks"].append(
            {
                "task_id": "sealed-001",
                "role": "sealed",
                "input_digest": "sha256:" + "c" * 64,
                "expected_fixture_outcome": "fail",
            }
        )
        config = ExperimentDefinition.model_validate(payload)

        with SQLiteStore(self.database) as store:
            engine = EvolutionEngine(store)
            experiment_id = engine.create_experiment(config)
            checkpoint = engine.run(experiment_id)
            self.assertEqual(checkpoint.state, EvolutionState.COMPLETED)
            probes = store.ppc_probe_results(experiment_id, 1)
            winner = max(probes, key=lambda item: (item.score, -item.probe_index))
            non_winner = min(probes, key=lambda item: (item.score, item.probe_index))

            def task_trace(
                event_id: str,
                probe,
                task_id: str,
                attempt_id: str | None,
                *,
                observation_digest: str | None = None,
            ) -> TraceEvent:
                result = probe.task_results[0]
                classification = classify_task_failure(result)
                return TraceEvent(
                    event_id=event_id,
                    task_id=task_id,
                    candidate_id=probe.candidate_id,
                    source_attempt_id=attempt_id,
                    stage_id="ppc-probe",
                    ordinal=0,
                    event_type="task_observed",
                    provenance=TraceProvenance.DETERMINISTIC_EVALUATOR,
                    role=EvaluationRole.TRAIN,
                    observed_fact=classification.observed_fact,
                    failure_category=classification.category,
                    observation_digest=observation_digest or "sha256:" + "0" * 64,
                    elapsed_ms=(
                        max(0, int(result.wall_seconds * 1000))
                        if result.wall_seconds is not None
                        else None
                    ),
                    input_tokens=result.input_tokens,
                    output_tokens=result.output_tokens,
                    cost_usd=result.cost_usd,
                )

            for hidden_task_id in ("gate-001", "gate-002", "sealed-001"):
                with self.subTest(hidden_task_id=hidden_task_id):
                    with self.assertRaises(StoreIntegrityError):
                        store.save_trace_events(
                            experiment_id,
                            1,
                            (task_trace(
                                f"trace-forged-{hidden_task_id}",
                                winner,
                                hidden_task_id,
                                winner.attempt_id,
                            ),),
                        )

            with self.assertRaises(StoreIntegrityError):
                store.save_trace_events(
                    experiment_id,
                    1,
                    (task_trace("trace-missing-attempt", winner, "train-001", None),),
                )
            with self.assertRaises(StoreIntegrityError):
                store.save_trace_events(
                    experiment_id,
                    1,
                    (task_trace(
                        "trace-wrong-candidate-attempt",
                        non_winner,
                        "train-001",
                        winner.attempt_id,
                    ),),
                )
            with self.assertRaises(StoreIntegrityError):
                store.save_trace_events(
                    experiment_id,
                    1,
                    (task_trace(
                        "trace-wrong-result-digest",
                        winner,
                        "train-001",
                        winner.attempt_id,
                    ),),
                )
            with self.assertRaises(StoreIntegrityError):
                store.save_trace_events(
                    experiment_id,
                    2,
                    (task_trace(
                        "trace-wrong-generation",
                        non_winner,
                        "train-001",
                        non_winner.attempt_id,
                    ),),
                )

            valid_lesson = store.list_train_lessons(experiment_id)[0]
            forged_summary = valid_lesson.model_copy(
                update={
                    "lesson_id": "lesson-forged-summary",
                    "observation_summary": "Synthetic protected answer marker",
                }
            )
            with self.assertRaises(StoreIntegrityError):
                store.save_train_lesson(experiment_id, forged_summary)

            non_winner_events = tuple(
                event.event_id
                for event in store.trace_events_for_generation(experiment_id, 1)
                if event.source_attempt_id == non_winner.attempt_id
                and event.event_type == "task_observed"
            )
            forged_conclusion = TrainLesson(
                lesson_id="lesson-forged-conclusion",
                source_generation=1,
                recommended_behavior=non_winner.behavior,
                observation_summary=non_winner.lesson_summary,
                task_ids=tuple(result.task_id for result in non_winner.task_results),
                evidence_trace_ids=non_winner_events,
            )
            with self.assertRaises(StoreIntegrityError):
                store.save_train_lesson(experiment_id, forged_conclusion)

            proposal_event = next(
                event
                for event in store.trace_events_for_generation(experiment_id, 1)
                if event.event_type == "probe_proposed"
            )
            forged_execution_refs = valid_lesson.model_copy(
                update={
                    "lesson_id": "lesson-proposal-as-evidence",
                    "evidence_trace_ids": (
                        *valid_lesson.evidence_trace_ids,
                        proposal_event.event_id,
                    ),
                }
            )
            with self.assertRaises(StoreIntegrityError):
                store.save_train_lesson(experiment_id, forged_execution_refs)

            other_experiment_id = engine.create_experiment(config)
            foreign_flow_event = TraceEvent(
                event_id="trace-foreign-experiment-candidate",
                candidate_id=winner.candidate_id,
                stage_id="ppc-propose",
                ordinal=0,
                event_type="probe_proposed",
                provenance=TraceProvenance.STRATEGY,
                role=EvaluationRole.TRAIN,
                observed_fact="Train proposal event",
            )
            with self.assertRaises(StoreIntegrityError):
                store.save_trace_events(other_experiment_id, 1, (foreign_flow_event,))
            with self.assertRaises(StoreIntegrityError):
                store.save_ppc_probe_result(other_experiment_id, winner)

            legacy_files = (CandidateFile(path="target/prompts/system.md", contents="legacy"),)
            legacy_baseline = CandidateVersion(
                candidate_id="baseline-legacy-lesson",
                parent_candidate_id=None,
                generation=0,
                tree_digest=engine._tree_digest(legacy_files, FixtureBehavior.BASELINE),
                files=legacy_files,
                fixture_behavior=FixtureBehavior.BASELINE,
                status=CandidateStatus.ACCEPTED,
            )
            store.add_candidate(other_experiment_id, legacy_baseline)
            legacy_candidate = CandidateVersion(
                candidate_id="candidate-legacy-lesson",
                parent_candidate_id=legacy_baseline.candidate_id,
                generation=1,
                tree_digest=engine._tree_digest(legacy_files, FixtureBehavior.IMPROVE),
                files=legacy_files,
                fixture_behavior=FixtureBehavior.IMPROVE,
                status=CandidateStatus.PROPOSED,
            )
            store.add_candidate(other_experiment_id, legacy_candidate)
            legacy_event = TraceEvent(
                event_id="trace-legacy-proposal-only",
                candidate_id=legacy_candidate.candidate_id,
                stage_id="ppc-propose",
                ordinal=0,
                event_type="probe_proposed",
                provenance=TraceProvenance.STRATEGY,
                role=EvaluationRole.TRAIN,
                observed_fact="Proposal event has no execution attempt",
            )
            store.save_trace_events(other_experiment_id, 1, (legacy_event,))
            invalid_legacy_lesson = TrainLesson(
                lesson_id="lesson-legacy-without-probe",
                source_generation=1,
                recommended_behavior=FixtureBehavior.IMPROVE,
                observation_summary="Unverified legacy summary",
                task_ids=("train-001",),
                evidence_trace_ids=(legacy_event.event_id,),
            )
            store._connection.execute(
                "INSERT INTO lessons (lesson_id, experiment_id, source_generation, "
                "source_role, primary_trace_event_id, lesson_json, created_at) "
                "VALUES (?, ?, ?, 'train', ?, ?, ?)",
                (
                    invalid_legacy_lesson.lesson_id,
                    other_experiment_id,
                    invalid_legacy_lesson.source_generation,
                    legacy_event.event_id,
                    store._dump_json(invalid_legacy_lesson),
                    store._now(),
                ),
            )
            store._connection.execute(
                "INSERT INTO lesson_evidence (lesson_id, trace_event_id, experiment_id, role) "
                "VALUES (?, ?, ?, 'train')",
                (
                    invalid_legacy_lesson.lesson_id,
                    legacy_event.event_id,
                    other_experiment_id,
                ),
            )
            self.assertEqual(store.list_train_lessons(other_experiment_id), ())

    def test_recovery_after_probe_persisted_reuses_attempt_and_certificate_budget(self) -> None:
        config = ExperimentDefinition.model_validate(demo_config_data("ppc"))
        with SQLiteStore(self.database) as store:
            engine = EvolutionEngine(store)
            experiment_id = engine.create_experiment(config)
            original_save = store.save_ppc_probe_result
            crashed = [False]

            def save_probe_then_crash(run_id, evidence):
                original_save(run_id, evidence)
                if evidence.probe_index == 1 and not crashed[0]:
                    crashed[0] = True
                    raise SimulatedProcessDeath()

            store.save_ppc_probe_result = save_probe_then_crash
            with self.assertRaises(SimulatedProcessDeath):
                engine.run(experiment_id)
            checkpoint = store.get_experiment(experiment_id)
            saved_probe = store.ppc_probe_result(experiment_id, 1, 1)
            self.assertEqual(checkpoint.state, EvolutionState.PROBING)
            self.assertIsNotNone(saved_probe)
            self.assertEqual(store.count_attempts(experiment_id), 3)
            self.assertEqual(store.certification_count(experiment_id), 2)

        with SQLiteStore(self.database) as reopened:
            checkpoint = EvolutionEngine(reopened).run(experiment_id)
            probe = reopened.ppc_probe_result(experiment_id, 1, 1)
            attempt_rows = reopened._connection.execute(
                "SELECT COUNT(*) FROM evaluation_attempts WHERE attempt_id = ?",
                (probe.attempt_id,),
            ).fetchone()[0]
            certifications = reopened.list_certifications(experiment_id)
            self.assertEqual(checkpoint.state, EvolutionState.COMPLETED)
            self.assertEqual(probe.attempt_id, saved_probe.attempt_id)
            self.assertEqual(attempt_rows, 1)
            self.assertEqual(reopened.count_attempts(experiment_id), 9)
            self.assertEqual(reopened.certification_count(experiment_id), 5)
            self.assertEqual(
                len({item.evaluation.evaluation_key for item in certifications}),
                5,
            )

    def test_recovery_after_lesson_persisted_keeps_one_lesson_and_certificate(self) -> None:
        config = ExperimentDefinition.model_validate(demo_config_data("ppc"))
        with SQLiteStore(self.database) as store:
            engine = EvolutionEngine(store)
            experiment_id = engine.create_experiment(config)
            original_save = store.save_train_lesson
            crashed = [False]

            def save_lesson_then_crash(run_id, lesson):
                original_save(run_id, lesson)
                if lesson.source_generation == 1 and not crashed[0]:
                    crashed[0] = True
                    raise SimulatedProcessDeath()

            store.save_train_lesson = save_lesson_then_crash
            with self.assertRaises(SimulatedProcessDeath):
                engine.run(experiment_id)
            checkpoint = store.get_experiment(experiment_id)
            self.assertEqual(checkpoint.state, EvolutionState.COMPOSING)
            self.assertEqual(checkpoint.current_generation, 1)
            self.assertEqual(len(store.list_train_lessons(experiment_id)), 1)
            self.assertEqual(store.count_attempts(experiment_id), 4)
            self.assertEqual(store.certification_count(experiment_id), 2)

        with SQLiteStore(self.database) as reopened:
            checkpoint = EvolutionEngine(reopened).run(experiment_id)
            lessons = reopened.list_train_lessons(experiment_id)
            certifications = reopened.list_certifications(experiment_id)
            self.assertEqual(checkpoint.state, EvolutionState.COMPLETED)
            self.assertEqual(len(lessons), 2)
            self.assertEqual(
                sum(lesson.source_generation == 1 for lesson in lessons),
                1,
            )
            self.assertEqual(reopened.count_attempts(experiment_id), 9)
            self.assertEqual(reopened.certification_count(experiment_id), 5)
            self.assertEqual(
                len({item.evaluation.evaluation_key for item in certifications}),
                5,
            )

    def test_recovery_reuses_completed_probe_and_retries_only_running_probe(self) -> None:
        config = ExperimentDefinition.model_validate(demo_config_data("ppc"))
        with SQLiteStore(self.database) as store:
            experiment_id = EvolutionEngine(
                store,
                evaluator=CrashOnSecondProbeEvaluator(),
            ).create_experiment(config)
            with self.assertRaises(SimulatedProcessDeath):
                EvolutionEngine(store, evaluator=CrashOnSecondProbeEvaluator()).run(experiment_id)
            self.assertEqual(store.get_experiment(experiment_id).state, EvolutionState.PROBING)
            self.assertEqual(len(store.ppc_probe_results(experiment_id, 1)), 1)
            running = [
                attempt
                for attempt in store.list_attempts(experiment_id)
                if attempt.status.value == "running"
            ]
            self.assertEqual(len(running), 1)

        with SQLiteStore(self.database) as reopened:
            checkpoint = EvolutionEngine(reopened).run(experiment_id)
            self.assertEqual(checkpoint.state, EvolutionState.COMPLETED)
            self.assertEqual(len(reopened.ppc_probe_results(experiment_id, 1)), 2)
            attempts = reopened.list_attempts(experiment_id)
            self.assertEqual(sum(attempt.status.value == "failed" for attempt in attempts), 1)
            self.assertLessEqual(len(attempts), config.budgets.max_attempts)
            self.assertEqual(reopened.certification_count(experiment_id), 5)

    def test_failure_classifier_is_deterministic_and_fact_only(self) -> None:
        expected = {
            TaskOutcome.PASS: FailureCategory.NONE,
            TaskOutcome.FAIL: FailureCategory.BEHAVIORAL_FAILURE,
            TaskOutcome.TIMEOUT: FailureCategory.TIMEOUT,
            TaskOutcome.INFRA_ERROR: FailureCategory.INFRASTRUCTURE_ERROR,
        }
        for outcome, category in expected.items():
            with self.subTest(outcome=outcome):
                result = TaskResult(task_id="train-001", role=EvaluationRole.TRAIN, outcome=outcome)
                first = classify_task_failure(result)
                self.assertEqual(first.category, category)
                self.assertEqual(first, classify_task_failure(result))
                self.assertIn(f"outcome={outcome.value}", first.observed_fact)
                self.assertNotIn("hypothesis", first.observed_fact.lower())


if __name__ == "__main__":
    unittest.main()
