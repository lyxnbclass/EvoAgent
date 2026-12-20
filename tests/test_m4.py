from __future__ import annotations

import tempfile
import time
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

from evoagent.cli import _print_comparison_report
from evoagent.core.budgets import (
    RunUsage,
    UsageBucket,
    budget_stop_reason,
    remaining_wall_seconds,
    summarize_usage,
)
from evoagent.core.contracts import (
    CandidateStatus,
    EvaluationRole,
    ExperimentDefinition,
    StrategyId,
    UnknownTokenPolicy,
)
from evoagent.core.engine import AttemptBudgetExceeded, EvolutionEngine, SimulatedInterruption
from evoagent.core.engine_contracts import (
    CandidateFile,
    CandidateProposal,
    EvolutionState,
    FixtureBehavior,
    PPCProbeEvidence,
    StrategyContext,
)
from evoagent.evaluation.fake import DeterministicFixtureEvaluator
from evoagent.fixtures import demo_config_data, demo_experiment
from evoagent.storage.sqlite_store import SQLiteStore
from evoagent.strategies.ppc import PPCStrategy


class FixedCompositionPPC(PPCStrategy):
    def __init__(self, contents: tuple[tuple[str, str], ...]) -> None:
        self.contents = contents

    def compose(
        self,
        context: StrategyContext,
        evidence: tuple[PPCProbeEvidence, ...],
        probe_candidates,
    ) -> CandidateProposal:
        del evidence, probe_candidates
        files = tuple(
            CandidateFile(path=path, contents=contents) for path, contents in self.contents
        )
        return CandidateProposal(files=files, fixture_behavior=FixtureBehavior.REGRESS)


class SequenceCompositionPPC(PPCStrategy):
    def __init__(self, contents_by_generation: tuple[tuple[str, str], ...]) -> None:
        self.contents_by_generation = contents_by_generation

    def compose(
        self,
        context: StrategyContext,
        evidence: tuple[PPCProbeEvidence, ...],
        probe_candidates,
    ) -> CandidateProposal:
        del evidence, probe_candidates
        path, contents = self.contents_by_generation[context.generation - 1]
        return CandidateProposal(
            files=(CandidateFile(path=path, contents=contents),),
            fixture_behavior=FixtureBehavior.REGRESS,
        )


class SlowDeterministicEvaluator(DeterministicFixtureEvaluator):
    def evaluate(self, candidate, tasks, role):
        time.sleep(0.4)
        return super().evaluate(candidate, tasks, role)


class MarkerUnknownEvaluator(DeterministicFixtureEvaluator):
    def __init__(self, marker_path: str) -> None:
        super().__init__()
        self.marker_path = marker_path

    def evaluate(self, candidate, tasks, role):
        Path(self.marker_path).write_text("called", encoding="utf-8")
        return super().evaluate(candidate, tasks, role)


class MeasuredUsageEvaluator(DeterministicFixtureEvaluator):
    def token_usage_upper_bound(self, tasks, role):
        del role
        return len(tasks) * 2

    def evaluate(self, candidate, tasks, role):
        results = super().evaluate(candidate, tasks, role)
        return tuple(
            result.model_copy(update={"input_tokens": 1, "output_tokens": 1})
            for result in results
        )


class PartialUsageEvaluator(DeterministicFixtureEvaluator):
    def evaluate(self, candidate, tasks, role):
        results = super().evaluate(candidate, tasks, role)
        return tuple(
            result.model_copy(update={"input_tokens": 2, "output_tokens": None})
            for result in results
        )


class M4RegularizationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.database = Path(self.temp_dir.name) / "evoagent-m4.sqlite3"

    def test_exact_duplicate_composed_candidate_is_persistently_rejected(self) -> None:
        payload = demo_config_data("ppc", regularization_enabled=True)
        config = ExperimentDefinition.model_validate(payload)
        repeated = (("target/prompts/agent.md", "fixed regression candidate\n"),)

        with SQLiteStore(self.database) as store:
            engine = EvolutionEngine(store, strategy=FixedCompositionPPC(repeated))
            experiment_id = engine.create_experiment(config)
            checkpoint = engine.run(experiment_id)
            second_generation = store.candidates_for_generation(experiment_id, 2)
            filtered = next(
                item for item in second_generation if item.version.status is CandidateStatus.INVALID
            )

            self.assertEqual(checkpoint.state, EvolutionState.COMPLETED)
            self.assertIn("exact duplicate diff", filtered.decision_reason or "")
            self.assertIn("first candidate", filtered.decision_reason or "")
            self.assertIsNone(
                store.certification_for_candidate(
                    experiment_id,
                    filtered.version.candidate_id,
                    EvaluationRole.GATE,
                )
            )
            gate_attempts = sum(
                attempt.role is EvaluationRole.GATE
                for attempt in store.list_attempts(experiment_id)
            )
            self.assertEqual(gate_attempts, 2)
            self.assertEqual(len(store.list_train_lessons(experiment_id)), 2)

        with SQLiteStore(self.database) as reopened:
            saved = next(
                item
                for item in reopened.candidates_for_generation(experiment_id, 2)
                if item.version.status is CandidateStatus.INVALID
            )
            self.assertIn("exact duplicate diff", saved.decision_reason or "")
            self.assertIsNotNone(reopened.get_candidate_git_snapshot(saved.version.candidate_id))

    def test_changed_line_limit_rejects_without_gate_evaluation(self) -> None:
        payload = demo_config_data("ppc", regularization_enabled=True)
        payload["strategy_options"]["regularization"]["max_changed_lines"] = 1
        config = ExperimentDefinition.model_validate(payload)
        expanded = (("target/prompts/agent.md", "one\ntwo\nthree\n"),)

        with SQLiteStore(self.database) as store:
            engine = EvolutionEngine(store, strategy=FixedCompositionPPC(expanded))
            experiment_id = engine.create_experiment(config)
            checkpoint = engine.run(experiment_id)
            rejected = [
                item
                for item in store.list_candidates(experiment_id)
                if item.version.status is CandidateStatus.INVALID
            ]

            self.assertEqual(checkpoint.state, EvolutionState.COMPLETED)
            self.assertEqual(len(rejected), 2)
            self.assertTrue(
                all(
                    "max_changed_lines exceeded" in (item.decision_reason or "")
                    for item in rejected
                )
            )
            gate_attempts = sum(
                attempt.role is EvaluationRole.GATE
                for attempt in store.list_attempts(experiment_id)
            )
            self.assertEqual(gate_attempts, 1)

    def test_changed_file_limit_rejects_candidate(self) -> None:
        payload = demo_config_data("ppc", regularization_enabled=True)
        payload["mutable_paths"] = [
            "target/prompts/agent.md",
            "target/prompts/extra.md",
        ]
        payload["strategy_options"]["regularization"]["max_changed_files"] = 1
        payload["budgets"]["max_generations"] = 1
        config = ExperimentDefinition.model_validate(payload)
        two_file_diff = (
            ("target/prompts/agent.md", "changed prompt\n"),
            ("target/prompts/extra.md", "new file\n"),
        )

        with SQLiteStore(self.database) as store:
            engine = EvolutionEngine(store, strategy=FixedCompositionPPC(two_file_diff))
            experiment_id = engine.create_experiment(config)
            checkpoint = engine.run(experiment_id)
            rejected = next(
                item
                for item in store.candidates_for_generation(experiment_id, 1)
                if item.version.status is CandidateStatus.INVALID
            )

            self.assertEqual(checkpoint.state, EvolutionState.COMPLETED)
            self.assertIn("max_changed_files exceeded", rejected.decision_reason or "")
            gate_attempts = sum(
                attempt.role is EvaluationRole.GATE
                for attempt in store.list_attempts(experiment_id)
            )
            self.assertEqual(gate_attempts, 1)

    def test_filter_toggle_uses_same_inputs_and_reduces_gate_attempts(self) -> None:
        contents_by_generation = (
            ("target/prompts/agent.md", "legal prompt\n"),
            ("target/prompts/agent.md", "legal prompt\n"),
            ("target/prompts/agent.md", "one\ntwo\nthree\nfour\n"),
        )
        payloads = (
            demo_config_data("ppc", regularization_enabled=False),
            demo_config_data("ppc", regularization_enabled=True),
        )
        for payload in payloads:
            payload["budgets"]["max_generations"] = 3
            payload["budgets"]["max_attempts"] = 13
            payload["budgets"]["max_tokens"] = 50_000
            payload["strategy_options"]["regularization"]["max_changed_lines"] = 2
        configs = tuple(ExperimentDefinition.model_validate(item) for item in payloads)
        self.assertEqual(configs[0].dataset.content_digest, configs[1].dataset.content_digest)
        self.assertEqual(configs[0].run_seed, configs[1].run_seed)

        results = []
        with SQLiteStore(self.database) as store:
            for config in configs:
                engine = EvolutionEngine(
                    store,
                    strategy=SequenceCompositionPPC(contents_by_generation),
                )
                experiment_id = engine.create_experiment(config)
                checkpoint = engine.run(experiment_id)
                attempts = store.list_attempts(experiment_id)
                candidates = store.list_candidates(experiment_id)
                reasons = {
                    record.version.generation: record.decision_reason
                    for record in candidates
                    if record.version.status is CandidateStatus.INVALID
                }
                results.append(
                    (
                        checkpoint,
                        sum(item.role is EvaluationRole.TRAIN for item in attempts),
                        sum(item.role is EvaluationRole.GATE for item in attempts),
                        sum(
                            len(store.ppc_probe_results(experiment_id, generation))
                            for generation in range(1, 4)
                        ),
                        reasons,
                    )
                )

        plain, filtered = results
        self.assertEqual(plain[0].state, EvolutionState.COMPLETED)
        self.assertEqual(filtered[0].state, EvolutionState.COMPLETED)
        self.assertEqual(plain[0].comparability_key, filtered[0].comparability_key)
        self.assertEqual(plain[1], 7)
        self.assertEqual(filtered[1], 7)
        self.assertEqual(plain[3], 6)
        self.assertEqual(filtered[3], 6)
        self.assertEqual(plain[2], 3)
        self.assertEqual(filtered[2], 2)
        self.assertEqual(plain[4], {})
        self.assertIn("exact duplicate diff", filtered[4][2] or "")
        self.assertIn("max_changed_lines exceeded", filtered[4][3] or "")

    def test_candidate_safety_rejection_reason_is_persisted(self) -> None:
        payload = demo_config_data("ppc", regularization_enabled=True)
        payload["budgets"]["max_generations"] = 1
        config = ExperimentDefinition.model_validate(payload)
        unsafe = (("target/prompts/unauthorized.md", "must not enter a candidate snapshot\n"),)

        with SQLiteStore(self.database) as store:
            engine = EvolutionEngine(store, strategy=FixedCompositionPPC(unsafe))
            experiment_id = engine.create_experiment(config)
            checkpoint = engine.run(experiment_id)
            rejected = next(
                item
                for item in store.candidates_for_generation(experiment_id, 1)
                if item.version.status is CandidateStatus.INVALID
            )

            self.assertEqual(checkpoint.state, EvolutionState.COMPLETED)
            self.assertIn("candidate safety validation failed", rejected.decision_reason or "")
            self.assertIn("outside the configured surface", rejected.decision_reason or "")
            self.assertIsNone(store.get_candidate_git_snapshot(rejected.version.candidate_id))
            self.assertEqual(
                sum(
                    attempt.role is EvaluationRole.GATE
                    for attempt in store.list_attempts(experiment_id)
                ),
                1,
            )


class M4BudgetTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.database = Path(self.temp_dir.name) / "evoagent-m4-budget.sqlite3"

    def test_unknown_tokens_stop_when_configured(self) -> None:
        payload = demo_config_data()
        payload["budgets"]["max_generations"] = 1
        payload["budgets"]["max_attempts"] = 3
        payload["budgets"]["unknown_token_policy"] = UnknownTokenPolicy.STOP.value
        config = ExperimentDefinition.model_validate(payload)
        marker_path = Path(self.temp_dir.name) / "stop-evaluator-called.txt"

        with SQLiteStore(self.database) as store:
            engine = EvolutionEngine(store, evaluator=MarkerUnknownEvaluator(str(marker_path)))
            experiment_id = engine.create_experiment(config)
            with self.assertRaisesRegex(AttemptBudgetExceeded, "upper bound is unavailable"):
                engine.run(experiment_id)

            self.assertEqual(store.get_experiment(experiment_id).state, EvolutionState.FAILED)
            self.assertEqual(store.count_attempts(experiment_id), 0)
            self.assertEqual(store.certification_count(experiment_id), 0)
            self.assertIn(
                "unknown_token_policy=stop",
                store.get_experiment(experiment_id).last_error or "",
            )
            self.assertFalse(marker_path.exists())

    def test_one_token_budget_with_reserve_stops_before_attempt_or_evaluator(self) -> None:
        payload = demo_config_data()
        payload["budgets"]["max_generations"] = 1
        payload["budgets"]["max_attempts"] = 3
        payload["budgets"]["max_tokens"] = 1
        payload["budgets"]["unknown_token_reserve"] = 1_024
        config = ExperimentDefinition.model_validate(payload)
        marker_path = Path(self.temp_dir.name) / "reserve-evaluator-called.txt"

        with SQLiteStore(self.database) as store:
            engine = EvolutionEngine(store, evaluator=MarkerUnknownEvaluator(str(marker_path)))
            experiment_id = engine.create_experiment(config)
            with self.assertRaisesRegex(AttemptBudgetExceeded, "cannot cover"):
                engine.run(experiment_id)

            self.assertEqual(store.count_attempts(experiment_id), 0)
            self.assertEqual(store.certification_count(experiment_id), 0)
            self.assertFalse(marker_path.exists())

    def test_exact_predicted_token_budget_covers_baseline_without_overrun(self) -> None:
        payload = demo_config_data()
        payload["budgets"]["max_generations"] = 1
        payload["budgets"]["max_attempts"] = 3
        payload["budgets"]["max_tokens"] = 6
        payload["budgets"]["unknown_token_policy"] = UnknownTokenPolicy.STOP.value
        config = ExperimentDefinition.model_validate(payload)

        with SQLiteStore(self.database) as store:
            engine = EvolutionEngine(store, evaluator=MeasuredUsageEvaluator())
            experiment_id = engine.create_experiment(config)
            with self.assertRaisesRegex(AttemptBudgetExceeded, "max_tokens exhausted"):
                engine.run(experiment_id)

            attempts = store.list_attempts(experiment_id)
            usage = summarize_usage(attempts, config)
            self.assertEqual(len(attempts), 2)
            self.assertEqual(store.certification_count(experiment_id), 2)
            self.assertEqual(usage.tokens_used_for_budget, 6)
            self.assertEqual(usage.unknown_token_fields, 0)

    def test_token_budget_exhaustion_prevents_another_evaluation(self) -> None:
        payload = demo_config_data()
        payload["budgets"]["max_generations"] = 1
        payload["budgets"]["max_attempts"] = 3
        payload["budgets"]["max_tokens"] = 6_144
        payload["budgets"]["unknown_token_reserve"] = 1_024
        config = ExperimentDefinition.model_validate(payload)

        with SQLiteStore(self.database) as store:
            engine = EvolutionEngine(store)
            experiment_id = engine.create_experiment(config)
            with self.assertRaisesRegex(AttemptBudgetExceeded, "max_tokens exhausted"):
                engine.run(experiment_id)

            self.assertEqual(store.count_attempts(experiment_id), 2)
            self.assertEqual(store.certification_count(experiment_id), 2)
            self.assertEqual(store.get_experiment(experiment_id).state, EvolutionState.FAILED)

    def test_partial_usage_keeps_unknown_fields_as_na_and_reserves_them(self) -> None:
        payload = demo_config_data()
        payload["budgets"]["max_generations"] = 1
        payload["budgets"]["max_attempts"] = 5
        payload["budgets"]["max_tokens"] = 20_000
        config = ExperimentDefinition.model_validate(payload)

        with SQLiteStore(self.database) as store:
            engine = EvolutionEngine(store, evaluator=PartialUsageEvaluator())
            experiment_id = engine.create_experiment(config)
            checkpoint = engine.run(experiment_id)
            attempts = store.list_attempts(experiment_id)
            usage = summarize_usage(attempts, config)

            self.assertEqual(checkpoint.state, EvolutionState.COMPLETED)
            self.assertTrue(all(item.task_results[0].output_tokens is None for item in attempts))
            self.assertGreater(usage.search.reserved_tokens, 0)
            self.assertGreater(usage.final_evaluation.reserved_tokens, 0)
            self.assertIsNone(usage.search.output_tokens)
            self.assertIsNone(usage.final_evaluation.output_tokens)

    def test_wall_budget_stops_after_elapsed_attempt_limit(self) -> None:
        payload = demo_config_data()
        payload["budgets"]["max_wall_seconds"] = 1
        config = ExperimentDefinition.model_validate(payload)

        with SQLiteStore(self.database) as store:
            engine = EvolutionEngine(store, evaluator=SlowDeterministicEvaluator())
            experiment_id = engine.create_experiment(config)
            with self.assertRaisesRegex(AttemptBudgetExceeded, "max_wall_seconds exhausted"):
                engine.run(experiment_id)

            self.assertEqual(store.count_attempts(experiment_id), 3)
            self.assertLessEqual(store.count_attempts(experiment_id), config.budgets.max_attempts)
            self.assertEqual(store.get_experiment(experiment_id).state, EvolutionState.FAILED)
            attempts = store.list_attempts(experiment_id)
            self.assertEqual(
                [item.status.value for item in attempts],
                ["completed", "completed", "failed"],
            )
            self.assertEqual(store.certification_count(experiment_id), 2)
            self.assertIn(
                "terminated and reaped",
                store.get_experiment(experiment_id).last_error or "",
            )

    def test_wall_budget_remaining_respects_exact_boundary(self) -> None:
        limits = demo_experiment().budgets

        def usage(wall_seconds: float) -> RunUsage:
            empty_bucket = UsageBucket(
                attempts=0,
                provider_requests=0,
                wall_seconds=0.0,
                input_tokens=0,
                output_tokens=0,
                cost_usd=0.0,
                reserved_tokens=0,
                unknown_token_fields=0,
                known_tokens_for_budget=0,
            )
            return RunUsage(
                search=empty_bucket,
                final_evaluation=empty_bucket,
                attempts=1,
                provider_requests=0,
                wall_seconds=wall_seconds,
                tokens_used_for_budget=0,
                unknown_token_fields=0,
            )

        just_before = usage(limits.max_wall_seconds - 0.001)
        at_limit = usage(float(limits.max_wall_seconds))
        self.assertAlmostEqual(remaining_wall_seconds(just_before, limits), 0.001)
        self.assertIsNone(budget_stop_reason(just_before, limits, before_attempt=True))
        self.assertEqual(remaining_wall_seconds(at_limit, limits), 0.0)
        self.assertIn(
            "max_wall_seconds",
            budget_stop_reason(at_limit, limits, before_attempt=True) or "",
        )

    def test_generation_budget_and_search_final_usage_are_separate(self) -> None:
        payload = demo_config_data("ppc")
        payload["budgets"]["max_generations"] = 1
        payload["budgets"]["max_attempts"] = 5
        config = ExperimentDefinition.model_validate(payload)

        with SQLiteStore(self.database) as store:
            engine = EvolutionEngine(store)
            experiment_id = engine.create_experiment(config)
            checkpoint = engine.run(experiment_id)
            attempts = store.list_attempts(experiment_id)
            usage = summarize_usage(attempts, config)

            self.assertEqual(checkpoint.state, EvolutionState.COMPLETED)
            max_generation = max(
                item.version.generation for item in store.list_candidates(experiment_id)
            )
            self.assertEqual(max_generation, 1)
            self.assertGreater(usage.search.attempts, 0)
            self.assertGreater(usage.final_evaluation.attempts, 0)
            self.assertIsNone(usage.search.input_tokens)
            self.assertIsNone(usage.final_evaluation.output_tokens)
            self.assertGreater(usage.search.reserved_tokens, 0)
            self.assertGreater(usage.final_evaluation.reserved_tokens, 0)
            self.assertAlmostEqual(
                usage.wall_seconds,
                usage.search.wall_seconds + usage.final_evaluation.wall_seconds,
                places=12,
            )

    def test_hill_climb_ppc_and_filtered_ppc_share_the_frozen_score_key(self) -> None:
        configs = (
            demo_experiment(StrategyId.HILL_CLIMB),
            demo_experiment(StrategyId.PPC),
            demo_experiment(StrategyId.PPC, regularization_enabled=True),
        )
        checkpoints = []

        with SQLiteStore(self.database) as store:
            for config in configs:
                engine = EvolutionEngine(store)
                experiment_id = engine.create_experiment(config)
                checkpoints.append(engine.run(experiment_id))

            self.assertEqual({item.state for item in checkpoints}, {EvolutionState.COMPLETED})
            self.assertEqual(len({item.comparability_key for item in checkpoints}), 1)
            self.assertEqual(len({item.manifest_hash for item in checkpoints}), 3)

    def test_resume_does_not_duplicate_completed_attempt_budget_usage(self) -> None:
        config = demo_experiment()
        with SQLiteStore(self.database) as store:
            engine = EvolutionEngine(store)
            experiment_id = engine.create_experiment(config)
            with self.assertRaises(SimulatedInterruption):
                engine.run(experiment_id, interrupt_after_certifications=1)
            attempts_before = store.list_attempts(experiment_id)
            self.assertEqual(len(attempts_before), 2)
            before_usage = summarize_usage(attempts_before, config)

        with SQLiteStore(self.database) as store:
            checkpoint = EvolutionEngine(store).run(experiment_id)
            self.assertEqual(checkpoint.state, EvolutionState.COMPLETED)
            attempts_after = store.list_attempts(experiment_id)
            usage_after = summarize_usage(attempts_after, config)
            for previous in attempts_before:
                self.assertEqual(
                    sum(item.evaluation_key == previous.evaluation_key for item in attempts_after),
                    1,
                )
            self.assertEqual(usage_after.attempts, len(attempts_after))
            self.assertGreater(
                usage_after.tokens_used_for_budget,
                before_usage.tokens_used_for_budget,
            )

    def test_cli_comparison_separates_score_comparability_from_attempt_budget(self) -> None:
        configurations = []
        for max_attempts in (5, 6):
            payload = demo_config_data()
            payload["budgets"]["max_generations"] = 1
            payload["budgets"]["max_attempts"] = max_attempts
            configurations.append(ExperimentDefinition.model_validate(payload))

        checkpoints = []
        with SQLiteStore(self.database) as store:
            for config in configurations:
                engine = EvolutionEngine(store)
                experiment_id = engine.create_experiment(config)
                checkpoints.append(engine.run(experiment_id))

            output = StringIO()
            with redirect_stdout(output):
                _print_comparison_report(tuple(configurations), checkpoints)
            report = output.getvalue()
            self.assertEqual(
                checkpoints[0].comparability_key,
                checkpoints[1].comparability_key,
            )
            self.assertIn(
                "Gate scores comparable under the frozen evaluation contract: yes",
                report,
            )
            self.assertIn("Search budgets identical: no", report)
            self.assertIn("max_attempts=5", report)
            self.assertIn("max_attempts=6", report)
