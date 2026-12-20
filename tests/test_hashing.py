from __future__ import annotations

import unittest

from pydantic import ValidationError

from evoagent.core.config import (
    build_frozen_evaluation_contract,
    build_run_manifest,
)
from evoagent.core.contracts import (
    BaselineProtocol,
    ExperimentDefinition,
    FrozenEvaluationContract,
)
from evoagent.core.hashing import (
    canonical_json_v1,
    canonical_sha256,
    run_manifest_hash,
    score_comparability_key,
)
from evoagent.fixtures import demo_config_data, demo_experiment


class CanonicalHashTests(unittest.TestCase):
    def test_object_key_order_does_not_change_hash(self) -> None:
        self.assertEqual(
            canonical_sha256({"alpha": 1, "beta": {"x": 2, "y": 3}}),
            canonical_sha256({"beta": {"y": 3, "x": 2}, "alpha": 1}),
        )

    def test_unicode_and_integral_float_normalization_are_stable(self) -> None:
        self.assertEqual(canonical_sha256({"name": "é"}), canonical_sha256({"name": "e\u0301"}))
        self.assertEqual(canonical_sha256({"value": 1}), canonical_sha256({"value": 1.0}))
        self.assertIn("evoagent.canonical-json.v1", canonical_json_v1({"value": 1}))

    def test_non_finite_numbers_and_normalized_key_collisions_reject(self) -> None:
        with self.assertRaises(ValueError):
            canonical_sha256({"not_a_number": float("nan")})
        with self.assertRaises(ValueError):
            canonical_sha256({"é": 1, "e\u0301": 2})

    def test_strategy_changes_manifest_but_not_evaluation_comparability(self) -> None:
        hill_climb = demo_experiment()
        ppc = ExperimentDefinition.model_validate(demo_config_data("ppc"))
        hill_manifest = build_run_manifest(hill_climb)
        ppc_manifest = build_run_manifest(ppc)

        self.assertEqual(
            score_comparability_key(hill_manifest.evaluation_contract),
            score_comparability_key(ppc_manifest.evaluation_contract),
        )
        self.assertNotEqual(run_manifest_hash(hill_manifest), run_manifest_hash(ppc_manifest))

        changed_budget = demo_config_data()
        changed_budget["budgets"]["max_tokens"] += 1
        budget_manifest = build_run_manifest(ExperimentDefinition.model_validate(changed_budget))
        self.assertEqual(
            score_comparability_key(hill_manifest.evaluation_contract),
            score_comparability_key(budget_manifest.evaluation_contract),
        )
        self.assertNotEqual(run_manifest_hash(hill_manifest), run_manifest_hash(budget_manifest))

    def test_evaluation_changes_change_comparison_key(self) -> None:
        config_data = demo_config_data()
        baseline = ExperimentDefinition.model_validate(config_data)
        changed_task = demo_config_data()
        changed_task["dataset"]["tasks"][1]["input_digest"] = "sha256:" + "a" * 64
        changed_seed = demo_config_data()
        changed_seed["evaluation"]["evaluation_seed"] += 1

        base_key = score_comparability_key(build_frozen_evaluation_contract(baseline))
        self.assertNotEqual(
            base_key,
            score_comparability_key(
                build_frozen_evaluation_contract(ExperimentDefinition.model_validate(changed_task))
            ),
        )
        self.assertNotEqual(
            base_key,
            score_comparability_key(
                build_frozen_evaluation_contract(ExperimentDefinition.model_validate(changed_seed))
            ),
        )

    def test_reference_and_model_baseline_protocols_are_not_score_comparable(self) -> None:
        reference = build_frozen_evaluation_contract(demo_experiment())
        model_baseline = FrozenEvaluationContract.model_validate(
            {
                **reference.model_dump(mode="json"),
                "baseline_protocol": BaselineProtocol.MODEL_GENERATED_TRAIN_ONCE.value,
            }
        )

        self.assertEqual(reference.contract_version, 2)
        self.assertEqual(model_baseline.contract_version, 2)
        self.assertEqual(reference.baseline_protocol, BaselineProtocol.REFERENCE)
        self.assertEqual(
            model_baseline.baseline_protocol,
            BaselineProtocol.MODEL_GENERATED_TRAIN_ONCE,
        )
        self.assertNotEqual(
            score_comparability_key(reference),
            score_comparability_key(model_baseline),
        )

    def test_comparison_contract_rejects_ephemeral_metadata(self) -> None:
        contract = build_frozen_evaluation_contract(demo_experiment())
        payload = contract.model_dump(mode="json")
        payload["run_id"] = "run-ephemeral"
        payload["experiment_id"] = "experiment-ephemeral"
        payload["candidate_hash"] = "sha256:" + "b" * 64
        payload["created_at"] = "2026-11-12T00:00:00Z"

        with self.assertRaises(ValidationError):
            FrozenEvaluationContract.model_validate(payload)
        self.assertEqual(
            score_comparability_key(contract),
            score_comparability_key(build_frozen_evaluation_contract(demo_experiment())),
        )


if __name__ == "__main__":
    unittest.main()

