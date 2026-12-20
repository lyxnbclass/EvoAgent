from __future__ import annotations

import hashlib
import tempfile
import unittest
from pathlib import Path

from pydantic import ValidationError

from evoagent.core.config import build_frozen_evaluation_contract, load_config
from evoagent.core.contracts import EvaluationIdentityManifest, ScorerIdentity
from evoagent.core.hashing import canonical_sha256, score_comparability_key
from evoagent.evaluation.coding_tasks import frozen_public_task_contexts
from evoagent.evaluation.scorer_identity import (
    EVALUATION_SOURCE_FILES,
    EVALUATION_SOURCE_FILES_V2,
    SCORER_SOURCE_FILES,
    EvaluationIdentityMismatchError,
    _evaluation_config_digest,
    _source_file_identities,
    build_evaluation_identity,
    build_scorer_identity,
    verify_current_evaluation_identity,
    verify_evaluation_identity_binding,
)


class ScorerIdentityTests(unittest.TestCase):
    def setUp(self) -> None:
        config_path = Path(__file__).resolve().parents[1] / "configs" / "m6-date-parse.yaml"
        self.config = load_config(config_path)

    def test_manifest_hashes_working_tree_bytes_not_git_head(self) -> None:
        identity = build_scorer_identity(self.config)
        repository = Path(__file__).resolve().parents[1]
        entries = {entry.path: entry for entry in identity.files}
        self.assertEqual(tuple(entries), tuple(sorted(SCORER_SOURCE_FILES)))
        for relative_path, entry in entries.items():
            content = (repository / relative_path).read_bytes()
            self.assertEqual(entry.byte_length, len(content))
            self.assertEqual(
                entry.source_digest,
                f"sha256:{hashlib.sha256(content).hexdigest()}",
            )

        with tempfile.TemporaryDirectory() as first_directory:
            first_root = Path(first_directory)
            with tempfile.TemporaryDirectory() as second_directory:
                second_root = Path(second_directory)
                for relative_path in SCORER_SOURCE_FILES:
                    for root in (first_root, second_root):
                        path = root / relative_path
                        path.parent.mkdir(parents=True, exist_ok=True)
                        path.write_bytes(f"uncommitted:{relative_path}".encode())
                changed_path = second_root / SCORER_SOURCE_FILES[0]
                changed_path.write_bytes(b"different uncommitted source bytes")
                first_identity = build_scorer_identity(self.config, source_root=first_root)
                second_identity = build_scorer_identity(self.config, source_root=second_root)
        self.assertNotEqual(first_identity.digest, second_identity.digest)

    def test_scoring_configuration_is_in_identity(self) -> None:
        payload = self.config.model_dump(mode="python")
        evaluation = payload["evaluation"]
        assert isinstance(evaluation, dict)
        limits = evaluation["task_limits"]
        assert isinstance(limits, dict)
        limits["max_wall_seconds"] += 1
        changed_config = type(self.config).model_validate(payload)
        self.assertNotEqual(
            build_scorer_identity(self.config).digest,
            build_scorer_identity(changed_config).digest,
        )

        self.assertNotEqual(
            score_comparability_key(build_frozen_evaluation_contract(self.config)),
            score_comparability_key(build_frozen_evaluation_contract(changed_config)),
        )

    def test_legacy_v1_comparison_contract_does_not_gain_a_scorer_digest(self) -> None:
        payload = self.config.model_dump(mode="python")
        evaluation = payload["evaluation"]
        assert isinstance(evaluation, dict)
        evaluation["baseline_protocol"] = "model-generated-train-once-v1"
        legacy_config = type(self.config).model_validate(payload)
        contract = build_frozen_evaluation_contract(legacy_config)
        self.assertEqual(contract.contract_version, 2)
        self.assertIsNone(contract.scorer_identity_digest)
        self.assertNotIn("scorer_identity_digest", contract.model_dump(mode="json"))

    def test_scorer_identity_rejects_a_manifest_digest_mismatch(self) -> None:
        identity = build_scorer_identity(self.config)
        payload = identity.model_dump(mode="python")
        payload["digest"] = "sha256:" + "0" * 64
        with self.assertRaises(ValidationError):
            ScorerIdentity.model_validate(payload)

    def test_evaluation_identity_covers_certification_chain_source_bytes(self) -> None:
        required = {
            "evoagent/core/budgets.py",
            "evoagent/core/engine_contracts.py",
            "evoagent/evaluation/scorer_identity.py",
            "evoagent/evaluation/receipts.py",
            "evoagent/core/hashing.py",
            "evoagent/storage/sqlite_store.py",
            "evoagent/storage/model_artifacts.py",
            "evoagent/evaluation/offline_replay.py",
            "evoagent/evaluation/splits.py",
        }
        self.assertTrue(required.issubset(EVALUATION_SOURCE_FILES))
        self.assertEqual(EVALUATION_SOURCE_FILES, tuple(sorted(EVALUATION_SOURCE_FILES)))
        repository = Path(__file__).resolve().parents[1]
        baseline = build_evaluation_identity(self.config)
        baseline_files = {item.path: item for item in baseline.files}
        self.assertEqual(tuple(baseline_files), EVALUATION_SOURCE_FILES)
        self.assertEqual(baseline.manifest_version, "evoagent-evaluation-identity-v3")

        for relative_path in sorted(required):
            with self.subTest(path=relative_path), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                for source_path in EVALUATION_SOURCE_FILES:
                    destination = root / source_path
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    destination.write_bytes((repository / source_path).read_bytes())
                target = root / relative_path
                target.write_bytes(target.read_bytes() + b"\n# isolated mutation\n")
                mutated = build_evaluation_identity(self.config, source_root=root)
                mutated_files = {item.path: item for item in mutated.files}
                self.assertNotEqual(mutated.digest, baseline.digest)
                self.assertNotEqual(
                    mutated_files[relative_path].source_digest,
                    baseline_files[relative_path].source_digest,
                )
                with self.assertRaises(EvaluationIdentityMismatchError):
                    verify_current_evaluation_identity(
                        self.config,
                        baseline,
                        phase="isolated_source_mutation_test",
                        source_root=root,
                    )

    def test_historical_evaluation_identity_v2_remains_readable_but_is_not_reused(self) -> None:
        repository = Path(__file__).resolve().parents[1]
        task_ids = tuple(task.task_id for task in self.config.dataset.tasks)
        contexts = frozen_public_task_contexts(
            task_ids,
            self.config.evaluation.baseline_protocol,
        )
        context_payload = [item.model_dump(mode="json") for item in contexts]
        context_digest = canonical_sha256(context_payload)
        evaluation_config_digest = _evaluation_config_digest(
            self.config,
            context_digest,
            "evoagent-evaluation-identity-v2",
        )
        files = _source_file_identities(repository, EVALUATION_SOURCE_FILES_V2)
        body = {
            "manifest_version": "evoagent-evaluation-identity-v2",
            "files": [item.model_dump(mode="json") for item in files],
            "evaluation_config_digest": evaluation_config_digest,
            "public_context_digest": context_digest,
            "public_task_contexts": context_payload,
        }
        legacy_identity = EvaluationIdentityManifest(
            manifest_version="evoagent-evaluation-identity-v2",
            files=files,
            evaluation_config_digest=evaluation_config_digest,
            public_context_digest=context_digest,
            public_task_contexts=contexts,
            digest=canonical_sha256(body),
        )

        verify_evaluation_identity_binding(self.config, legacy_identity)
        self.assertEqual(
            tuple(item.path for item in legacy_identity.files),
            EVALUATION_SOURCE_FILES_V2,
        )
        with self.assertRaises(EvaluationIdentityMismatchError):
            verify_current_evaluation_identity(
                self.config,
                legacy_identity,
                phase="historical_identity_v2_is_read_only",
            )

    def test_evaluation_identity_freezes_only_recoverable_public_context(self) -> None:
        identity = build_evaluation_identity(self.config)
        self.assertEqual(len(identity.public_task_contexts), 1)
        context = identity.public_task_contexts[0]
        self.assertIn("parse_date(value: str) -> str", context.statement)
        self.assertEqual(context.function_signature, "def parse_date(value: str) -> str")
        self.assertEqual(len(context.examples), 2)
        serialized = identity.model_dump_json()
        for hidden_case in ("1900-02-29", "2100-02-29", "20240101", "2024-2-09"):
            self.assertNotIn(hidden_case, serialized)
        self.assertNotIn('"expected_exception"', serialized)

        payload = identity.model_dump(mode="python")
        payload["digest"] = "sha256:" + "0" * 64
        with self.assertRaises(ValidationError):
            type(identity).model_validate(payload)


if __name__ == "__main__":
    unittest.main()
