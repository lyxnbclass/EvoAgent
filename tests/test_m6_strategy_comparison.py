from __future__ import annotations

import json
import os
import re
import unittest
from contextlib import redirect_stdout
from datetime import date
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import yaml
from frozen_bundle_support import patch_engine_bundle_factory, prepare_mock_source_bundle

from evoagent.cli import main as cli_main
from evoagent.core.budgets import UsageBucket, summarize_usage
from evoagent.core.config import (
    build_frozen_evaluation_contract,
    hash_inputs,
    load_config,
)
from evoagent.core.contracts import (
    AttemptStatus,
    CandidateStatus,
    EvaluationMode,
    EvaluationRole,
    ProviderRequestRecord,
)
from evoagent.core.engine import EvolutionEngine
from evoagent.evaluation.scorer_identity import build_evaluation_identity
from evoagent.runtime.provider import (
    ProviderFailureDiagnostic,
    ProviderResponseError,
    ProviderToolCall,
)
from evoagent.runtime.sandbox import (
    SandboxCallResult,
    SandboxSmokeReport,
)
from evoagent.storage.sqlite_store import SQLiteStore
from evoagent.worker import PersistentWorker

_ROOT = Path(__file__).resolve().parents[1]
_STRATEGY_CONFIGS = (
    ("hill_climb", _ROOT / "configs" / "m6-date-parse-hill-climb.yaml"),
    ("ppc", _ROOT / "configs" / "m6-date-parse-ppc.yaml"),
    (
        "ppc_regularization",
        _ROOT / "configs" / "m6-date-parse-ppc-regularization.yaml",
    ),
)
_SMOKE_CONFIG = _ROOT / "configs" / "m6-date-parse-hc-smoke.yaml"
_FIXED_IMAGE_ID = (
    "sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df"
)
_CORRECT_SOURCE = """from datetime import date
import re

def parse_date(value: str) -> str:
    if not isinstance(value, str) or re.fullmatch(r"\\d{4}-\\d{2}-\\d{2}", value) is None:
        raise ValueError
    return date.fromisoformat(value).isoformat()
"""
_TRAIN_ONLY_SOURCE = """def parse_date(value: str) -> str:
    return value
"""
_MOCK_IMAGE_ID = "sha256:" + "a" * 64


class MockCodingProvider:
    """Record provider calls locally; never opens a network connection."""

    def __init__(self, *, fail_on_request: int | None = None) -> None:
        self.requests: list[tuple[str, str]] = []
        self.fail_on_request = fail_on_request

    def validate_ready(self) -> None:
        return None

    def request_tool_call(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        timeout_seconds: float,
    ) -> ProviderToolCall:
        del timeout_seconds
        self.requests.append((system_prompt, user_prompt))
        if self.fail_on_request == len(self.requests):
            raise ProviderResponseError(
                "simulated provider response failure",
                diagnostic=ProviderFailureDiagnostic(
                    "http_error",
                    "provider_http_response",
                    429,
                ),
            )
        return ProviderToolCall(
            name="submit_code",
            arguments=json.dumps(
                {
                    "source": (
                        _TRAIN_ONLY_SOURCE
                        if len(self.requests) == 1
                        else _CORRECT_SOURCE
                    )
                }
            ),
        )


class MockCodingSandbox:
    """Deterministic scoring double; it never executes generated Python code."""

    def __init__(self, image_reference: str, image_id: str) -> None:
        self.image_reference = image_reference
        self.image_id = image_id

    def smoke(self) -> SandboxSmokeReport:
        return M6QueueWorkerStrategyTests._smoke_report(
            self.image_reference,
            self.image_id,
        )

    @staticmethod
    def run_callable(
        *,
        source: str,
        function_name: str,
        argument: object,
        image_digest: str,
        timeout_seconds: float,
        max_payload_bytes: int = 100_000,
    ) -> SandboxCallResult:
        del function_name, image_digest, timeout_seconds, max_payload_bytes
        if "re.fullmatch" not in source or not isinstance(argument, str):
            return SandboxCallResult(status="returned", value=argument)
        is_valid = re.fullmatch(r"\d{4}-\d{2}-\d{2}", argument) is not None
        if is_valid:
            try:
                is_valid = date.fromisoformat(argument).isoformat() == argument
            except ValueError:
                is_valid = False
        if not is_valid:
            return SandboxCallResult(status="raised", exception_type="ValueError")
        return SandboxCallResult(status="returned", value=argument)


class M6StrategyConfigTests(unittest.TestCase):
    def test_two_request_smoke_freezes_current_identity_and_keeps_comparison_budgets(self) -> None:
        config = load_config(_SMOKE_CONFIG)
        self.assertEqual(config.strategy_id.value, "hill_climb")
        self.assertEqual(
            config.evaluation.baseline_protocol.value,
            "model-generated-shared-context-v2",
        )
        self.assertEqual(config.budgets.max_attempts, 3)
        self.assertEqual(config.budgets.max_provider_requests, 2)
        self.assertEqual(config.budgets.max_tokens, 8192)
        self.assertEqual(
            config.evaluation.runtime.container_image_digest,
            _FIXED_IMAGE_ID,
        )
        for _strategy, path in _STRATEGY_CONFIGS:
            comparison = load_config(path)
            self.assertEqual(comparison.budgets.max_attempts, 5)
            self.assertEqual(comparison.budgets.max_provider_requests, 4)
            self.assertEqual(comparison.budgets.max_tokens, 10_240)

        with TemporaryDirectory(prefix="m6-smoke-identity-") as directory:
            database = Path(directory) / "smoke.sqlite3"
            with SQLiteStore(database) as store:
                experiment_id = EvolutionEngine(store).create_experiment(config)
                checkpoint = store.get_experiment(experiment_id)
            assert checkpoint.evaluation_identity is not None
            assert checkpoint.run_manifest is not None
            self.assertEqual(
                checkpoint.evaluation_identity.manifest_version,
                "evoagent-evaluation-identity-v4",
            )
            self.assertEqual(checkpoint.run_manifest.manifest_version, 5)

    def test_three_configs_share_frozen_real_evaluation_contract(self) -> None:
        configs = tuple(load_config(path) for _, path in _STRATEGY_CONFIGS)
        baseline = configs[0]
        score_keys: set[str] = set()
        manifest_hashes: set[str] = set()

        for config in configs:
            manifest_hash, score_key = hash_inputs(config)
            manifest_hashes.add(manifest_hash)
            score_keys.add(score_key)
            self.assertEqual(config.evaluation.mode, EvaluationMode.REAL)
            self.assertEqual(config.dataset, baseline.dataset)
            self.assertEqual(config.evaluation, baseline.evaluation)
            self.assertEqual(config.budgets, baseline.budgets)
            self.assertEqual(config.target_id, baseline.target_id)
            self.assertEqual(config.mutable_paths, baseline.mutable_paths)
            self.assertEqual(config.run_seed, baseline.run_seed)
            self.assertEqual(
                config.proposer_profile_id,
                baseline.proposer_profile_id,
            )
            self.assertEqual(config.budgets.max_attempts, 5)
            self.assertEqual(config.budgets.max_provider_requests, 4)
            self.assertEqual(config.budgets.max_tokens, 10_240)
            self.assertEqual(config.budgets.unknown_token_reserve, 1_024)
            self.assertEqual(config.evaluation.task_limits.max_tool_calls, 1)
            self.assertEqual(
                config.evaluation.baseline_protocol.value,
                "model-generated-shared-context-v2",
            )
            identity = build_evaluation_identity(config)
            frozen_contract = build_frozen_evaluation_contract(
                config,
                evaluation_identity=identity,
            )
            self.assertEqual(frozen_contract.contract_version, 4)
            self.assertIsNotNone(frozen_contract.evaluation_identity_digest)
            self.assertIsNone(frozen_contract.scorer_identity_digest)

        self.assertEqual(len(score_keys), 1)
        self.assertEqual(len(manifest_hashes), 3)
        self.assertEqual(
            tuple(config.strategy_id.value for config in configs),
            ("hill_climb", "ppc", "ppc"),
        )
        self.assertEqual(configs[0].strategy_options.max_candidate_variants, 3)
        self.assertEqual(configs[1].strategy_options.probe_count, 2)
        self.assertFalse(configs[1].strategy_options.regularization.enabled)
        self.assertEqual(configs[2].strategy_options.probe_count, 2)
        self.assertTrue(configs[2].strategy_options.regularization.enabled)

        original_smoke = load_config(_ROOT / "configs" / "m6-date-parse.yaml")
        self.assertEqual(original_smoke.budgets.max_attempts, 3)
        self.assertEqual(original_smoke.budgets.max_tokens, 8_192)
        self.assertEqual(original_smoke.strategy_options.max_candidate_variants, 1)


class M6QueueWorkerStrategyTests(unittest.TestCase):
    @staticmethod
    def _smoke_report(image_reference: str, image_id: str) -> SandboxSmokeReport:
        return SandboxSmokeReport(
            image_reference=image_reference,
            image_id=image_id,
            uid=65532,
            cap_eff="0000000000000000",
            no_new_privs=True,
            rootfs_read_only=True,
            tmpfs_writable=True,
            network_blocked=True,
            docker_socket_visible=False,
            memory_limit_bytes=134_217_728,
            pids_limit=16,
            cpu_cores=0.5,
        )

    def _queue_real(
        self,
        config_path: Path,
        database: Path,
        bundle_payload,
    ) -> tuple[str, str, str]:
        output = StringIO()
        config = load_config(config_path)
        image = config.evaluation.runtime.container_image
        configured_image_id = config.evaluation.runtime.container_image_digest
        assert image is not None
        image_id = configured_image_id or _MOCK_IMAGE_ID
        with (
            patch_engine_bundle_factory(bundle_payload),
            patch(
                "evoagent.cli.DockerSandbox.smoke",
                return_value=self._smoke_report(image, image_id),
            ),
            redirect_stdout(output),
        ):
            result = cli_main(
                [
                    "queue-real",
                    "--config",
                    str(config_path),
                    "--db",
                    str(database),
                    "--allow-real",
                ]
            )
        self.assertEqual(result, 0, output.getvalue())
        lines = output.getvalue().splitlines()
        experiment_id = next(
            line.split(": ", 1)[1]
            for line in lines
            if line.startswith("Experiment: ")
        )
        job_id = next(
            line.split(": ", 1)[1].split(" ", 1)[0]
            for line in lines
            if line.startswith("Job: ")
        )
        image_id = next(
            line.split(": ", 1)[1]
            for line in lines
            if line.startswith("Pinned container image: ")
        )
        return experiment_id, job_id, image_id

    @staticmethod
    def _provider_calls_by_role(
        provider_requests: tuple[ProviderRequestRecord, ...],
    ) -> dict[str, int]:
        result = {EvaluationRole.TRAIN.value: 0, EvaluationRole.GATE.value: 0}
        for request in provider_requests:
            result[request.role.value] += 1
        return result

    @staticmethod
    def _recorded_budget_accounting(
        provider_requests: tuple[ProviderRequestRecord, ...],
        role: EvaluationRole | None = None,
    ) -> tuple[int, int]:
        known_tokens = 0
        reserved_tokens = 0
        for request in provider_requests:
            if role is not None and request.role is not role:
                continue
            if request.input_tokens is None:
                reserved_tokens += request.input_token_reserve or 0
            else:
                known_tokens += request.input_tokens
            if request.output_tokens is None:
                reserved_tokens += request.output_token_limit or 0
            else:
                known_tokens += request.output_tokens
        return known_tokens, reserved_tokens

    @staticmethod
    def _bucket_report(bucket: UsageBucket) -> dict[str, int | None]:
        return {
            "attempts": bucket.attempts,
            "input_tokens": bucket.input_tokens,
            "output_tokens": bucket.output_tokens,
            "known_tokens_for_budget": bucket.known_tokens_for_budget,
            "reserved_tokens": bucket.reserved_tokens,
            "tokens_used_for_budget": (
                bucket.known_tokens_for_budget + bucket.reserved_tokens
            ),
        }

    def test_queue_real_worker_reports_all_three_strategy_budgets(self) -> None:
        expected = {
            "m6-date-parse-hill-climb-comparison": (1, 4, 1, 3),
            "m6-date-parse-ppc-comparison": (3, 2, 3, 1),
            "m6-date-parse-ppc-regularization-comparison": (3, 2, 3, 1),
        }
        reports: dict[str, dict[str, object]] = {}

        with TemporaryDirectory(prefix="m6-three-way-") as directory:
            database = Path(directory) / "comparison.sqlite3"
            _source_root, bundle_payload = prepare_mock_source_bundle(directory, database)
            queued: list[tuple[str, str]] = []
            image_ids: set[str] = set()
            for _strategy, config_path in _STRATEGY_CONFIGS:
                experiment_id, job_id, image_id = self._queue_real(
                    config_path,
                    database,
                    bundle_payload,
                )
                queued.append((experiment_id, job_id))
                image_ids.add(image_id)

            self.assertEqual(len(image_ids), 1)
            store = SQLiteStore(database)
            worker = PersistentWorker(
                store,
                worker_id="m6-three-way-mock-worker",
                allow_real=True,
            )
            try:
                with TemporaryDirectory(prefix="m6-three-way-candidates-") as candidate_root:
                    with patch.dict(
                        os.environ,
                        {"EVOAGENT_TEST_CANDIDATE_ROOT": candidate_root},
                    ):
                        claimed = {worker.poll_once() for _ in queued}
                self.assertEqual(claimed, {job_id for _, job_id in queued})

                for experiment_id, job_id in queued:
                    checkpoint = store.get_experiment(experiment_id)
                    job = store.get_job(job_id)
                    attempts = store.list_attempts(experiment_id)
                    train_attempts = sum(
                        item.role is EvaluationRole.TRAIN for item in attempts
                    )
                    gate_attempts = sum(
                        item.role is EvaluationRole.GATE for item in attempts
                    )
                    train_expected, gate_expected, train_requests, gate_requests = expected[
                        checkpoint.config.name
                    ]
                    provider_requests = store.list_provider_requests(experiment_id)
                    usage = summarize_usage(
                        attempts,
                        checkpoint.config,
                        provider_requests,
                    )
                    calls_by_role = self._provider_calls_by_role(provider_requests)
                    train_known, train_reserved = self._recorded_budget_accounting(
                        provider_requests,
                        EvaluationRole.TRAIN,
                    )
                    gate_known, gate_reserved = self._recorded_budget_accounting(
                        provider_requests,
                        EvaluationRole.GATE,
                    )

                    self.assertEqual(job.status.value, "completed")
                    self.assertEqual(checkpoint.state.value, "completed")
                    self.assertEqual(len(attempts), 5)
                    self.assertTrue(
                        all(item.status is AttemptStatus.COMPLETED for item in attempts)
                    )
                    self.assertEqual(
                        (train_attempts, gate_attempts),
                        (train_expected, gate_expected),
                    )
                    self.assertEqual(
                        calls_by_role,
                        {"train": train_requests, "gate": gate_requests},
                    )
                    self.assertEqual(
                        sum(item.role is EvaluationRole.TRAIN for item in provider_requests),
                        train_requests,
                    )
                    self.assertEqual(
                        sum(item.role is EvaluationRole.GATE for item in provider_requests),
                        gate_requests,
                    )
                    self.assertLessEqual(len(provider_requests), 4)
                    self.assertEqual(len(provider_requests), 4)
                    self.assertEqual(usage.provider_requests, 4)
                    self.assertEqual(
                        usage.tokens_used_for_budget,
                        train_known + train_reserved + gate_known + gate_reserved,
                    )
                    self.assertLessEqual(
                        usage.tokens_used_for_budget,
                        checkpoint.config.budgets.max_tokens,
                    )
                    self.assertEqual(usage.search.reserved_tokens, train_reserved)
                    self.assertEqual(
                        usage.final_evaluation.reserved_tokens,
                        gate_reserved,
                    )
                    self.assertEqual(usage.search.known_tokens_for_budget, train_known)
                    self.assertEqual(
                        usage.final_evaluation.known_tokens_for_budget,
                        gate_known,
                    )
                    self.assertTrue(
                        all(
                            (
                                (
                                    result.input_tokens is None
                                    and result.output_tokens is None
                                )
                                or (
                                    result.input_tokens == 120
                                    and result.output_tokens == 80
                                )
                            )
                            and result.cost_usd is None
                            for item in attempts
                            for result in item.task_results
                        )
                    )
                    generation_one = [
                        item
                        for item in store.list_candidates(experiment_id)
                        if item.version.generation == 1
                    ]
                    accepted_candidates = [
                        item
                        for item in generation_one
                        if item.version.status is CandidateStatus.ACCEPTED
                    ]
                    generation_outcomes = [
                        (item.version.status.value, item.version.score)
                        for item in generation_one
                    ]
                    self.assertEqual(
                        len(accepted_candidates),
                        1,
                        f"{checkpoint.config.name}: generation-one outcomes="
                        f"{generation_outcomes}",
                    )
                    reports[checkpoint.config.name] = {
                        "attempts": {"train": train_attempts, "gate": gate_attempts},
                        "mock_provider_requests": calls_by_role,
                        "token_budget": {
                            "train": self._bucket_report(usage.search),
                            "gate": self._bucket_report(usage.final_evaluation),
                            "total": usage.tokens_used_for_budget,
                        },
                    }

                self.assertEqual(
                    sum(
                        len(store.list_provider_requests(experiment_id))
                        for experiment_id, _ in queued
                    ),
                    12,
                )
                print("M6 strategy queue/worker accounting: " + json.dumps(reports, sort_keys=True))
            finally:
                store.close()

    def test_regularization_rejection_skips_composed_gate_request(self) -> None:
        source_path = dict(_STRATEGY_CONFIGS)["ppc_regularization"]
        payload = load_config(source_path).model_dump(mode="json")
        payload["name"] = "m6-date-parse-ppc-regularization-filter-test"
        payload["strategy_options"]["regularization"]["max_changed_lines"] = 1

        with TemporaryDirectory(prefix="m6-filter-") as directory:
            root = Path(directory)
            config_path = root / "ppc-regularized-tight-filter.yaml"
            config_path.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")
            database = root / "filter.sqlite3"
            _source_root, bundle_payload = prepare_mock_source_bundle(root, database)
            experiment_id, job_id, _image_id = self._queue_real(
                config_path,
                database,
                bundle_payload,
            )
            store = SQLiteStore(database)
            try:
                worker = PersistentWorker(
                    store,
                    worker_id="m6-filter-mock-worker",
                    allow_real=True,
                )
                with TemporaryDirectory(prefix="m6-filter-candidates-") as candidate_root:
                    with patch.dict(
                        os.environ,
                        {"EVOAGENT_TEST_CANDIDATE_ROOT": candidate_root},
                    ):
                        self.assertEqual(worker.poll_once(), job_id)

                checkpoint = store.get_experiment(experiment_id)
                attempts = store.list_attempts(experiment_id)
                candidates = [
                    item
                    for item in store.list_candidates(experiment_id)
                    if item.version.generation == 1
                ]
                rejected = [
                    item
                    for item in candidates
                    if item.version.status is CandidateStatus.INVALID
                ]
                provider_requests = store.list_provider_requests(experiment_id)
                usage = summarize_usage(attempts, checkpoint.config, provider_requests)

                self.assertEqual(store.get_job(job_id).status.value, "completed")
                self.assertEqual(checkpoint.state.value, "completed")
                self.assertEqual(len(attempts), 4)
                self.assertEqual(
                    sum(item.role is EvaluationRole.TRAIN for item in attempts),
                    3,
                )
                self.assertEqual(
                    sum(item.role is EvaluationRole.GATE for item in attempts),
                    1,
                )
                self.assertEqual(len(provider_requests), 3)
                self.assertEqual(usage.provider_requests, 3)
                self.assertEqual(
                    [item.role for item in provider_requests],
                    [EvaluationRole.TRAIN] * 3,
                )
                self.assertTrue(rejected)
                self.assertTrue(
                    all(
                        "max_changed_lines exceeded" in (item.decision_reason or "")
                        for item in rejected
                    )
                )
                known_tokens, reserved_tokens = self._recorded_budget_accounting(
                    provider_requests
                )
                self.assertEqual(
                    usage.tokens_used_for_budget,
                    known_tokens + reserved_tokens,
                )
                self.assertEqual(usage.search.known_tokens_for_budget, known_tokens)
                self.assertEqual(usage.search.reserved_tokens, reserved_tokens)
                self.assertLessEqual(
                    usage.tokens_used_for_budget,
                    checkpoint.config.budgets.max_tokens,
                )
                self.assertEqual(
                    self._provider_calls_by_role(provider_requests),
                    {"train": 3, "gate": 0},
                )
                self.assertTrue(
                    all(
                        store.certification_for_candidate(
                            experiment_id,
                            item.version.candidate_id,
                            EvaluationRole.GATE,
                        )
                        is None
                        for item in rejected
                    )
                )
                print(
                    "M6 regularization filter accounting: "
                    + json.dumps(
                        {
                            "train_attempts": 3,
                            "gate_attempts": 1,
                            "mock_provider_requests": {"train": 3, "gate": 0},
                            "tokens_reserved": usage.tokens_used_for_budget,
                            "rejected_candidates": len(rejected),
                        },
                        sort_keys=True,
                    )
                )
            finally:
                store.close()

    def test_provider_failure_is_not_retried_by_worker(self) -> None:
        config_path = dict(_STRATEGY_CONFIGS)["hill_climb"]

        with TemporaryDirectory(prefix="m6-failure-") as directory:
            database = Path(directory) / "failure.sqlite3"
            _source_root, bundle_payload = prepare_mock_source_bundle(directory, database)
            experiment_id, job_id, _image_id = self._queue_real(
                config_path,
                database,
                bundle_payload,
            )

            store = SQLiteStore(database)
            try:
                worker = PersistentWorker(
                    store,
                    worker_id="m6-failure-mock-worker",
                    allow_real=True,
                )
                with TemporaryDirectory(prefix="m6-failure-candidates-") as candidate_root:
                    with patch.dict(
                        os.environ,
                        {
                            "EVOAGENT_TEST_MOCK_FAIL_AT": "2",
                            "EVOAGENT_TEST_CANDIDATE_ROOT": candidate_root,
                        },
                    ):
                        self.assertEqual(worker.poll_once(), job_id)

                attempts = store.list_attempts(experiment_id)
                checkpoint = store.get_experiment(experiment_id)
                provider_requests = store.list_provider_requests(experiment_id)
                usage = summarize_usage(attempts, checkpoint.config, provider_requests)
                self.assertEqual(store.get_job(job_id).status.value, "failed")
                self.assertEqual(checkpoint.state.value, "failed")
                self.assertEqual(len(attempts), 3)
                self.assertEqual(
                    tuple(item.status for item in attempts),
                    (
                        AttemptStatus.COMPLETED,
                        AttemptStatus.COMPLETED,
                        AttemptStatus.FAILED,
                    ),
                )
                self.assertEqual(len(provider_requests), 2)
                self.assertEqual(
                    [item.role for item in provider_requests],
                    [EvaluationRole.TRAIN, EvaluationRole.GATE],
                )
                self.assertEqual(usage.provider_requests, 2)
                known_tokens, reserved_tokens = self._recorded_budget_accounting(
                    provider_requests
                )
                self.assertEqual(
                    usage.tokens_used_for_budget,
                    known_tokens + reserved_tokens,
                )
                self.assertEqual(usage.search.known_tokens_for_budget, known_tokens)
                self.assertEqual(usage.final_evaluation.reserved_tokens, reserved_tokens)
                self.assertLessEqual(
                    usage.tokens_used_for_budget,
                    checkpoint.config.budgets.max_tokens,
                )
                self.assertEqual(
                    self._provider_calls_by_role(provider_requests),
                    {"train": 1, "gate": 1},
                )
                self.assertIn("http_status=429", checkpoint.last_error or "")
            finally:
                store.close()


if __name__ == "__main__":
    unittest.main()
