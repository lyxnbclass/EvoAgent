from __future__ import annotations

import unittest
from pathlib import Path

from pydantic import ValidationError

from evoagent.core.config import ConfigLoadError, load_config, parse_config_text
from evoagent.core.contracts import Candidate, CandidateStatus, ExperimentDefinition, TargetId
from evoagent.fixtures import demo_config_data, demo_dataset


class ConfigValidationTests(unittest.TestCase):
    def test_demo_yaml_loads_with_safe_parser(self) -> None:
        config_path = Path(__file__).resolve().parents[1] / "configs" / "demo.yaml"
        config = load_config(config_path)
        self.assertEqual(config.strategy_id.value, "hill_climb")
        self.assertEqual(len(config.dataset.tasks), 3)
        self.assertEqual(config.dataset.content_digest, demo_dataset().content_digest)

    def test_non_mapping_and_unsafe_yaml_reject(self) -> None:
        with self.assertRaises(ConfigLoadError):
            parse_config_text("- not-a-config")
        with self.assertRaises(ConfigLoadError):
            parse_config_text("!!python/object/apply:os.system ['echo unsafe']")

    def test_unknown_strategy_target_and_dataset_reject(self) -> None:
        for path, value in (
            (("strategy_id",), "unknown-strategy"),
            (("target_id",), "unknown-target"),
            (("dataset", "dataset_id"), "unregistered-dataset"),
        ):
            with self.subTest(path=path):
                payload = demo_config_data()
                target = payload
                for key in path[:-1]:
                    target = target[key]
                target[path[-1]] = value
                with self.assertRaises(ValidationError):
                    ExperimentDefinition.model_validate(payload)

    def test_empty_dataset_and_duplicate_task_ids_reject(self) -> None:
        empty_dataset = demo_config_data()
        empty_dataset["dataset"]["tasks"] = []
        duplicate_task_ids = demo_config_data()
        duplicate_task_ids["dataset"]["tasks"][2]["task_id"] = "gate-001"

        with self.assertRaises(ValidationError):
            ExperimentDefinition.model_validate(empty_dataset)
        with self.assertRaises(ValidationError):
            ExperimentDefinition.model_validate(duplicate_task_ids)

    def test_invalid_task_and_evaluation_roles_reject(self) -> None:
        invalid_task_role = demo_config_data()
        invalid_task_role["dataset"]["tasks"][0]["role"] = "optimizer"
        invalid_eval_role = demo_config_data()
        invalid_eval_role["evaluation"]["role"] = "optimizer"

        with self.assertRaises(ValidationError):
            ExperimentDefinition.model_validate(invalid_task_role)
        with self.assertRaises(ValidationError):
            ExperimentDefinition.model_validate(invalid_eval_role)

    def test_negative_and_overlarge_budgets_reject(self) -> None:
        invalid_payloads = []
        for key, value in (
            ("max_generations", -1),
            ("max_generations", 101),
            ("max_attempts", -1),
            ("max_attempts", 1_001),
            ("max_wall_seconds", -1),
            ("max_wall_seconds", 86_401),
            ("max_tokens", -1),
            ("max_tokens", 10_000_001),
        ):
            payload = demo_config_data()
            payload["budgets"][key] = value
            invalid_payloads.append(payload)

        for payload in invalid_payloads:
            with self.subTest(budgets=payload["budgets"]):
                with self.assertRaises(ValidationError):
                    ExperimentDefinition.model_validate(payload)

    def test_impossible_budget_role_and_ppc_configs_reject(self) -> None:
        insufficient_attempts = demo_config_data()
        insufficient_attempts["budgets"]["max_attempts"] = 2

        missing_role = demo_config_data()
        missing_role["evaluation"]["role"] = "train"
        missing_role["dataset"]["tasks"][0]["role"] = "gate"

        sealed_role = demo_config_data()
        sealed_role["evaluation"]["role"] = "sealed"

        underspecified_ppc = demo_config_data("ppc")
        underspecified_ppc["strategy_options"]["probe_count"] = 1
        insufficient_ppc_budget = demo_config_data("ppc")
        insufficient_ppc_budget["budgets"]["max_attempts"] = 6
        nearly_sufficient_ppc_budget = demo_config_data("ppc")
        nearly_sufficient_ppc_budget["budgets"]["max_attempts"] = 8
        sufficient_ppc_budget = demo_config_data("ppc")
        sufficient_ppc_budget["budgets"]["max_attempts"] = 9
        no_ppc_train_tasks = demo_config_data("ppc")
        no_ppc_train_tasks["dataset"]["tasks"][0]["role"] = "gate"

        for payload in (
            insufficient_attempts,
            missing_role,
            sealed_role,
            underspecified_ppc,
            insufficient_ppc_budget,
            nearly_sufficient_ppc_budget,
            no_ppc_train_tasks,
        ):
            with self.subTest(payload=payload):
                with self.assertRaises(ValidationError):
                    ExperimentDefinition.model_validate(payload)

        ExperimentDefinition.model_validate(sufficient_ppc_budget)

    def test_hill_climb_candidate_variants_are_reserved_in_attempt_budget(self) -> None:
        under_budget = demo_config_data()
        under_budget["strategy_options"]["max_candidate_variants"] = 2
        under_budget["budgets"]["max_attempts"] = 6
        with self.assertRaises(ValidationError):
            ExperimentDefinition.model_validate(under_budget)

        sufficient_budget = demo_config_data()
        sufficient_budget["strategy_options"]["max_candidate_variants"] = 2
        sufficient_budget["budgets"]["max_attempts"] = 7
        ExperimentDefinition.model_validate(sufficient_budget)

    def test_hill_climb_requires_train_feedback_fixture(self) -> None:
        payload = demo_config_data()
        payload["dataset"]["tasks"] = [
            task
            for task in payload["dataset"]["tasks"]
            if task["role"] != "train"
        ]
        with self.assertRaises(ValidationError):
            ExperimentDefinition.model_validate(payload)

    def test_unknown_or_unsafe_mutation_paths_reject(self) -> None:
        for path in ("target/source/app.py", "../target/prompts/agent.md"):
            payload = demo_config_data()
            payload["mutable_paths"] = [path]
            with self.subTest(path=path):
                with self.assertRaises(ValidationError):
                    ExperimentDefinition.model_validate(payload)

    def test_candidate_contract_rejects_protected_paths(self) -> None:
        candidate = {
            "candidate_id": "candidate-001",
            "tree_digest": "sha256:" + "a" * 64,
            "target_id": TargetId.APPROVED_CODING_AGENT.value,
            "changed_paths": ["target/prompts/agent.md"],
            "status": CandidateStatus.PROPOSED.value,
        }
        Candidate.model_validate(candidate)
        candidate["changed_paths"] = ["evaluator/score.py"]
        with self.assertRaises(ValidationError):
            Candidate.model_validate(candidate)


if __name__ == "__main__":
    unittest.main()

