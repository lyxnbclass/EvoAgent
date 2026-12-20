from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from uuid import UUID

from fastapi.testclient import TestClient

from evoagent.api.app import create_app
from evoagent.cli import main as cli_main
from evoagent.core.budgets import summarize_usage
from evoagent.core.config import build_run_manifest, load_config
from evoagent.core.contracts import (
    BaselineProtocol,
    CandidateStatus,
    EvaluationIdentityManifest,
    EvaluationMode,
    EvaluationRole,
    ExperimentDefinition,
    ProviderRequestStatus,
    TaskOutcome,
)
from evoagent.core.engine import (
    AttemptBudgetExceeded,
    EvolutionEngine,
    RealModeDisabledError,
    SimulatedInterruption,
)
from evoagent.core.engine_contracts import (
    CandidateFile,
    CandidateProposal,
    CandidateVersion,
    FixtureBehavior,
    StrategyContext,
)
from evoagent.core.hashing import (
    canonical_sha256,
    run_manifest_hash,
    score_comparability_key,
)
from evoagent.evaluation.coding_benchmark import (
    CodingBenchmarkEvaluator,
    _solution_from_tool_call,
    _validate_python_source,
)
from evoagent.evaluation.coding_tasks import coding_benchmark_dataset
from evoagent.evaluation.fake import EvaluationExecutionError
from evoagent.evaluation.offline_replay import replay_receipt
from evoagent.evaluation.scorer_identity import (
    EvaluationIdentityMismatchError,
    verify_current_evaluation_identity,
)
from evoagent.evaluation.scoring import score_coding_task_source
from evoagent.fixtures import demo_config_data
from evoagent.runtime.provider import (
    OpenAICompatibleProvider,
    ProviderCredentialError,
    ProviderFailureDiagnostic,
    ProviderResponseError,
    ProviderToolCall,
    SimulatedCodingProvider,
    provider_input_token_reserve,
)
from evoagent.runtime.sandbox import (
    DockerSandbox,
    DockerUnavailableError,
    SandboxCallResult,
    SandboxError,
    SandboxLimits,
    SandboxSmokeReport,
    _docker_environment,
)
from evoagent.storage.candidate_git import (
    CandidateGitStore,
    _git_environment,
)
from evoagent.storage.model_artifacts import (
    ModelOutputArtifactError,
    ModelOutputArtifactIntegrityError,
    ModelOutputArtifactPersistenceError,
    ModelOutputArtifactRef,
    ModelOutputArtifactStore,
)
from evoagent.storage.sqlite_store import (
    EvaluationIdentityIntegrityError,
    ExperimentCheckpoint,
    ProviderTokenBudgetExceeded,
    SQLiteStore,
    StoredJob,
    StoreIntegrityError,
)
from evoagent.strategies.hill_climb import HillClimbStrategy
from evoagent.worker import PersistentWorker

_IMAGE_ID = "sha256:" + "a" * 64
_PINNED_M6_IMAGE_ID = (
    "sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df"
)
_SECRET = "sk-local-test-secret-must-never-persist"
_CORRECT_SOURCE = """from datetime import date
import re

def parse_date(value: str) -> str:
    if not isinstance(value, str) or re.fullmatch(r"\\d{4}-\\d{2}-\\d{2}", value) is None:
        raise ValueError
    return date.fromisoformat(value).isoformat()
"""


class DeterministicSandboxStub:
    """Protocol fake: it never executes model-produced source on the host."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, object]] = []
        self.smoke_calls = 0

    def smoke(self) -> SandboxSmokeReport:
        self.smoke_calls += 1
        return _smoke_report()

    def run_callable(
        self,
        *,
        source: str,
        function_name: str,
        argument: object,
        image_digest: str,
        timeout_seconds: float,
        max_payload_bytes: int = 100_000,
    ) -> SandboxCallResult:
        del function_name, image_digest, timeout_seconds, max_payload_bytes
        self.calls.append((source, argument))
        return SandboxCallResult(status="returned", value=argument)


def _smoke_report() -> SandboxSmokeReport:
    return SandboxSmokeReport(
        image_reference="python:3.12-slim-bookworm",
        image_id=_IMAGE_ID,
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


class _WrongImageSandbox(DeterministicSandboxStub):
    def smoke(self) -> SandboxSmokeReport:
        self.smoke_calls += 1
        return _smoke_report().model_copy(update={"image_id": "sha256:" + "b" * 64})


def _real_config() -> ExperimentDefinition:
    payload = demo_config_data()
    payload["name"] = "m6-date-parse-offline-test"
    payload["dataset"] = coding_benchmark_dataset().model_dump(mode="json")
    payload["budgets"] = {
        "max_generations": 1,
        "max_attempts": 3,
        "max_provider_requests": 2,
        "max_wall_seconds": 120,
        "max_tokens": 8192,
        "unknown_token_policy": "reserve",
        "unknown_token_reserve": 1024,
    }
    evaluation = payload["evaluation"]
    assert isinstance(evaluation, dict)
    evaluation["mode"] = EvaluationMode.REAL.value
    evaluation["baseline_protocol"] = "model-generated-shared-context-v2"
    evaluation["task_limits"] = {
        "max_wall_seconds": 30,
        "max_tool_calls": 1,
        "max_output_bytes": 100_000,
    }
    evaluation["model"] = {
        "profile_id": "openai-compatible-test-profile",
        "model_id": "test-coder-v1",
        "provider_id": "openai-compatible",
        "provider_endpoint": "https://provider.example.invalid/v1/chat/completions",
        "request_timeout_seconds": 2,
        "settings": {"temperature": 0.0, "top_p": 1.0, "max_output_tokens": 512},
    }
    evaluation["runtime"] = {
        "runtime_id": "docker-python",
        "runtime_version": "python-3.12",
        "container_image": "python:3.12-slim-bookworm",
        "container_image_digest": _IMAGE_ID,
    }
    evaluation["evaluator"] = {
        "evaluator_id": "evoagent-date-parse",
        "evaluator_version": "date-parse-v1",
        "metric_id": "task-pass-rate",
        "metric_version": "1",
    }
    return ExperimentDefinition.model_validate(payload)


def _legacy_real_config() -> ExperimentDefinition:
    payload = _real_config().model_dump(mode="json")
    evaluation = payload["evaluation"]
    assert isinstance(evaluation, dict)
    evaluation["baseline_protocol"] = BaselineProtocol.MODEL_GENERATED_TRAIN_ONCE.value
    return ExperimentDefinition.model_validate(payload)


def _enqueue(store: SQLiteStore, experiment_id: str):
    return store.enqueue_job(
        experiment_id,
        operation="run",
        idempotency_key=f"test-real-{experiment_id}",
        request_fingerprint=canonical_sha256({"operation": "run", "experiment_id": experiment_id}),
    )[0]


def _run_test_worker_inline(
    worker: PersistentWorker,
    job: StoredJob,
    _checkpoint: ExperimentCheckpoint,
    _bundle_path: Path,
) -> str:
    """Exercise Worker state transitions with injected fakes, outside bundle-loader tests."""
    worker.store.reconcile_expired_jobs(experiment_id=job.experiment_id)
    worker.store.heartbeat_worker(worker.worker_id, os.getpid(), status="idle")
    claimed = worker.store.claim_next_job(
        worker.worker_id,
        process_id=os.getpid(),
        lease_seconds=worker.lease_seconds,
        job_id=job.job_id,
    )
    if claimed is not None:
        worker._execute(claimed)
    return job.job_id


class RealProviderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.profile = _real_config().evaluation.model
        self.provider = OpenAICompatibleProvider(self.profile)

    def test_provider_reads_key_only_when_calling_and_keeps_usage_nullable(self) -> None:
        response = {
            "choices": [
                {
                    "message": {
                        "tool_calls": [
                            {
                                "function": {
                                    "name": "submit_code",
                                    "arguments": json.dumps({"source": _CORRECT_SOURCE}),
                                }
                            }
                        ]
                    }
                }
            ]
        }

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return None

            @staticmethod
            def read(_limit: int) -> bytes:
                return json.dumps(response).encode()

        system_prompt = "Use the fixed submit_code tool."
        user_prompt = "Implement the public task."
        with patch.dict(os.environ, {"EVOAGENT_PROVIDER_API_KEY": _SECRET}):
            with patch(
                "evoagent.runtime.provider._open_without_redirects",
                return_value=FakeResponse(),
            ) as request:
                call = self.provider.request_tool_call(
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    timeout_seconds=1,
                )
        outgoing = request.call_args.args[0]
        self.assertEqual(outgoing.get_header("Authorization"), f"Bearer {_SECRET}")
        payload = json.loads(outgoing.data.decode("utf-8"))
        self.assertEqual(
            len(outgoing.data),
            provider_input_token_reserve(self.profile, system_prompt, user_prompt),
        )
        self.assertEqual(payload["max_completion_tokens"], 512)
        self.assertNotIn("max_tokens", payload)
        self.assertNotIn("thinking", payload)
        self.assertEqual(call.name, "submit_code")
        self.assertIsNone(call.input_tokens)
        self.assertIsNone(call.output_tokens)
        self.assertNotIn(_SECRET, repr(self.provider))

    def test_invalid_usage_counters_remain_unknown(self) -> None:
        response = {
            "choices": [
                {
                    "message": {
                        "tool_calls": [
                            {
                                "function": {
                                    "name": "submit_code",
                                    "arguments": json.dumps({"source": _CORRECT_SOURCE}),
                                }
                            }
                        ]
                    }
                }
            ],
            "usage": {"prompt_tokens": -1, "completion_tokens": "512"},
        }

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return None

            @staticmethod
            def read(_limit: int) -> bytes:
                return json.dumps(response).encode()

        with patch.dict(os.environ, {"EVOAGENT_PROVIDER_API_KEY": _SECRET}):
            with patch(
                "evoagent.runtime.provider._open_without_redirects",
                return_value=FakeResponse(),
            ) as request:
                call = self.provider.request_tool_call(
                    system_prompt="safe",
                    user_prompt="safe",
                    timeout_seconds=1,
                )
        request.assert_called_once()
        self.assertIsNone(call.input_tokens)
        self.assertIsNone(call.output_tokens)


class ProviderAndBaselineProtocolTests(unittest.TestCase):
    def setUp(self) -> None:
        self.profile = _real_config().evaluation.model
        self.provider = OpenAICompatibleProvider(self.profile)

    def test_fixture_reference_baseline_does_not_call_provider_or_create_model_artifact(
        self,
    ) -> None:
        config = _real_config()
        provider = SimulatedCodingProvider(_CORRECT_SOURCE)
        candidate = CandidateVersion(
            candidate_id="candidate-reference-baseline",
            generation=0,
            tree_digest=canonical_sha256({"reference": "initial-prompt"}),
            files=(
                CandidateFile(
                    path="target/prompts/agent.md",
                    contents="Use the task statement exactly.",
                ),
            ),
            fixture_behavior=FixtureBehavior.BASELINE,
            status=CandidateStatus.ACCEPTED,
        )
        evaluator = CodingBenchmarkEvaluator(
            config.evaluation.model,
            config.evaluation.task_limits,
            _IMAGE_ID,
            provider=provider,
            sandbox=DeterministicSandboxStub(),
            baseline_protocol=BaselineProtocol.REFERENCE,
        )

        result = evaluator.evaluate(
            candidate,
            (config.dataset.tasks[0],),
            EvaluationRole.TRAIN,
        )[0]

        self.assertEqual(provider.requests, [])
        self.assertEqual(result.tool_call_count, 0)
        self.assertIsNone(result.code_artifact_id)
        self.assertIsNone(result.model_response_digest)

    def test_deepseek_request_uses_its_token_and_thinking_fields(self) -> None:
        config_path = Path(__file__).resolve().parents[1] / "configs" / "m6-date-parse.yaml"
        profile = load_config(config_path).evaluation.model
        provider = OpenAICompatibleProvider(profile)
        response = {
            "choices": [
                {
                    "message": {
                        "tool_calls": [
                            {
                                "function": {
                                    "name": "submit_code",
                                    "arguments": json.dumps({"source": _CORRECT_SOURCE}),
                                }
                            }
                        ]
                    }
                }
            ]
        }

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return None

            @staticmethod
            def read(_limit: int) -> bytes:
                return json.dumps(response).encode()

        with patch.dict(os.environ, {"EVOAGENT_PROVIDER_API_KEY": _SECRET}):
            with patch(
                "evoagent.runtime.provider._open_without_redirects",
                return_value=FakeResponse(),
            ) as request:
                system_prompt = "Use the fixed submit_code tool."
                user_prompt = "Implement the public task."
                call = provider.request_tool_call(
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    timeout_seconds=15,
                )

        request.assert_called_once()
        outgoing = request.call_args.args[0]
        self.assertEqual(outgoing.full_url, "https://api.deepseek.com/chat/completions")
        self.assertEqual(request.call_args.args[1], 15)
        payload = json.loads(outgoing.data.decode("utf-8"))
        self.assertEqual(payload["model"], "deepseek-flash")
        self.assertEqual(payload["max_tokens"], 512)
        self.assertNotIn("max_completion_tokens", payload)
        self.assertEqual(payload["thinking"], {"type": "disabled"})
        self.assertEqual(
            payload["tool_choice"],
            {"type": "function", "function": {"name": "submit_code"}},
        )
        self.assertEqual(len(payload["tools"]), 1)
        function = payload["tools"][0]["function"]
        self.assertEqual(function["name"], "submit_code")
        parameters = function["parameters"]
        self.assertEqual(parameters["type"], "object")
        self.assertEqual(parameters["required"], ["source"])
        self.assertFalse(parameters["additionalProperties"])
        self.assertEqual(
            parameters["properties"]["source"],
            {"type": "string", "maxLength": 100_000},
        )
        self.assertEqual(call.name, "submit_code")
        self.assertEqual(
            len(outgoing.data),
            provider_input_token_reserve(profile, system_prompt, user_prompt),
        )

    def test_provider_rejects_missing_credentials_and_sanitizes_provider_errors(self) -> None:
        with patch("evoagent.runtime.provider._open_without_redirects") as provider_request:
            with patch.dict(os.environ, {}, clear=True):
                with self.assertRaises(ProviderCredentialError) as missing:
                    self.provider.validate_ready()
        self.assertEqual(
            missing.exception.diagnostic_record,
            "provider_failure category=missing_key stage=credential_preflight http_status=none",
        )
        self.assertNotIn(_SECRET, str(missing.exception))
        provider_request.assert_not_called()
        with self.assertRaises(ProviderCredentialError) as blank:
            self.provider.validate_ready({"EVOAGENT_PROVIDER_API_KEY": "   "})
        self.assertEqual(
            blank.exception.diagnostic_record,
            "provider_failure category=missing_key stage=credential_preflight http_status=none",
        )

        from urllib.error import HTTPError

        config_path = Path(__file__).resolve().parents[1] / "configs" / "m6-date-parse.yaml"
        deepseek_provider = OpenAICompatibleProvider(load_config(config_path).evaluation.model)
        endpoint = deepseek_provider.profile.provider_endpoint or ""

        with patch.dict(os.environ, {"EVOAGENT_PROVIDER_API_KEY": _SECRET}):
            with patch(
                "evoagent.runtime.provider._open_without_redirects",
                side_effect=HTTPError(
                    endpoint,
                    401,
                    f"unauthorized {_SECRET}",
                    {},
                    None,
                ),
            ) as request:
                with self.assertRaises(ProviderResponseError) as failed:
                    deepseek_provider.request_tool_call(
                        system_prompt="safe",
                        user_prompt="safe",
                        timeout_seconds=1,
                    )
        self.assertEqual(
            failed.exception.diagnostic_record,
            "provider_failure category=http_error stage=provider_http_response http_status=401",
        )
        self.assertNotIn(_SECRET, str(failed.exception))
        self.assertNotIn(_SECRET, failed.exception.diagnostic_record or "")
        request.assert_called_once()
        outgoing = request.call_args.args[0]
        self.assertEqual(outgoing.full_url, "https://api.deepseek.com/chat/completions")
        payload = json.loads(outgoing.data.decode("utf-8"))
        self.assertEqual(payload["model"], "deepseek-flash")
        self.assertEqual(payload["max_tokens"], 512)
        self.assertEqual(payload["thinking"], {"type": "disabled"})

    def test_provider_classifies_connection_and_timeout_without_retry(self) -> None:
        from urllib.error import URLError

        failures = (
            (
                URLError(ConnectionRefusedError("connection refused")),
                "provider_failure category=connection_error "
                "stage=provider_connect http_status=none",
            ),
            (
                TimeoutError("simulated timeout"),
                "provider_failure category=timeout stage=provider_request http_status=none",
            ),
        )
        for failure, expected in failures:
            with self.subTest(expected=expected):
                with patch.dict(os.environ, {"EVOAGENT_PROVIDER_API_KEY": _SECRET}):
                    with patch(
                        "evoagent.runtime.provider._open_without_redirects",
                        side_effect=failure,
                    ) as request:
                        with self.assertRaises(ProviderResponseError) as raised:
                            self.provider.request_tool_call(
                                system_prompt="safe",
                                user_prompt="safe",
                                timeout_seconds=1,
                            )

                self.assertEqual(raised.exception.diagnostic_record, expected)
                self.assertNotIn(_SECRET, raised.exception.diagnostic_record or "")
                request.assert_called_once()


class RealPreflightTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config_path = Path(__file__).resolve().parents[1] / "configs" / "m6-date-parse.yaml"

    def test_preflight_checks_session_and_local_docker_without_provider_or_sqlite(self) -> None:
        sandbox = Mock()
        sandbox.smoke.return_value = _smoke_report()
        output = StringIO()

        with patch.dict(
            os.environ,
            {"EVOAGENT_PROVIDER_API_KEY": _SECRET, "EVOAGENT_ALLOW_REAL": "1"},
        ):
            with (
                patch("evoagent.cli.DockerSandbox", return_value=sandbox) as docker_factory,
                patch("evoagent.cli.SQLiteStore") as store_factory,
                patch("evoagent.runtime.provider._open_without_redirects") as provider_request,
                redirect_stdout(output),
            ):
                result = cli_main(["preflight-real", "--config", str(self.config_path)])

        report = output.getvalue()
        self.assertEqual(result, 0)
        self.assertIn("Provider API key: configured", report)
        self.assertIn("REAL opt-in: enabled", report)
        self.assertIn("Docker sandbox: verified", report)
        self.assertIn("no job was queued and no provider request was made", report)
        self.assertNotIn(_SECRET, report)
        docker_factory.assert_called_once_with(
            "python:3.12-slim-bookworm",
            required_image_id=None,
        )
        sandbox.smoke.assert_called_once_with()
        store_factory.assert_not_called()
        provider_request.assert_not_called()

    def test_preflight_reports_missing_key_or_real_opt_in_without_docker(self) -> None:
        cases = (
            ({"EVOAGENT_ALLOW_REAL": "1"}, "Provider API key: missing"),
            (
                {"EVOAGENT_PROVIDER_API_KEY": "   ", "EVOAGENT_ALLOW_REAL": "1"},
                "Provider API key: missing",
            ),
            ({"EVOAGENT_PROVIDER_API_KEY": _SECRET}, "REAL opt-in: disabled"),
        )
        for environment, expected in cases:
            with self.subTest(expected=expected):
                output = StringIO()
                with patch.dict(os.environ, environment, clear=True):
                    with (
                        patch("evoagent.cli.DockerSandbox") as docker_factory,
                        patch(
                            "evoagent.runtime.provider._open_without_redirects"
                        ) as provider_request,
                        redirect_stdout(output),
                    ):
                        result = cli_main(
                            ["preflight-real", "--config", str(self.config_path)]
                        )

                self.assertEqual(result, 2)
                self.assertIn(expected, output.getvalue())
                self.assertNotIn(_SECRET, output.getvalue())
                docker_factory.assert_not_called()
                provider_request.assert_not_called()

    def test_preflight_rejects_legacy_generation_context_before_docker(self) -> None:
        output = StringIO()
        with (
            patch("evoagent.cli.load_config", return_value=_legacy_real_config()),
            patch("evoagent.cli.DockerSandbox") as docker_factory,
            redirect_stderr(output),
        ):
            result = cli_main(["preflight-real", "--config", "legacy-v1.yaml"])
        self.assertEqual(result, 2)
        self.assertIn("model-generated-shared-context-v2", output.getvalue())
        docker_factory.assert_not_called()


class RealModeSafetyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.database = Path(self.directory.name) / "m6.sqlite3"
        candidate_cache = Path.cwd() / ".pytest_cache"
        candidate_cache.mkdir(exist_ok=True)
        self.candidate_root = TemporaryDirectory(
            prefix="m6-candidate-root-",
            dir=candidate_cache,
        )
        self.addCleanup(self.candidate_root.cleanup)
        self.identity_runtime_patch = patch(
            "evoagent.evaluation.scorer_identity.verify_active_bundle",
            return_value=None,
        )
        self.identity_runtime_patch.start()
        self.addCleanup(self.identity_runtime_patch.stop)
        self.candidate_root_patch = patch(
            "evoagent.core.engine._candidate_repository_root_for_database",
            return_value=Path(self.candidate_root.name),
        )
        self.candidate_root_patch.start()
        self.addCleanup(self.candidate_root_patch.stop)
        self.worker_runner_patch = patch.object(
            PersistentWorker,
            "_run_frozen_child",
            _run_test_worker_inline,
        )
        self.worker_runner_patch.start()
        self.addCleanup(self.worker_runner_patch.stop)

    def test_real_is_disabled_by_default_before_any_evaluation_attempt(self) -> None:
        with SQLiteStore(self.database) as store:
            experiment_id = EvolutionEngine(store).create_experiment(_real_config())
            with self.assertRaises(RealModeDisabledError):
                EvolutionEngine(store).run(experiment_id)
            self.assertEqual(store.list_attempts(experiment_id), ())
            self.assertEqual(store.certification_count(experiment_id), 0)

    def test_worker_rejects_identity_drift_before_evaluator_or_provider_request(self) -> None:
        config = _real_config()
        factory_calls: list[str] = []

        def forbidden_factory(
            _config: ExperimentDefinition,
            _artifact_store: ModelOutputArtifactStore | None,
        ) -> CodingBenchmarkEvaluator:
            factory_calls.append("called")
            raise AssertionError("identity drift must fail before evaluator construction")

        with SQLiteStore(self.database) as store:
            experiment_id = EvolutionEngine(store).create_experiment(config)
            job = _enqueue(store, experiment_id)
            checkpoint = store.get_experiment(experiment_id)
            assert checkpoint.evaluation_identity is not None

            def changed_identity(
                _config: ExperimentDefinition,
                frozen_identity: EvaluationIdentityManifest,
                *,
                phase: str,
                source_root: str | Path | None = None,
            ) -> None:
                del source_root
                identity = checkpoint.evaluation_identity
                assert identity is not None
                raise EvaluationIdentityMismatchError(
                    phase=phase,
                    frozen_digest=identity.digest,
                    current_digest="sha256:" + "b" * 64,
                )

            worker = PersistentWorker(
                store,
                worker_id="identity-drift-before-execution",
                allow_real=True,
                evaluator_factory=forbidden_factory,
            )
            with patch(
                "evoagent.worker.verify_current_evaluation_identity",
                side_effect=changed_identity,
            ):
                self.assertEqual(worker.poll_once(), job.job_id)

            failed_job = store.get_job(job.job_id)
            self.assertEqual(failed_job.status.value, "failed")
            self.assertIn("category=identity_drift", failed_job.error or "")
            self.assertIn("phase=worker_preflight", failed_job.error or "")
            self.assertEqual(factory_calls, [])
            self.assertEqual(store.count_provider_requests(experiment_id), 0)
            self.assertEqual(store.list_attempts(experiment_id), ())

    def test_worker_resume_rejects_identity_drift_without_repeating_baseline_request(self) -> None:
        config = _real_config()
        provider = SimulatedCodingProvider(
            _CORRECT_SOURCE,
            input_tokens=120,
            output_tokens=80,
        )
        evaluator = CodingBenchmarkEvaluator(
            config.evaluation.model,
            config.evaluation.task_limits,
            _IMAGE_ID,
            provider=provider,
            sandbox=DeterministicSandboxStub(),
            artifact_store=ModelOutputArtifactStore.for_database(self.database),
            baseline_protocol=config.evaluation.baseline_protocol,
        )

        with SQLiteStore(self.database) as store:
            experiment_id = EvolutionEngine(store).create_experiment(config)
            job = _enqueue(store, experiment_id)
            claim = store.claim_next_job(
                "identity-drift-before-resume",
                process_id=123,
                lease_seconds=300,
            )
            assert claim is not None
            with self.assertRaises(SimulatedInterruption):
                EvolutionEngine(
                    store,
                    evaluator=evaluator,
                    allow_real=True,
                ).run(
                    experiment_id,
                    interrupt_after_certifications=1,
                    lease=claim.lease,
                )
            self.assertEqual(len(provider.requests), 1)
            self.assertEqual(store.count_provider_requests(experiment_id), 1)
            self.assertEqual(
                store.reconcile_expired_jobs(now="2999-01-01T00:00:00+00:00"),
                1,
            )

            checkpoint = store.get_experiment(experiment_id)
            assert checkpoint.evaluation_identity is not None

            def changed_identity(
                _config: ExperimentDefinition,
                _frozen_identity: EvaluationIdentityManifest,
                *,
                phase: str,
                source_root: str | Path | None = None,
            ) -> None:
                del source_root
                identity = checkpoint.evaluation_identity
                assert identity is not None
                raise EvaluationIdentityMismatchError(
                    phase=phase,
                    frozen_digest=identity.digest,
                    current_digest="sha256:" + "c" * 64,
                )

            worker = PersistentWorker(
                store,
                worker_id="identity-drift-resume-worker",
                allow_real=True,
                evaluator_factory=lambda *_args: self.fail(
                    "resume identity must be checked before evaluator construction"
                ),
            )
            with patch(
                "evoagent.worker.verify_current_evaluation_identity",
                side_effect=changed_identity,
            ):
                self.assertEqual(worker.poll_once(), job.job_id)

            self.assertEqual(store.get_job(job.job_id).status.value, "failed")
            self.assertEqual(store.count_provider_requests(experiment_id), 1)
            self.assertEqual(len(provider.requests), 1)
            self.assertEqual(store.certification_count(experiment_id), 2)

    def test_identity_drift_at_attempt_persistence_preserves_request_and_blocks_receipt(
        self,
    ) -> None:
        config = _real_config()
        provider = SimulatedCodingProvider(
            _CORRECT_SOURCE,
            input_tokens=123,
            output_tokens=45,
        )
        evaluator = CodingBenchmarkEvaluator(
            config.evaluation.model,
            config.evaluation.task_limits,
            _IMAGE_ID,
            provider=provider,
            sandbox=DeterministicSandboxStub(),
            artifact_store=ModelOutputArtifactStore.for_database(self.database),
            baseline_protocol=config.evaluation.baseline_protocol,
        )
        with SQLiteStore(self.database) as store:
            experiment_id = EvolutionEngine(store).create_experiment(config)
            original_verify = verify_current_evaluation_identity

            def drift_at_attempt_persistence(
                selected_config: ExperimentDefinition,
                frozen_identity: EvaluationIdentityManifest,
                *,
                phase: str,
                source_root: str | Path | None = None,
            ) -> None:
                if phase == "attempt_completion_persistence":
                    identity = store.get_experiment(experiment_id).evaluation_identity
                    assert identity is not None
                    raise EvaluationIdentityMismatchError(
                        phase=phase,
                        frozen_digest=identity.digest,
                        current_digest="sha256:" + "d" * 64,
                    )
                original_verify(
                    selected_config,
                    frozen_identity,
                    phase=phase,
                    source_root=source_root,
                )

            with patch(
                "evoagent.storage.sqlite_store.verify_current_evaluation_identity",
                side_effect=drift_at_attempt_persistence,
            ):
                with self.assertRaises(EvaluationIdentityMismatchError):
                    EvolutionEngine(
                        store,
                        evaluator=evaluator,
                        allow_real=True,
                    ).run(experiment_id)

            requests = store.list_provider_requests(experiment_id)
            self.assertEqual(len(provider.requests), 1)
            self.assertEqual(len(requests), 1)
            self.assertEqual(requests[0].status, ProviderRequestStatus.SUCCEEDED)
            self.assertEqual(requests[0].input_tokens, 123)
            self.assertEqual(requests[0].output_tokens, 45)
            attempts = store.list_attempts(experiment_id)
            self.assertEqual(len(attempts), 1)
            self.assertEqual(attempts[0].status.value, "failed")
            self.assertEqual(store.certification_count(experiment_id), 0)

    def test_identity_drift_after_artifact_persistence_blocks_scoring_and_receipt(self) -> None:
        config = _real_config()
        provider = SimulatedCodingProvider(
            _CORRECT_SOURCE,
            input_tokens=111,
            output_tokens=44,
        )
        evaluator = CodingBenchmarkEvaluator(
            config.evaluation.model,
            config.evaluation.task_limits,
            _IMAGE_ID,
            provider=provider,
            sandbox=DeterministicSandboxStub(),
            artifact_store=ModelOutputArtifactStore.for_database(self.database),
            baseline_protocol=config.evaluation.baseline_protocol,
        )
        with SQLiteStore(self.database) as store:
            experiment_id = EvolutionEngine(store).create_experiment(config)
            original_verify = verify_current_evaluation_identity

            def drift_after_artifact(
                selected_config: ExperimentDefinition,
                frozen_identity: EvaluationIdentityManifest,
                *,
                phase: str,
                source_root: str | Path | None = None,
            ) -> None:
                if phase == "after_artifact_persistence":
                    raise EvaluationIdentityMismatchError(
                        phase=phase,
                        frozen_digest=frozen_identity.digest,
                        current_digest="sha256:" + "e" * 64,
                    )
                original_verify(
                    selected_config,
                    frozen_identity,
                    phase=phase,
                    source_root=source_root,
                )

            with patch(
                "evoagent.core.engine.verify_current_evaluation_identity",
                side_effect=drift_after_artifact,
            ):
                with self.assertRaises(EvaluationIdentityMismatchError):
                    EvolutionEngine(
                        store,
                        evaluator=evaluator,
                        allow_real=True,
                    ).run(experiment_id)

            requests = store.list_provider_requests(experiment_id)
            self.assertEqual(len(provider.requests), 1)
            self.assertEqual(len(requests), 1)
            self.assertEqual(requests[0].status, ProviderRequestStatus.SUCCEEDED)
            self.assertEqual((requests[0].input_tokens, requests[0].output_tokens), (111, 44))
            self.assertEqual(len(store.list_attempts(experiment_id)), 1)
            self.assertEqual(store.certification_count(experiment_id), 0)
            evidence_count = store._connection.execute(
                "SELECT COUNT(*) FROM model_output_artifacts WHERE experiment_id = ?",
                (experiment_id,),
            ).fetchone()
            self.assertIsNotNone(evidence_count)
            self.assertEqual(int(evidence_count[0]), 0)

    def test_identity_drift_at_certification_insert_keeps_only_prior_valid_receipt(self) -> None:
        config = _real_config()
        provider = SimulatedCodingProvider(
            _CORRECT_SOURCE,
            input_tokens=119,
            output_tokens=46,
        )
        evaluator = CodingBenchmarkEvaluator(
            config.evaluation.model,
            config.evaluation.task_limits,
            _IMAGE_ID,
            provider=provider,
            sandbox=DeterministicSandboxStub(),
            artifact_store=ModelOutputArtifactStore.for_database(self.database),
            baseline_protocol=config.evaluation.baseline_protocol,
        )
        with SQLiteStore(self.database) as store:
            experiment_id = EvolutionEngine(store).create_experiment(config)
            original_verify = verify_current_evaluation_identity
            receipt_insert_calls = 0

            def drift_at_receipt_insert(
                selected_config: ExperimentDefinition,
                frozen_identity: EvaluationIdentityManifest,
                *,
                phase: str,
                source_root: str | Path | None = None,
            ) -> None:
                nonlocal receipt_insert_calls
                if phase == "certification_sqlite_insert":
                    receipt_insert_calls += 1
                if phase == "certification_sqlite_insert" and receipt_insert_calls == 2:
                    raise EvaluationIdentityMismatchError(
                        phase=phase,
                        frozen_digest=frozen_identity.digest,
                        current_digest="sha256:" + "f" * 64,
                    )
                original_verify(
                    selected_config,
                    frozen_identity,
                    phase=phase,
                    source_root=source_root,
                )

            with patch(
                "evoagent.storage.sqlite_store.verify_current_evaluation_identity",
                side_effect=drift_at_receipt_insert,
            ):
                with self.assertRaises(EvaluationIdentityMismatchError):
                    EvolutionEngine(
                        store,
                        evaluator=evaluator,
                        allow_real=True,
                    ).run(experiment_id)

            requests = store.list_provider_requests(experiment_id)
            self.assertEqual(len(provider.requests), 1)
            self.assertEqual(len(requests), 1)
            self.assertEqual(requests[0].status, ProviderRequestStatus.SUCCEEDED)
            self.assertEqual((requests[0].input_tokens, requests[0].output_tokens), (119, 46))
            self.assertEqual(store.certification_count(experiment_id), 1)
            self.assertIsNotNone(
                store.certification_for_candidate(
                    experiment_id,
                    f"baseline-{experiment_id.removeprefix('experiment-')}",
                    EvaluationRole.TRAIN,
                )
            )
            self.assertIsNone(
                store.certification_for_candidate(
                    experiment_id,
                    f"baseline-{experiment_id.removeprefix('experiment-')}",
                    EvaluationRole.GATE,
                )
            )

    def test_modified_frozen_identity_digest_is_rejected_on_read(self) -> None:
        with SQLiteStore(self.database) as store:
            experiment_id = EvolutionEngine(store).create_experiment(_real_config())
            with self.assertRaises(sqlite3.IntegrityError):
                store._connection.execute(
                    "UPDATE experiments SET evaluation_identity_digest = ? "
                    "WHERE experiment_id = ?",
                    ("sha256:" + "0" * 64, experiment_id),
                )
            store._connection.execute(
                "DROP TRIGGER experiment_evaluation_identity_immutable"
            )
            store._connection.execute(
                "UPDATE experiments SET evaluation_identity_digest = ? "
                "WHERE experiment_id = ?",
                ("sha256:" + "0" * 64, experiment_id),
            )
            with self.assertRaises(EvaluationIdentityIntegrityError):
                store.get_experiment(experiment_id)

    def test_historical_v1_real_experiment_is_readable_without_digest_rewrite(self) -> None:
        config = _legacy_real_config()
        manifest = build_run_manifest(config)
        original_manifest_hash = run_manifest_hash(manifest)
        original_comparability_key = score_comparability_key(
            manifest.evaluation_contract
        )
        experiment_id = "experiment-historical-v1-read-only"
        created_at = "2026-01-01T00:00:00+00:00"
        with SQLiteStore(self.database) as store:
            store._connection.execute(
                """
                INSERT INTO experiments (
                    experiment_id, config_json, state, manifest_hash, comparability_key,
                    created_at, updated_at
                ) VALUES (?, ?, 'completed', ?, ?, ?, ?)
                """,
                (
                    experiment_id,
                    store._dump_json(config),
                    original_manifest_hash,
                    original_comparability_key,
                    created_at,
                    created_at,
                ),
            )
            checkpoint = store.get_experiment(experiment_id)
            self.assertEqual(checkpoint.state.value, "completed")
            self.assertEqual(checkpoint.config.evaluation.baseline_protocol.value,
                             "model-generated-train-once-v1")
            self.assertIsNone(checkpoint.evaluation_identity)
            self.assertEqual(checkpoint.manifest_hash, original_manifest_hash)
            self.assertEqual(checkpoint.comparability_key, original_comparability_key)
            row = store._connection.execute(
                "SELECT manifest_hash, comparability_key, evaluation_identity_json, "
                "evaluation_identity_digest, run_manifest_json FROM experiments "
                "WHERE experiment_id = ?",
                (experiment_id,),
            ).fetchone()
            assert row is not None
            self.assertEqual(str(row["manifest_hash"]), original_manifest_hash)
            self.assertEqual(str(row["comparability_key"]), original_comparability_key)
            self.assertIsNone(row["evaluation_identity_json"])
            self.assertIsNone(row["evaluation_identity_digest"])
            self.assertIsNone(row["run_manifest_json"])
            with self.assertRaises(StoreIntegrityError):
                store.enqueue_job(
                    experiment_id,
                    operation="resume",
                    idempotency_key="historical-v1-resume-must-fail",
                    request_fingerprint=canonical_sha256(
                        {"operation": "resume", "experiment_id": experiment_id}
                    ),
                )

        connection = sqlite3.connect(self.database)
        try:
            connection.execute(
                "DROP TRIGGER experiment_evaluation_identity_immutable"
            )
            for column in (
                "evaluation_identity_json",
                "evaluation_identity_digest",
                "run_manifest_json",
            ):
                connection.execute(f"ALTER TABLE experiments DROP COLUMN {column}")
            connection.execute("PRAGMA user_version = 14")
            connection.commit()
        finally:
            connection.close()

        with SQLiteStore(self.database) as migrated:
            checkpoint = migrated.get_experiment(experiment_id)
            self.assertEqual(checkpoint.manifest_hash, original_manifest_hash)
            self.assertEqual(checkpoint.comparability_key, original_comparability_key)
            self.assertIsNone(checkpoint.evaluation_identity)
            migrated_row = migrated._connection.execute(
                "SELECT evaluation_identity_json, evaluation_identity_digest, "
                "run_manifest_json FROM experiments WHERE experiment_id = ?",
                (experiment_id,),
            ).fetchone()
            assert migrated_row is not None
            self.assertIsNone(migrated_row["evaluation_identity_json"])
            self.assertIsNone(migrated_row["evaluation_identity_digest"])
            self.assertIsNone(migrated_row["run_manifest_json"])

    def test_provider_token_reservation_allows_exact_boundary_and_blocks_cumulative_overage(
        self,
    ) -> None:
        payload = _real_config().model_dump(mode="json")
        budgets = payload["budgets"]
        assert isinstance(budgets, dict)
        budgets["max_tokens"] = 20
        budgets["unknown_token_reserve"] = 1
        config = ExperimentDefinition.model_validate(payload)
        engine = EvolutionEngine
        with SQLiteStore(self.database) as store:
            experiment_id = engine(store).create_experiment(config)
            candidate = CandidateVersion(
                candidate_id="baseline-token-boundary",
                generation=0,
                tree_digest=canonical_sha256({"baseline": "token-boundary"}),
                files=(
                    CandidateFile(
                        path="target/prompts/agent.md",
                        contents="Use the task statement accurately.",
                    ),
                ),
                fixture_behavior=FixtureBehavior.BASELINE,
                status=CandidateStatus.ACCEPTED,
            )
            store.add_candidate(experiment_id, candidate)
            store.save_baseline_frontier(experiment_id, candidate.candidate_id)
            first_attempt = store.create_attempt(
                experiment_id,
                candidate.candidate_id,
                canonical_sha256({"attempt": 1}),
                EvaluationRole.TRAIN,
            )
            first_request = store.reserve_provider_request(
                experiment_id,
                candidate.candidate_id,
                first_attempt.attempt_id,
                config.dataset.tasks[0].task_id,
                EvaluationRole.TRAIN,
                input_token_reserve=10,
                output_token_limit=10,
            )
            store.mark_provider_request_dispatched(first_request)
            store.settle_provider_request(
                first_request,
                status=ProviderRequestStatus.SUCCEEDED,
                input_tokens=10,
                output_tokens=10,
            )
            second_attempt = store.create_attempt(
                experiment_id,
                candidate.candidate_id,
                canonical_sha256({"attempt": 2}),
                EvaluationRole.TRAIN,
            )
            with self.assertRaises(ProviderTokenBudgetExceeded):
                store.reserve_provider_request(
                    experiment_id,
                    candidate.candidate_id,
                    second_attempt.attempt_id,
                    config.dataset.tasks[0].task_id,
                    EvaluationRole.TRAIN,
                    input_token_reserve=1,
                    output_token_limit=1,
                )
            self.assertEqual(store.count_provider_requests(experiment_id), 1)

    def test_missing_usage_reserves_input_bytes_and_output_limit_across_attempts(self) -> None:
        config = _real_config()
        provider = SimulatedCodingProvider(_CORRECT_SOURCE)
        evaluator = CodingBenchmarkEvaluator(
            config.evaluation.model,
            config.evaluation.task_limits,
            _IMAGE_ID,
            provider=provider,
            sandbox=DeterministicSandboxStub(),
            artifact_store=ModelOutputArtifactStore.for_database(self.database),
        )
        with SQLiteStore(self.database) as store:
            experiment_id = EvolutionEngine(store).create_experiment(config)
            checkpoint = EvolutionEngine(
                store,
                evaluator=evaluator,
                allow_real=True,
            ).run(experiment_id)
            requests = store.list_provider_requests(experiment_id)
            usage = summarize_usage(store.list_attempts(experiment_id), config, requests)
            self.assertEqual(checkpoint.state.value, "completed")
            self.assertEqual(len(provider.requests), 2)
            self.assertEqual(usage.provider_requests, 2)
            self.assertTrue(
                all(
                    request.input_tokens is None
                    and request.output_tokens is None
                    and request.input_token_reserve is not None
                    and request.output_token_limit == 512
                    for request in requests
                )
            )
            expected_reserve = sum(
                request.input_token_reserve + request.output_token_limit
                for request in requests
                if request.input_token_reserve is not None
                and request.output_token_limit is not None
            )
            self.assertEqual(usage.tokens_used_for_budget, expected_reserve)
            self.assertEqual(usage.search.reserved_tokens + usage.final_evaluation.reserved_tokens,
                             expected_reserve)
            self.assertLessEqual(usage.tokens_used_for_budget, config.budgets.max_tokens)

    def test_actual_usage_above_reserve_stops_before_a_later_provider_request(self) -> None:
        config = _real_config()
        provider = SimulatedCodingProvider(_CORRECT_SOURCE, input_tokens=8_190, output_tokens=512)
        evaluator = CodingBenchmarkEvaluator(
            config.evaluation.model,
            config.evaluation.task_limits,
            _IMAGE_ID,
            provider=provider,
            sandbox=DeterministicSandboxStub(),
            artifact_store=ModelOutputArtifactStore.for_database(self.database),
        )
        with SQLiteStore(self.database) as store:
            experiment_id = EvolutionEngine(store).create_experiment(config)
            with self.assertRaisesRegex(AttemptBudgetExceeded, "max_tokens"):
                EvolutionEngine(store, evaluator=evaluator, allow_real=True).run(experiment_id)
            requests = store.list_provider_requests(experiment_id)
            usage = summarize_usage(store.list_attempts(experiment_id), config, requests)
            self.assertEqual(len(provider.requests), 1)
            self.assertEqual(usage.provider_requests, 1)
            self.assertGreater(usage.tokens_used_for_budget, config.budgets.max_tokens)

    def test_worker_recovery_blocks_a_dispatched_request_with_unknown_outcome(self) -> None:
        class SimulatedProcessDeath(BaseException):
            pass

        class CrashAfterDispatchProvider(SimulatedCodingProvider):
            def request_tool_call(self, **_kwargs):
                raise SimulatedProcessDeath

        config = _real_config()
        crash_provider = CrashAfterDispatchProvider(_CORRECT_SOURCE)
        crash_evaluator = CodingBenchmarkEvaluator(
            config.evaluation.model,
            config.evaluation.task_limits,
            _IMAGE_ID,
            provider=crash_provider,
            sandbox=DeterministicSandboxStub(),
            artifact_store=ModelOutputArtifactStore.for_database(self.database),
        )
        with self.assertRaises(SimulatedProcessDeath):
            with SQLiteStore(self.database) as store:
                experiment_id = EvolutionEngine(store).create_experiment(config)
                EvolutionEngine(
                    store,
                    evaluator=crash_evaluator,
                    allow_real=True,
                ).run(experiment_id)

        retry_provider = SimulatedCodingProvider(_CORRECT_SOURCE)
        retry_evaluator = CodingBenchmarkEvaluator(
            config.evaluation.model,
            config.evaluation.task_limits,
            _IMAGE_ID,
            provider=retry_provider,
            sandbox=DeterministicSandboxStub(),
            artifact_store=ModelOutputArtifactStore.for_database(self.database),
        )
        with SQLiteStore(self.database) as store:
            experiment_id = store._connection.execute(
                "SELECT experiment_id FROM experiments"
            ).fetchone()[0]
            with self.assertRaisesRegex(AttemptBudgetExceeded, "unknown outcome"):
                EvolutionEngine(store, evaluator=retry_evaluator, allow_real=True).run(
                    str(experiment_id)
                )
            request = store.list_provider_requests(str(experiment_id))[0]
            self.assertTrue(request.outcome_unknown)
            self.assertIsNotNone(request.dispatched_at)
            self.assertEqual(retry_provider.requests, [])
            attempts = store.list_attempts(str(experiment_id))
            self.assertEqual(len(attempts), 1)
            self.assertEqual(attempts[0].role, EvaluationRole.TRAIN)
            self.assertEqual(attempts[0].status.value, "failed")
            attempt_error = store._connection.execute(
                "SELECT error FROM evaluation_attempts WHERE attempt_id = ?",
                (attempts[0].attempt_id,),
            ).fetchone()
            self.assertIsNotNone(attempt_error)
            self.assertIn("provider_request_status=outcome_unknown", str(attempt_error["error"]))

    def test_worker_restart_recovers_git_ref_before_sqlite_snapshot_without_duplicate_work(
        self,
    ) -> None:
        class SimulatedProcessDeath(BaseException):
            pass

        config = _real_config()
        provider = SimulatedCodingProvider(
            _CORRECT_SOURCE,
            input_tokens=120,
            output_tokens=80,
        )

        def evaluator_factory(
            worker_config: ExperimentDefinition,
            artifact_store: ModelOutputArtifactStore | None,
        ) -> CodingBenchmarkEvaluator:
            return CodingBenchmarkEvaluator(
                worker_config.evaluation.model,
                worker_config.evaluation.task_limits,
                _IMAGE_ID,
                provider=provider,
                sandbox=DeterministicSandboxStub(),
                artifact_store=artifact_store,
            )

        with SQLiteStore(self.database) as store:
            experiment_id = EvolutionEngine(store).create_experiment(config)
            job = _enqueue(store, experiment_id)
            original_save = store.save_candidate_git_snapshot

            def die_before_snapshot_row(*_args, **_kwargs):
                raise SimulatedProcessDeath

            first_worker = PersistentWorker(
                store,
                worker_id="m6-git-snapshot-crashed-worker",
                lease_seconds=30,
                allow_real=True,
                evaluator_factory=evaluator_factory,
            )
            with patch.object(
                store,
                "save_candidate_git_snapshot",
                side_effect=die_before_snapshot_row,
            ):
                with patch(
                    "evoagent.runtime.provider._open_without_redirects",
                    side_effect=AssertionError("REAL HTTP must not be used in this test"),
                ):
                    with self.assertRaises(SimulatedProcessDeath):
                        first_worker.poll_once()

            self.assertEqual(provider.requests, [])
            baseline = next(
                item.version
                for item in store.list_candidates(experiment_id)
                if item.version.generation == 0
            )
            self.assertIsNone(store.get_candidate_git_snapshot(baseline.candidate_id))
            candidate_git = CandidateGitStore(Path(self.candidate_root.name))
            committed_baseline = candidate_git.resolve_candidate_commit(
                experiment_id,
                baseline.candidate_id,
            )
            self.assertTrue(committed_baseline)

            store._connection.execute(
                "UPDATE jobs SET lease_expires_at = ? WHERE job_id = ?",
                ("2000-01-01T00:00:00+00:00", job.job_id),
            )
            store._connection.execute(
                "UPDATE worker_instances SET process_id = 2147483647 "
                "WHERE worker_id = 'm6-git-snapshot-crashed-worker'"
            )
            store.reconcile_expired_jobs()
            self.assertEqual(store.get_job(job.job_id).status.value, "interrupted")
            self.assertEqual(store.get_experiment(experiment_id).state.value, "baselining")
            store.save_candidate_git_snapshot = original_save

            second_worker = PersistentWorker(
                store,
                worker_id="m6-git-snapshot-restarted-worker",
                lease_seconds=30,
                allow_real=True,
                evaluator_factory=evaluator_factory,
            )
            with patch(
                "evoagent.runtime.provider._open_without_redirects",
                side_effect=AssertionError("REAL HTTP must not be used in this test"),
            ):
                self.assertEqual(second_worker.poll_once(), job.job_id)

            self.assertEqual(store.get_job(job.job_id).status.value, "completed")
            self.assertEqual(store.get_experiment(experiment_id).state.value, "completed")
            self.assertEqual(len(provider.requests), 2)
            self.assertEqual(store.count_provider_requests(experiment_id), 2)
            self.assertEqual(len(store.list_attempts(experiment_id)), 3)
            self.assertEqual(store.certification_count(experiment_id), 3)
            self.assertEqual(
                len(
                    [
                        candidate
                        for candidate in store.list_candidates(experiment_id)
                        if store.get_candidate_git_snapshot(candidate.version.candidate_id)
                        is not None
                    ]
                ),
                len(store.list_candidates(experiment_id)),
            )

    def test_worker_persists_structured_candidate_git_diagnostic_without_sensitive_output(
        self,
    ) -> None:
        config = _real_config()
        provider = SimulatedCodingProvider(_CORRECT_SOURCE)

        def evaluator_factory(
            worker_config: ExperimentDefinition,
            artifact_store: ModelOutputArtifactStore | None,
        ) -> CodingBenchmarkEvaluator:
            return CodingBenchmarkEvaluator(
                worker_config.evaluation.model,
                worker_config.evaluation.task_limits,
                _IMAGE_ID,
                provider=provider,
                sandbox=DeterministicSandboxStub(),
                artifact_store=artifact_store,
            )

        with SQLiteStore(self.database) as store:
            experiment_id = EvolutionEngine(store).create_experiment(config)
            job = _enqueue(store, experiment_id)
            worker = PersistentWorker(
                store,
                worker_id="m6-git-diagnostic-worker",
                allow_real=True,
                evaluator_factory=evaluator_factory,
            )
            real_run = subprocess.run
            sensitive_key = "sk-git-diagnostic-secret-123"

            def fail_ref_publication(command, *args, **kwargs):
                if "update-ref" in command:
                    return subprocess.CompletedProcess(
                        command,
                        128,
                        b"",
                        (
                            "fatal: Authorization: Bearer "
                            + sensitive_key
                            + "\nGate private test contents and model source"
                        ).encode(),
                    )
                return real_run(command, *args, **kwargs)

            output = StringIO()
            with patch(
                "evoagent.storage.candidate_git.subprocess.run",
                side_effect=fail_ref_publication,
            ):
                with patch(
                    "evoagent.runtime.provider._open_without_redirects",
                    side_effect=AssertionError("REAL HTTP must not be used in this test"),
                ):
                    with redirect_stdout(output):
                        self.assertEqual(worker.poll_once(), job.job_id)

            persisted_job = store.get_job(job.job_id)
            persisted_experiment = store.get_experiment(experiment_id)
            self.assertEqual(persisted_job.status.value, "failed")
            diagnostic = json.loads(persisted_job.error or "{}")
            self.assertEqual(diagnostic["kind"], "candidate_snapshot_error")
            self.assertEqual(diagnostic["operation"], "update-ref")
            self.assertEqual(diagnostic["error_category"], "git_command_failed")
            self.assertEqual(diagnostic["exit_code"], 128)
            self.assertEqual(diagnostic["completed_stage"], "snapshot_verification")
            self.assertEqual(diagnostic["failed_stage"], "candidate_ref_publication")
            self.assertEqual(diagnostic["pending_stage"], "manual_reconciliation")
            self.assertEqual(diagnostic["git_commit_state"], "succeeded")
            self.assertEqual(diagnostic["candidate_ref_state"], "failed")
            self.assertEqual(diagnostic["sqlite_snapshot_state"], "not_started")
            self.assertIn("fatal: Authorization: [REDACTED]", diagnostic["stderr"])
            self.assertLessEqual(len(persisted_job.error or ""), 500)
            for forbidden in (sensitive_key, "Gate private", "model source", _CORRECT_SOURCE):
                self.assertNotIn(forbidden, persisted_job.error or "")
                self.assertNotIn(forbidden, output.getvalue())
                self.assertNotIn(forbidden, persisted_experiment.last_error or "")
            self.assertNotIn("stderr", persisted_experiment.last_error or "")
            self.assertIn("operation=update-ref", persisted_experiment.last_error or "")
            event = store._connection.execute(
                "SELECT payload_json FROM state_events WHERE experiment_id = ? "
                "AND to_state = 'failed' ORDER BY sequence DESC LIMIT 1",
                (experiment_id,),
            ).fetchone()
            self.assertIsNotNone(event)
            self.assertEqual(
                json.loads(event["payload_json"])["reason"],
                persisted_experiment.last_error,
            )
            self.assertEqual(provider.requests, [])
            self.assertEqual(store.count_provider_requests(experiment_id), 0)

    def test_worker_persists_sqlite_snapshot_failure_stage_diagnostic(self) -> None:
        config = _real_config()
        provider = SimulatedCodingProvider(_CORRECT_SOURCE)

        def evaluator_factory(
            worker_config: ExperimentDefinition,
            artifact_store: ModelOutputArtifactStore | None,
        ) -> CodingBenchmarkEvaluator:
            return CodingBenchmarkEvaluator(
                worker_config.evaluation.model,
                worker_config.evaluation.task_limits,
                _IMAGE_ID,
                provider=provider,
                sandbox=DeterministicSandboxStub(),
                artifact_store=artifact_store,
            )

        with SQLiteStore(self.database) as store:
            experiment_id = EvolutionEngine(store).create_experiment(config)
            job = _enqueue(store, experiment_id)
            worker = PersistentWorker(
                store,
                worker_id="m6-sqlite-snapshot-diagnostic-worker",
                allow_real=True,
                evaluator_factory=evaluator_factory,
            )
            with patch.object(
                store,
                "save_candidate_git_snapshot",
                side_effect=sqlite3.OperationalError("simulated temporary SQLite failure"),
            ):
                with patch(
                    "evoagent.runtime.provider._open_without_redirects",
                    side_effect=AssertionError("REAL HTTP must not be used in this test"),
                ):
                    self.assertEqual(worker.poll_once(), job.job_id)

            persisted_job = store.get_job(job.job_id)
            self.assertEqual(persisted_job.status.value, "failed")
            diagnostic = json.loads(persisted_job.error or "{}")
            self.assertEqual(diagnostic["operation"], "sqlite-snapshot-insert")
            self.assertEqual(diagnostic["error_category"], "snapshot_persistence_failed")
            self.assertEqual(diagnostic["completed_stage"], "snapshot_verification")
            self.assertEqual(diagnostic["failed_stage"], "sqlite_registration")
            self.assertEqual(diagnostic["pending_stage"], "manual_reconciliation")
            self.assertEqual(diagnostic["git_commit_state"], "succeeded")
            self.assertEqual(diagnostic["candidate_ref_state"], "succeeded")
            self.assertEqual(diagnostic["sqlite_snapshot_state"], "failed")
            self.assertNotIn("simulated temporary SQLite failure", persisted_job.error or "")
            self.assertNotIn("stderr", store.get_experiment(experiment_id).last_error or "")
            self.assertEqual(provider.requests, [])
            self.assertEqual(store.count_provider_requests(experiment_id), 0)

    def test_ambiguous_candidate_recovery_fails_worker_without_provider_or_receipt(self) -> None:
        class SimulatedProcessDeath(BaseException):
            pass

        config = _real_config()
        provider = SimulatedCodingProvider(_CORRECT_SOURCE)

        def evaluator_factory(
            worker_config: ExperimentDefinition,
            artifact_store: ModelOutputArtifactStore | None,
        ) -> CodingBenchmarkEvaluator:
            return CodingBenchmarkEvaluator(
                worker_config.evaluation.model,
                worker_config.evaluation.task_limits,
                _IMAGE_ID,
                provider=provider,
                sandbox=DeterministicSandboxStub(),
                artifact_store=artifact_store,
            )

        with SQLiteStore(self.database) as store:
            experiment_id = EvolutionEngine(store).create_experiment(config)
            job = _enqueue(store, experiment_id)
            first_worker = PersistentWorker(
                store,
                worker_id="m6-ambiguous-snapshot-first-worker",
                lease_seconds=30,
                allow_real=True,
                evaluator_factory=evaluator_factory,
            )
            with patch.object(
                CandidateGitStore,
                "_publish_candidate_ref",
                side_effect=SimulatedProcessDeath,
            ):
                with patch(
                    "evoagent.runtime.provider._open_without_redirects",
                    side_effect=AssertionError("REAL HTTP must not be used in this test"),
                ):
                    with self.assertRaises(SimulatedProcessDeath):
                        first_worker.poll_once()

            baseline = next(
                candidate.version
                for candidate in store.list_candidates(experiment_id)
                if candidate.version.generation == 0
            )
            self.assertIsNone(store.get_candidate_git_snapshot(baseline.candidate_id))
            root = Path(self.candidate_root.name)
            candidate_git = CandidateGitStore(root)
            repo = root / experiment_id
            candidate_commit = candidate_git._git(repo, "rev-parse", "HEAD").stdout.decode(
                "ascii"
            ).strip()
            tree = candidate_git._git(
                repo, "rev-parse", f"{candidate_commit}^{{tree}}"
            ).stdout.decode("ascii").strip()
            candidate_files = {file.path: file.contents for file in baseline.files}
            candidate_git._verify_commit_subject(repo, candidate_commit, baseline.candidate_id)

            alternative = subprocess.run(
                [
                    "git",
                    "-c",
                    "user.name=Alternative Candidate Commit",
                    "-c",
                    "user.email=alternative@localhost",
                    "commit-tree",
                    tree,
                    "-m",
                    f"EvoAgent candidate {baseline.candidate_id}",
                ],
                cwd=repo,
                env=_git_environment(),
                check=True,
                shell=False,
                capture_output=True,
            ).stdout.decode("ascii").strip()
            self.assertNotEqual(alternative, candidate_commit)
            self.assertIsNone(candidate_git._parent_commit(repo, alternative))
            candidate_git._verify_commit_subject(repo, alternative, baseline.candidate_id)
            self.assertEqual(
                candidate_git._read_snapshot(repo, alternative, candidate_files).tree_id,
                tree,
            )
            self.assertIsNone(
                candidate_git._resolve_ref(
                    repo,
                    candidate_git._candidate_ref(baseline.candidate_id),
                    required=False,
                )
            )

            store._connection.execute(
                "UPDATE jobs SET lease_expires_at = ? WHERE job_id = ?",
                ("2000-01-01T00:00:00+00:00", job.job_id),
            )
            store._connection.execute(
                "UPDATE worker_instances SET process_id = 2147483647 "
                "WHERE worker_id = 'm6-ambiguous-snapshot-first-worker'"
            )
            store.reconcile_expired_jobs()
            second_worker = PersistentWorker(
                store,
                worker_id="m6-ambiguous-snapshot-recovery-worker",
                lease_seconds=30,
                allow_real=True,
                evaluator_factory=evaluator_factory,
            )
            with patch(
                "evoagent.runtime.provider._open_without_redirects",
                side_effect=AssertionError("REAL HTTP must not be used in this test"),
            ):
                self.assertEqual(second_worker.poll_once(), job.job_id)

            saved_job = store.get_job(job.job_id)
            self.assertEqual(saved_job.status.value, "failed")
            diagnostic = json.loads(saved_job.error or "{}")
            self.assertEqual(diagnostic["operation"], "recover-commit")
            self.assertEqual(diagnostic["error_category"], "ambiguous_candidate_commit")
            self.assertEqual(diagnostic["failed_stage"], "interrupted_commit_recovery")
            self.assertEqual(diagnostic["pending_stage"], "manual_reconciliation")
            self.assertIsNone(store.get_candidate_git_snapshot(baseline.candidate_id))
            self.assertIsNone(
                candidate_git._resolve_ref(
                    repo,
                    candidate_git._candidate_ref(baseline.candidate_id),
                    required=False,
                )
            )
            self.assertEqual(store.certification_count(experiment_id), 0)
            self.assertEqual(store.count_provider_requests(experiment_id), 0)
            self.assertEqual(provider.requests, [])

    def test_unexpected_snapshot_exception_is_manual_and_not_automatically_retried(self) -> None:
        config = _real_config()
        provider = SimulatedCodingProvider(_CORRECT_SOURCE)

        def evaluator_factory(
            worker_config: ExperimentDefinition,
            artifact_store: ModelOutputArtifactStore | None,
        ) -> CodingBenchmarkEvaluator:
            return CodingBenchmarkEvaluator(
                worker_config.evaluation.model,
                worker_config.evaluation.task_limits,
                _IMAGE_ID,
                provider=provider,
                sandbox=DeterministicSandboxStub(),
                artifact_store=artifact_store,
            )

        with SQLiteStore(self.database) as store:
            experiment_id = EvolutionEngine(store).create_experiment(config)
            job = _enqueue(store, experiment_id)
            worker = PersistentWorker(
                store,
                worker_id="m6-unexpected-snapshot-error-worker",
                allow_real=True,
                evaluator_factory=evaluator_factory,
            )
            with patch.object(
                CandidateGitStore,
                "_read_snapshot",
                side_effect=RuntimeError("unexpected injected failure"),
            ):
                with patch(
                    "evoagent.runtime.provider._open_without_redirects",
                    side_effect=AssertionError("REAL HTTP must not be used in this test"),
                ):
                    self.assertEqual(worker.poll_once(), job.job_id)

            saved_job = store.get_job(job.job_id)
            self.assertEqual(saved_job.status.value, "failed")
            diagnostic = json.loads(saved_job.error or "{}")
            self.assertEqual(diagnostic["kind"], "worker_error")
            self.assertEqual(diagnostic["category"], "unexpected_exception")
            self.assertEqual(diagnostic["recovery_state"], "manual_reconciliation")
            self.assertEqual(diagnostic["exception_type"], "RuntimeError")
            self.assertEqual(store.count_provider_requests(experiment_id), 0)
            self.assertEqual(provider.requests, [])
            self.assertIsNone(worker.poll_once())

    def test_any_task_digest_mismatch_fails_before_baseline_provider_request(self) -> None:
        payload = _real_config().model_dump(mode="json")
        dataset = payload["dataset"]
        assert isinstance(dataset, dict)
        tasks = dataset["tasks"]
        assert isinstance(tasks, list)
        gate_task = next(item for item in tasks if item["role"] == "gate")
        gate_task["input_digest"] = "sha256:" + "b" * 64
        config = ExperimentDefinition.model_validate(payload)
        provider = SimulatedCodingProvider(_CORRECT_SOURCE)
        sandbox = DeterministicSandboxStub()
        evaluator = CodingBenchmarkEvaluator(
            config.evaluation.model,
            config.evaluation.task_limits,
            _IMAGE_ID,
            provider=provider,
            sandbox=sandbox,
            artifact_store=ModelOutputArtifactStore.for_database(self.database),
        )
        with SQLiteStore(self.database) as store:
            experiment_id = EvolutionEngine(store).create_experiment(config)
            with self.assertRaisesRegex(EvaluationExecutionError, "task digest"):
                EvolutionEngine(store, evaluator=evaluator, allow_real=True).run(experiment_id)
            self.assertEqual(provider.requests, [])
            self.assertEqual(sandbox.smoke_calls, 0)
            self.assertEqual(store.list_attempts(experiment_id), ())
            self.assertEqual(store.certification_count(experiment_id), 0)
            self.assertEqual(store.count_provider_requests(experiment_id), 0)

    def test_provider_request_cap_stops_before_an_additional_http_attempt(self) -> None:
        payload = _real_config().model_dump(mode="json")
        budgets = payload["budgets"]
        assert isinstance(budgets, dict)
        budgets["max_provider_requests"] = 1
        config = ExperimentDefinition.model_validate(payload)
        provider = SimulatedCodingProvider(_CORRECT_SOURCE, input_tokens=10, output_tokens=20)
        evaluator = CodingBenchmarkEvaluator(
            config.evaluation.model,
            config.evaluation.task_limits,
            _IMAGE_ID,
            provider=provider,
            sandbox=DeterministicSandboxStub(),
            artifact_store=ModelOutputArtifactStore.for_database(self.database),
        )
        with SQLiteStore(self.database) as store:
            experiment_id = EvolutionEngine(store).create_experiment(config)
            with self.assertRaisesRegex(AttemptBudgetExceeded, "max_provider_requests exhausted"):
                EvolutionEngine(store, evaluator=evaluator, allow_real=True).run(experiment_id)
            self.assertEqual(len(provider.requests), 1)
            self.assertEqual(store.count_provider_requests(experiment_id), 1)
            self.assertEqual(len(store.list_attempts(experiment_id)), 2)

    def test_retryable_sandbox_error_after_model_call_does_not_retry_provider(self) -> None:
        class FailingSandbox(DeterministicSandboxStub):
            def run_callable(
                self,
                *,
                source: str,
                function_name: str,
                argument: object,
                image_digest: str,
                timeout_seconds: float,
                max_payload_bytes: int = 100_000,
            ) -> SandboxCallResult:
                del source, function_name, argument, image_digest, timeout_seconds
                del max_payload_bytes
                raise SandboxError("simulated Docker scoring failure")

        config = _real_config()
        provider = SimulatedCodingProvider(_CORRECT_SOURCE, input_tokens=10, output_tokens=20)
        evaluator = CodingBenchmarkEvaluator(
            config.evaluation.model,
            config.evaluation.task_limits,
            _IMAGE_ID,
            provider=provider,
            sandbox=FailingSandbox(),
            artifact_store=ModelOutputArtifactStore.for_database(self.database),
        )
        with SQLiteStore(self.database) as store:
            experiment_id = EvolutionEngine(store).create_experiment(config)
            with self.assertRaisesRegex(AttemptBudgetExceeded, "after a provider request"):
                EvolutionEngine(store, evaluator=evaluator, allow_real=True).run(experiment_id)
            attempts = store.list_attempts(experiment_id)
            self.assertEqual(len(attempts), 1)
            self.assertEqual(attempts[0].status.value, "failed")
            self.assertEqual(len(provider.requests), 1)
            self.assertEqual(store.count_provider_requests(experiment_id), 1)

    def test_pinned_config_requires_runtime_digest_before_experiment_creation(self) -> None:
        config_path = Path(__file__).resolve().parents[1] / "configs" / "m6-date-parse.yaml"
        config = load_config(config_path)
        self.assertEqual(config.evaluation.mode, EvaluationMode.REAL)
        self.assertEqual(config.dataset.content_digest, coding_benchmark_dataset().content_digest)
        self.assertIsNone(config.evaluation.runtime.container_image_digest)
        with SQLiteStore(self.database) as store:
            with self.assertRaisesRegex(ValueError, "freeze a local Docker image digest"):
                EvolutionEngine(store).create_experiment(config)

    def test_worker_is_closed_to_real_jobs_by_default(self) -> None:
        with SQLiteStore(self.database) as store:
            experiment_id = EvolutionEngine(store).create_experiment(_real_config())
            job = _enqueue(store, experiment_id)
            worker = PersistentWorker(store, worker_id="real-disabled-worker")
            self.assertEqual(worker.poll_once(), job.job_id)
            self.assertEqual(store.get_job(job.job_id).status.value, "failed")
            self.assertEqual(store.list_attempts(experiment_id), ())

    def test_missing_provider_key_refuses_before_sandbox_or_attempt(self) -> None:
        sandbox = DeterministicSandboxStub()
        evaluator = CodingBenchmarkEvaluator(
            _real_config().evaluation.model,
            _real_config().evaluation.task_limits,
            _IMAGE_ID,
            provider=OpenAICompatibleProvider(_real_config().evaluation.model),
            sandbox=sandbox,
        )
        with SQLiteStore(self.database) as store:
            experiment_id = EvolutionEngine(store).create_experiment(_real_config())
            with patch.dict(os.environ, {}, clear=True):
                with self.assertRaises(ProviderCredentialError):
                    EvolutionEngine(store, evaluator=evaluator, allow_real=True).run(experiment_id)
            self.assertEqual(store.list_attempts(experiment_id), ())
            self.assertEqual(sandbox.smoke_calls, 0)
            self.assertEqual(
                store.get_experiment(experiment_id).last_error,
                "provider_failure category=missing_key stage=credential_preflight http_status=none",
            )

    def test_worker_persists_missing_key_diagnostic_without_attempt(self) -> None:
        config = _real_config()
        sandbox = DeterministicSandboxStub()
        evaluator = CodingBenchmarkEvaluator(
            config.evaluation.model,
            config.evaluation.task_limits,
            _IMAGE_ID,
            provider=OpenAICompatibleProvider(config.evaluation.model),
            sandbox=sandbox,
        )
        diagnostic_record = (
            "provider_failure category=missing_key "
            "stage=credential_preflight http_status=none"
        )
        with SQLiteStore(self.database) as store:
            experiment_id = EvolutionEngine(store).create_experiment(config)
            job = _enqueue(store, experiment_id)
            worker = PersistentWorker(
                store,
                worker_id="m6-missing-key-worker",
                allow_real=True,
                evaluator_factory=lambda _config, _artifact_store: evaluator,
            )
            with patch.dict(os.environ, {}, clear=True):
                self.assertEqual(worker.poll_once(), job.job_id)

            self.assertEqual(store.get_job(job.job_id).status.value, "failed")
            self.assertEqual(store.get_job(job.job_id).error, diagnostic_record)
            self.assertEqual(store.get_experiment(experiment_id).last_error, diagnostic_record)
            self.assertEqual(store.list_attempts(experiment_id), ())
            self.assertEqual(sandbox.smoke_calls, 0)

    def test_new_real_experiment_rejects_the_reference_baseline_protocol(self) -> None:
        payload = _real_config().model_dump(mode="json")
        evaluation = payload["evaluation"]
        assert isinstance(evaluation, dict)
        evaluation["baseline_protocol"] = BaselineProtocol.REFERENCE.value
        reference_config = ExperimentDefinition.model_validate(payload)

        with SQLiteStore(self.database) as store:
            with self.assertRaisesRegex(ValueError, "v2 shared-context protocol"):
                EvolutionEngine(store).create_experiment(reference_config)
            legacy_config = _legacy_real_config()
            legacy_manifest = build_run_manifest(legacy_config)
            with self.assertRaises(StoreIntegrityError):
                store.create_experiment(
                    legacy_config,
                    run_manifest_hash(legacy_manifest),
                    score_comparability_key(legacy_manifest.evaluation_contract),
                )
            self.assertEqual(store.list_experiments(), ())

    def test_artifact_persistence_failure_does_not_create_receipt_or_retry(self) -> None:
        class FailingArtifactStore(ModelOutputArtifactStore):
            def put_source(self, source: str) -> ModelOutputArtifactRef:
                del source
                raise ModelOutputArtifactPersistenceError("simulated artifact disk failure")

        config = _real_config()
        provider = SimulatedCodingProvider(
            _CORRECT_SOURCE,
            input_tokens=120,
            output_tokens=80,
        )
        artifact_store = FailingArtifactStore(Path(self.directory.name) / "failing-artifacts")
        evaluator = CodingBenchmarkEvaluator(
            config.evaluation.model,
            config.evaluation.task_limits,
            _IMAGE_ID,
            provider=provider,
            sandbox=DeterministicSandboxStub(),
            artifact_store=artifact_store,
        )

        with SQLiteStore(self.database) as store:
            experiment_id = EvolutionEngine(store).create_experiment(config)
            job = _enqueue(store, experiment_id)
            worker = PersistentWorker(
                store,
                worker_id="m6-artifact-failure-worker",
                allow_real=True,
                evaluator_factory=lambda _config, _artifact_store: evaluator,
            )
            with patch(
                "evoagent.runtime.provider._open_without_redirects",
                side_effect=AssertionError("mock provider must never use HTTP"),
            ):
                self.assertEqual(worker.poll_once(), job.job_id)

            self.assertEqual(store.get_job(job.job_id).status.value, "failed")
            attempts = store.list_attempts(experiment_id)
            self.assertEqual(len(attempts), 1)
            self.assertEqual(attempts[0].status.value, "failed")
            attempt_error = store._connection.execute(
                "SELECT error FROM evaluation_attempts WHERE attempt_id = ?",
                (attempts[0].attempt_id,),
            ).fetchone()
            self.assertIsNotNone(attempt_error)
            assert attempt_error is not None
            self.assertIn("model_output_status=persistence_failed", attempt_error["error"])
            self.assertEqual(len(provider.requests), 1)
            request_records = store.list_provider_requests(experiment_id)
            self.assertEqual(len(request_records), 1)
            self.assertEqual(request_records[0].status.value, "succeeded")
            self.assertEqual(request_records[0].input_tokens, 120)
            self.assertEqual(request_records[0].output_tokens, 80)
            self.assertEqual(store.certification_count(experiment_id), 0)
            self.assertEqual(
                store._connection.execute(
                    "SELECT COUNT(*) FROM model_output_artifacts WHERE experiment_id = ?",
                    (experiment_id,),
                ).fetchone()[0],
                0,
            )

    def test_model_baseline_uses_one_train_request_and_only_train_feedback(self) -> None:
        class RecordingStrategy(HillClimbStrategy):
            def __init__(self) -> None:
                self.contexts: list[StrategyContext] = []

            def propose(
                self,
                context: StrategyContext,
            ) -> tuple[CandidateProposal, ...]:
                self.contexts.append(context)
                return super().propose(context)

        config = _real_config()
        provider = SimulatedCodingProvider(
            _CORRECT_SOURCE,
            input_tokens=120,
            output_tokens=80,
        )
        sandbox = DeterministicSandboxStub()
        evaluator = CodingBenchmarkEvaluator(
            config.evaluation.model,
            config.evaluation.task_limits,
            _IMAGE_ID,
            provider=provider,
            sandbox=sandbox,
            artifact_store=ModelOutputArtifactStore.for_database(self.database),
        )
        strategy = RecordingStrategy()

        with SQLiteStore(self.database) as store:
            engine = EvolutionEngine(
                store,
                strategy=strategy,
                evaluator=evaluator,
                allow_real=True,
            )
            experiment_id = engine.create_experiment(config)
            with patch(
                "evoagent.evaluation.coding_benchmark.score_coding_task_source",
                wraps=score_coding_task_source,
            ) as scorer:
                checkpoint = engine.run(experiment_id)

            self.assertEqual(checkpoint.state.value, "completed")
            self.assertEqual(len(provider.requests), 2)
            requests = store.list_provider_requests(experiment_id)
            self.assertEqual(len(requests), 2)
            self.assertEqual([item.role.value for item in requests], ["train", "gate"])
            self.assertEqual(
                [item.candidate_id for item in requests],
                [
                    f"baseline-{experiment_id.removeprefix('experiment-')}",
                    f"candidate-{experiment_id.removeprefix('experiment-')}-g1-v1",
                ],
            )
            usage = summarize_usage(store.list_attempts(experiment_id), config, requests)
            self.assertEqual(usage.provider_requests, 2)
            self.assertEqual(usage.search.input_tokens, 120)
            self.assertEqual(usage.search.output_tokens, 80)
            self.assertEqual(usage.final_evaluation.input_tokens, 120)
            self.assertEqual(usage.final_evaluation.output_tokens, 80)
            self.assertEqual(usage.tokens_used_for_budget, 400)

            baseline_id = f"baseline-{experiment_id.removeprefix('experiment-')}"
            baseline_train = store.certification_for_candidate(
                experiment_id,
                baseline_id,
                EvaluationRole.TRAIN,
            )
            baseline_gate = store.certification_for_candidate(
                experiment_id,
                baseline_id,
                EvaluationRole.GATE,
            )
            self.assertIsNotNone(baseline_train)
            self.assertIsNotNone(baseline_gate)
            assert baseline_train is not None and baseline_gate is not None
            self.assertEqual(baseline_gate.score, 0.0)
            self.assertEqual(
                requests[0].attempt_id,
                baseline_train.evaluation.source_attempt_id,
            )
            train_result = baseline_train.evaluation.task_results[0]
            gate_result = baseline_gate.evaluation.task_results[0]
            self.assertEqual(train_result.tool_call_count, 1)
            self.assertEqual(gate_result.tool_call_count, 0)
            self.assertEqual(train_result.code_artifact_sha256, gate_result.code_artifact_sha256)
            self.assertEqual(
                gate_result.code_artifact_origin_attempt_id,
                baseline_train.evaluation.source_attempt_id,
            )
            self.assertEqual(
                gate_result.code_artifact_origin_task_id,
                "date-parse-v1-train",
            )
            artifact_store = ModelOutputArtifactStore.for_database(self.database)
            artifact_ref = artifact_store.put_source(_CORRECT_SOURCE)
            self.assertEqual(artifact_ref.digest, train_result.code_artifact_sha256)
            self.assertEqual(artifact_store.read_bytes(artifact_ref), _CORRECT_SOURCE.encode())

            gate_link = store._connection.execute(
                """
                SELECT m.candidate_id, m.attempt_id, m.task_id, m.role,
                    m.task_content_digest, m.provenance_json
                FROM certified_output_artifacts l
                JOIN model_output_artifacts m ON m.evidence_id = l.evidence_id
                WHERE l.receipt_digest = ?
                """,
                (baseline_gate.evaluation.receipt_digest,),
            ).fetchone()
            self.assertIsNotNone(gate_link)
            assert gate_link is not None
            provenance = json.loads(str(gate_link["provenance_json"]))
            self.assertEqual(gate_link["candidate_id"], baseline_id)
            self.assertEqual(
                gate_link["attempt_id"],
                baseline_gate.evaluation.source_attempt_id,
            )
            self.assertEqual(gate_link["task_id"], "date-parse-v1-gate")
            self.assertEqual(gate_link["role"], EvaluationRole.GATE.value)
            self.assertEqual(
                gate_link["task_content_digest"],
                baseline_gate.evaluation.task_results[0].task_content_digest,
            )
            self.assertEqual(provenance["candidate_generation"], 0)
            self.assertEqual(
                provenance["baseline_protocol"],
                BaselineProtocol.MODEL_GENERATED_SHARED_CONTEXT.value,
            )
            self.assertEqual(provenance["model"]["model_id"], config.evaluation.model.model_id)
            self.assertEqual(
                provenance["artifact_origin_attempt_id"],
                baseline_train.evaluation.source_attempt_id,
            )
            self.assertEqual(
                provenance["candidate_tree_digest"],
                store.get_candidate(baseline_id).version.tree_digest,
            )

            self.assertEqual(len(strategy.contexts), 1)
            self.assertIn("Example:", provider.requests[0][1])
            self.assertIn("Example:", provider.requests[1][1])
            self.assertEqual(provider.requests[0][1], provider.requests[1][1])
            context = strategy.contexts[0]
            self.assertEqual(context.training_feedback.passed_count, 1)
            self.assertEqual(context.training_feedback.task_count, 1)
            serialized_context = context.model_dump_json()
            self.assertNotIn('"role":"gate"', serialized_context)
            for hidden_case in ("1900-02-29", "2100-02-29", "20240101", "2024-2-09"):
                self.assertNotIn(hidden_case, serialized_context)
            self.assertNotIn("gate pass rate", serialized_context.lower())
            self.assertEqual(scorer.call_count, 3)
            scored_roles = [call.args[1].role for call in scorer.call_args_list]
            self.assertEqual(
                scored_roles,
                [EvaluationRole.TRAIN, EvaluationRole.GATE, EvaluationRole.GATE],
            )
            self.assertTrue(
                all(call.args[0] == _CORRECT_SOURCE for call in scorer.call_args_list)
            )

    def test_v2_freezes_shared_public_context_and_binds_evaluation_identity(self) -> None:

        payload = _real_config().model_dump(mode="python")
        evaluation_payload = payload["evaluation"]
        assert isinstance(evaluation_payload, dict)
        evaluation_payload["baseline_protocol"] = (
            BaselineProtocol.MODEL_GENERATED_SHARED_CONTEXT.value
        )
        config = ExperimentDefinition.model_validate(payload)
        provider = SimulatedCodingProvider(
            _CORRECT_SOURCE,
            input_tokens=120,
            output_tokens=80,
        )
        evaluator = CodingBenchmarkEvaluator(
            config.evaluation.model,
            config.evaluation.task_limits,
            _IMAGE_ID,
            provider=provider,
            sandbox=DeterministicSandboxStub(),
            artifact_store=ModelOutputArtifactStore.for_database(self.database),
            baseline_protocol=config.evaluation.baseline_protocol,
        )

        with SQLiteStore(self.database) as store:
            engine = EvolutionEngine(
                store,
                strategy=HillClimbStrategy(),
                evaluator=evaluator,
                allow_real=True,
            )
            experiment_id = engine.create_experiment(config)
            checkpoint = engine.run(experiment_id)
            self.assertEqual(checkpoint.state.value, "completed")
            self.assertEqual(len(provider.requests), 2)
            self.assertEqual(provider.requests[0][1], provider.requests[1][1])
            self.assertIsNotNone(checkpoint.evaluation_identity)
            self.assertIsNotNone(checkpoint.run_manifest)
            assert checkpoint.evaluation_identity is not None
            assert checkpoint.run_manifest is not None
            self.assertEqual(
                checkpoint.run_manifest.public_task_contexts,
                checkpoint.evaluation_identity.public_task_contexts,
            )
            frozen_context = checkpoint.run_manifest.public_task_contexts[0]
            self.assertEqual(
                frozen_context.function_signature,
                "def parse_date(value: str) -> str",
            )
            self.assertEqual(len(frozen_context.examples), 2)
            manifest_text = checkpoint.run_manifest.model_dump_json()
            for hidden_case in ("1900-02-29", "2100-02-29", "20240101", "2024-2-09"):
                self.assertNotIn(hidden_case, manifest_text)
            public_prompt = provider.requests[0][1]
            self.assertIn("Example: parse_date('2024-02-29') returns '2024-02-29'.", public_prompt)
            self.assertIn("Example: parse_date('2000-01-01') returns '2000-01-01'.", public_prompt)
            for hidden_case in ("1900-02-29", "2100-02-29", "20240101", "2024-2-09"):
                self.assertNotIn(hidden_case, public_prompt)

            baseline_id = f"baseline-{experiment_id.removeprefix('experiment-')}"
            baseline_train = store.certification_for_candidate(
                experiment_id, baseline_id, EvaluationRole.TRAIN
            )
            baseline_gate = store.certification_for_candidate(
                experiment_id, baseline_id, EvaluationRole.GATE
            )
            candidate = next(
                item.version
                for item in store.list_candidates(experiment_id)
                if item.version.generation == 1
            )
            candidate_gate = store.certification_for_candidate(
                experiment_id, candidate.candidate_id, EvaluationRole.GATE
            )
            assert baseline_train is not None and baseline_gate is not None
            assert candidate_gate is not None
            for certification in (baseline_train, baseline_gate, candidate_gate):
                self.assertEqual(certification.evaluation.receipt_version, 4)
                self.assertEqual(
                    certification.evaluation.evaluation_identity,
                    checkpoint.evaluation_identity,
                )
                self.assertEqual(
                    certification.evaluation.evaluation_identity.digest,
                    baseline_train.evaluation.evaluation_identity.digest,
                )
            artifact_row = store._connection.execute(
                "SELECT provenance_json FROM model_output_artifacts "
                "WHERE experiment_id = ? AND candidate_id = ? AND task_id = ?",
                (experiment_id, baseline_id, "date-parse-v1-train"),
            ).fetchone()
            assert artifact_row is not None
            artifact_provenance = json.loads(str(artifact_row["provenance_json"]))
            self.assertEqual(artifact_provenance["provenance_version"], 5)
            self.assertEqual(
                artifact_provenance["public_context_version"],
                "coding-public-context-v2",
            )
            self.assertEqual(
                artifact_provenance["evaluation_identity_digest"],
                baseline_train.evaluation.evaluation_identity.digest,
            )

            audit = replay_receipt(
                self.database,
                candidate_gate.evaluation.receipt_digest,
            )
            self.assertIn(audit.status, {"consistent", "unavailable"})
            self.assertEqual(len(provider.requests), 2)

            identity = baseline_train.evaluation.evaluation_identity
            assert identity is not None
            mismatched_identity = identity.model_copy(
                update={"digest": "sha256:" + "b" * 64}
            )
            with patch(
                "evoagent.evaluation.scorer_identity.build_evaluation_identity",
                return_value=mismatched_identity,
            ):
                mismatch_audit = replay_receipt(
                    self.database,
                    candidate_gate.evaluation.receipt_digest,
                )
            self.assertIn(mismatch_audit.status, {"consistent", "unavailable"})
            self.assertNotEqual(
                mismatch_audit.reason,
                "evaluation_identity_does_not_match_working_tree",
            )
            self.assertEqual(len(provider.requests), 2)

    def test_missing_isolation_refuses_before_any_attempt(self) -> None:
        class MissingSandbox(DeterministicSandboxStub):
            def smoke(self) -> SandboxSmokeReport:
                raise DockerUnavailableError("local Docker engine unavailable")

        sandbox = MissingSandbox()
        evaluator = CodingBenchmarkEvaluator(
            _real_config().evaluation.model,
            _real_config().evaluation.task_limits,
            _IMAGE_ID,
            provider=SimulatedCodingProvider(_CORRECT_SOURCE),
            sandbox=sandbox,
        )
        with SQLiteStore(self.database) as store:
            experiment_id = EvolutionEngine(store).create_experiment(_real_config())
            with self.assertRaises(DockerUnavailableError):
                EvolutionEngine(store, evaluator=evaluator, allow_real=True).run(experiment_id)
            self.assertEqual(store.list_attempts(experiment_id), ())

    def test_provider_failure_cannot_retry_past_three_attempt_budget(self) -> None:
        diagnostic_record = ProviderFailureDiagnostic(
            "http_error",
            "provider_http_response",
            429,
        ).to_record()
        persisted_diagnostic = f"model_output_status=provider_failed; {diagnostic_record}"

        class FailingProvider:
            def __init__(self) -> None:
                self.requests: list[tuple[str, str]] = []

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
                if len(self.requests) == 1:
                    return ProviderToolCall(
                        name="submit_code",
                        arguments=json.dumps({"source": _CORRECT_SOURCE}),
                        input_tokens=120,
                        output_tokens=80,
                    )
                raise ProviderResponseError(
                    "simulated transient provider failure",
                    diagnostic=ProviderFailureDiagnostic(
                        "http_error",
                        "provider_http_response",
                        429,
                    ),
                )

        config = _real_config()
        provider = FailingProvider()
        evaluator = CodingBenchmarkEvaluator(
            config.evaluation.model,
            config.evaluation.task_limits,
            _IMAGE_ID,
            provider=provider,
            sandbox=DeterministicSandboxStub(),
            artifact_store=ModelOutputArtifactStore.for_database(self.database),
        )
        with SQLiteStore(self.database) as store:
            experiment_id = EvolutionEngine(store).create_experiment(config)
            job = _enqueue(store, experiment_id)
            worker = PersistentWorker(
                store,
                worker_id="m6-provider-failure-worker",
                allow_real=True,
                evaluator_factory=lambda _config, _artifact_store: evaluator,
            )
            self.assertEqual(worker.poll_once(), job.job_id)

            attempts = store.list_attempts(experiment_id)
            self.assertEqual(len(attempts), 3)
            self.assertEqual(
                [attempt.status.value for attempt in attempts],
                ["completed", "completed", "failed"],
            )
            self.assertEqual(len(provider.requests), 2)
            request_records = store.list_provider_requests(experiment_id)
            self.assertEqual(len(request_records), 2)
            self.assertEqual(
                [request.status.value for request in request_records],
                ["succeeded", "failed"],
            )
            self.assertEqual(request_records[0].input_tokens, 120)
            self.assertEqual(request_records[0].output_tokens, 80)
            self.assertEqual(request_records[1].http_status, 429)
            failed_job = store.get_job(job.job_id)
            checkpoint = store.get_experiment(experiment_id)
            self.assertEqual(failed_job.status.value, "failed")
            self.assertEqual(failed_job.error, persisted_diagnostic)
            attempt_row = store._connection.execute(
                "SELECT error FROM evaluation_attempts WHERE attempt_id = ?",
                (attempts[-1].attempt_id,),
            ).fetchone()
            self.assertIsNotNone(attempt_row)
            self.assertEqual(attempt_row["error"], persisted_diagnostic)
            self.assertEqual(checkpoint.state.value, "failed")
            self.assertIn(persisted_diagnostic, checkpoint.last_error or "")
            self.assertNotIn(_SECRET, failed_job.error or "")

    def test_worker_persists_tool_call_results_and_api_never_exposes_secret_or_gate_data(
        self,
    ) -> None:
        provider = SimulatedCodingProvider(_CORRECT_SOURCE)
        sandbox = DeterministicSandboxStub()
        config = _real_config()
        evaluator = CodingBenchmarkEvaluator(
            config.evaluation.model,
            config.evaluation.task_limits,
            _IMAGE_ID,
            provider=provider,
            sandbox=sandbox,
            artifact_store=ModelOutputArtifactStore.for_database(self.database),
        )
        with SQLiteStore(self.database) as store:
            experiment_id = EvolutionEngine(store).create_experiment(config)
            job = _enqueue(store, experiment_id)
            worker = PersistentWorker(
                store,
                worker_id="m6-offline-worker",
                allow_real=True,
                evaluator_factory=lambda _config, _artifact_store: evaluator,
            )
            with patch.dict(os.environ, {"EVOAGENT_PROVIDER_API_KEY": _SECRET}):
                self.assertEqual(worker.poll_once(), job.job_id)
            self.assertEqual(store.get_job(job.job_id).status.value, "completed")
            gate = store.certification_for_candidate(
                experiment_id,
                f"candidate-{experiment_id.removeprefix('experiment-')}-g1-v1",
                EvaluationRole.GATE,
            )
            self.assertIsNotNone(gate)
            attempts = store.list_attempts(experiment_id)
            self.assertEqual(len(attempts), 3)
            assert gate is not None
            baseline_gate = store.certification_for_candidate(
                experiment_id,
                f"baseline-{experiment_id.removeprefix('experiment-')}",
                EvaluationRole.GATE,
            )
            self.assertIsNotNone(baseline_gate)
            assert baseline_gate is not None
            missing_source_audit = replay_receipt(
                self.database,
                baseline_gate.evaluation.receipt_digest,
                sandbox_factory=lambda _config: DeterministicSandboxStub(),
            )
            self.assertEqual(missing_source_audit.status, "unavailable")
            self.assertEqual(
                missing_source_audit.reason,
                "source_bundle_replay_does_not_accept_worktree_injections",
            )
            baseline_train = store.certification_for_candidate(
                experiment_id,
                f"baseline-{experiment_id.removeprefix('experiment-')}",
                EvaluationRole.TRAIN,
            )
            assert baseline_train is not None
            baseline_result = baseline_train.evaluation.task_results[0]
            baseline_gate_result = baseline_gate.evaluation.task_results[0]
            self.assertEqual(baseline_result.tool_call_count, 1)
            self.assertEqual(baseline_gate_result.tool_call_count, 0)
            self.assertEqual(
                baseline_result.code_artifact_id,
                baseline_gate_result.code_artifact_id,
            )
            self.assertEqual(
                baseline_gate_result.code_artifact_origin_attempt_id,
                baseline_train.evaluation.source_attempt_id,
            )
            result = gate.evaluation.task_results[0]
            artifact_evidence = store._connection.execute(
                """
                SELECT m.*, l.receipt_digest AS linked_receipt_digest
                FROM certified_output_artifacts l
                JOIN model_output_artifacts m ON m.evidence_id = l.evidence_id
                WHERE l.receipt_digest = ?
                """,
                (gate.evaluation.receipt_digest,),
            ).fetchone()
            self.assertIsNotNone(artifact_evidence)
            assert artifact_evidence is not None
            provenance = json.loads(artifact_evidence["provenance_json"])
            candidate_id = f"candidate-{experiment_id.removeprefix('experiment-')}-g1-v1"
            candidate_git = store.get_candidate_git_snapshot(candidate_id)
            self.assertIsNotNone(candidate_git)
            assert candidate_git is not None
            self.assertEqual(provenance["candidate_commit_id"], candidate_git.commit_id)
            self.assertEqual(provenance["task_digest"], result.task_content_digest)
            self.assertEqual(provenance["scorer_version"], "evoagent-coding-benchmark-v1")
            self.assertEqual(
                artifact_evidence["linked_receipt_digest"],
                gate.evaluation.receipt_digest,
            )
            with self.assertRaises(sqlite3.IntegrityError):
                store._connection.execute(
                    """
                    INSERT INTO certified_output_artifacts (
                        evaluation_key, evidence_id, receipt_digest, artifact_id,
                        artifact_sha256, task_id, attempt_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        gate.evaluation.evaluation_key,
                        artifact_evidence["evidence_id"],
                        gate.evaluation.receipt_digest,
                        artifact_evidence["artifact_id"],
                        artifact_evidence["artifact_sha256"],
                        "other-task",
                        gate.evaluation.source_attempt_id,
                    ),
                )
            self.assertIsNone(result.input_tokens)
            self.assertIsNone(result.output_tokens)
            self.assertIsNone(result.cost_usd)
            self.assertEqual(result.outcome, TaskOutcome.FAIL)
            self.assertEqual(result.tool_call_count, 1)
            self.assertIsNotNone(result.model_response_digest)
            self.assertIsNotNone(result.code_artifact_id)
            self.assertIsNotNone(result.code_artifact_sha256)
            self.assertEqual(sandbox.calls[-1][0], _CORRECT_SOURCE)
            artifact_store = ModelOutputArtifactStore.for_database(self.database)
            artifact_ref = artifact_store.put_source(_CORRECT_SOURCE)
            self.assertEqual(artifact_ref.artifact_id, result.code_artifact_id)
            self.assertEqual(artifact_store.read_bytes(artifact_ref), _CORRECT_SOURCE.encode())
            self.assertNotIn(_SECRET.encode(), self.database.read_bytes())
            self.assertNotIn(_SECRET.encode(), artifact_store.read_bytes(artifact_ref))
            self.assertEqual(gate.evaluation.receipt_version, 4)
            self.assertIsNotNone(gate.evaluation.evaluation_identity)
            result_before_audit = self.database.read_bytes()
            audit = replay_receipt(
                self.database,
                gate.evaluation.receipt_digest,
            )
            self.assertIn(audit.status, {"consistent", "unavailable"})
            if audit.status == "consistent":
                self.assertEqual(audit.original_score, 0.0)
                self.assertEqual(audit.replayed_score, 0.0)
            self.assertEqual(self.database.read_bytes(), result_before_audit)
            cli_output = StringIO()
            with patch(
                "evoagent.evaluation.offline_replay.DockerSandbox",
                return_value=DeterministicSandboxStub(),
            ), redirect_stdout(cli_output):
                cli_status = cli_main(
                    [
                        "audit-score",
                        "--db",
                        str(self.database),
                        "--receipt-digest",
                        gate.evaluation.receipt_digest,
                    ]
                )
            self.assertIn(cli_status, {0, 1}, cli_output.getvalue())
            self.assertIn(
                json.loads(cli_output.getvalue())["status"],
                {"consistent", "unavailable"},
            )
            wrong_image_audit = replay_receipt(
                self.database,
                gate.evaluation.receipt_digest,
                sandbox_factory=lambda _config: _WrongImageSandbox(),
            )
            self.assertEqual(wrong_image_audit.status, "unavailable")
            with patch(
                "evoagent.evaluation.offline_replay.coding_task_digest",
                return_value="sha256:" + "b" * 64,
            ):
                wrong_task_audit = replay_receipt(
                    self.database,
                    gate.evaluation.receipt_digest,
                    sandbox_factory=lambda _config: DeterministicSandboxStub(),
                )
            self.assertEqual(wrong_task_audit.status, "unavailable")
            artifact_path = artifact_store.root / artifact_ref.storage_path
            artifact_path.write_bytes(_CORRECT_SOURCE.encode() + b"# tampered\n")
            with self.assertRaises(ModelOutputArtifactIntegrityError):
                artifact_store.read_bytes(artifact_ref)
            tampered_audit = replay_receipt(
                self.database,
                gate.evaluation.receipt_digest,
            )
            self.assertEqual(tampered_audit.status, "inconsistent")
            self.assertEqual(len(provider.requests), 2)
            provider_requests = store.list_provider_requests(experiment_id)
            self.assertEqual(len(provider_requests), 2)
            self.assertEqual(
                [item.role for item in provider_requests],
                [EvaluationRole.TRAIN, EvaluationRole.GATE],
            )
            self.assertEqual(
                [item.candidate_id for item in provider_requests],
                [
                    f"baseline-{experiment_id.removeprefix('experiment-')}",
                    f"candidate-{experiment_id.removeprefix('experiment-')}-g1-v1",
                ],
            )
            self.assertTrue(
                all(item.status.value == "succeeded" for item in provider_requests)
            )
            usage = summarize_usage(attempts, config, provider_requests)
            self.assertEqual(usage.provider_requests, 2)
            expected_reserved_tokens = sum(
                request.input_token_reserve + request.output_token_limit
                for request in provider_requests
                if request.input_token_reserve is not None
                and request.output_token_limit is not None
            )
            self.assertEqual(usage.tokens_used_for_budget, expected_reserved_tokens)
            self.assertEqual(
                usage.search.reserved_tokens + usage.final_evaluation.reserved_tokens,
                expected_reserved_tokens,
            )
            self.assertIsNone(usage.search.input_tokens)
            self.assertIsNone(usage.search.output_tokens)
            self.assertIsNone(usage.search.cost_usd)
            serialized_prompt = json.dumps(provider.requests)
            for hidden in ("1900-02-29", "2100-02-29", "20240101", "2024-2-09"):
                self.assertNotIn(hidden, serialized_prompt)
            self.assertEqual(store.list_train_lessons(experiment_id), ())

        raw_database = self.database.read_bytes()
        for protected in (
            _SECRET,
            _CORRECT_SOURCE,
            b"1900-02-29",
            b"2100-02-29",
            b"20240101",
        ):
            encoded = protected.encode() if isinstance(protected, str) else protected
            self.assertNotIn(encoded, raw_database)

        with TestClient(create_app(self.database)) as client:
            urls = (
                "/api/v1/experiments",
                f"/api/v1/experiments/{experiment_id}",
                f"/api/v1/runs/{experiment_id}",
                f"/api/v1/runs/{experiment_id}/tasks",
                f"/api/v1/runs/{experiment_id}/export?format=json",
                f"/api/v1/runs/{experiment_id}/export?format=csv",
            )
            responses = tuple(client.get(url) for url in urls)
        for response in responses:
            self.assertEqual(response.status_code, 200, response.text)
            self.assertNotIn(_SECRET, response.text)
            self.assertNotIn("def parse_date", response.text)
            self.assertNotIn("provider.example.invalid", response.text)
            self.assertNotIn("1900-02-29", response.text)
        task_view = responses[3].json()["data"]
        gate_candidate_row = next(
            row
            for row in task_view
            if row["candidate_id"].startswith("candidate-") and row["role"] == "gate"
        )
        self.assertEqual(gate_candidate_row["tool_call_count"], 1)
        self.assertIsNotNone(gate_candidate_row["model_response_digest"])


class ModelOutputArtifactStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = TemporaryDirectory(prefix="model-output-artifacts-")
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name) / "db.sqlite3.artifacts"
        self.store = ModelOutputArtifactStore(self.root)

    def test_content_addressed_save_is_idempotent_and_reads_verified_bytes(self) -> None:
        source = "def answer(value):\n    return value\n"
        first = self.store.put_source(source)
        second = self.store.put_source(source)

        self.assertEqual(first, second)
        self.assertEqual(first.digest, "sha256:" + hashlib.sha256(source.encode()).hexdigest())
        self.assertEqual(self.store.read_bytes(first), source.encode("utf-8"))

    def test_digest_mismatch_and_path_like_digest_are_rejected(self) -> None:
        reference = self.store.put_source("def answer():\n    return 1\n")
        with self.assertRaises(ModelOutputArtifactIntegrityError):
            self.store.read_bytes(
                replace(reference, digest="sha256:" + "0" * 64)
            )
        with self.assertRaises(ValueError):
            self.store.storage_path_for_digest("sha256:../" + "0" * 60)

    def test_existing_content_addressed_path_is_never_replaced_with_different_bytes(self) -> None:
        class FixedHash:
            def hexdigest(self) -> str:
                return "c" * 64

        with patch("evoagent.storage.model_artifacts.hashlib.sha256", return_value=FixedHash()):
            reference = self.store.put_bytes(b"first immutable source")
            with self.assertRaises(ModelOutputArtifactIntegrityError):
                self.store.put_bytes(b"different source")
        path = self.root / reference.storage_path
        self.assertEqual(path.read_bytes(), b"first immutable source")

    def test_interrupted_atomic_publish_is_not_visible_and_retry_recovers(self) -> None:
        source = "def answer():\n    return 'after restart'\n"
        publish_function = "os.rename" if os.name == "nt" else "os.link"
        with patch(
            f"evoagent.storage.model_artifacts.{publish_function}",
            side_effect=OSError("simulated process storage failure"),
        ):
            with self.assertRaises(ModelOutputArtifactPersistenceError):
                self.store.put_source(source)

        digest = "sha256:" + hashlib.sha256(source.encode()).hexdigest()
        target = self.root / ModelOutputArtifactStore.storage_path_for_digest(digest)
        self.assertFalse(target.exists())
        restarted = ModelOutputArtifactStore(self.root)
        recovered = restarted.put_source(source)
        self.assertEqual(restarted.read_bytes(recovered), source.encode())

    def test_modified_artifact_is_rejected_after_restart(self) -> None:
        reference = self.store.put_source("def answer():\n    return 2\n")
        path = self.root / reference.storage_path
        path.write_bytes(b"def answer():\n    return 3\n")
        restarted = ModelOutputArtifactStore(self.root)
        with self.assertRaises(ModelOutputArtifactIntegrityError):
            restarted.read_bytes(reference)

    def test_symlink_prefix_is_rejected_when_host_permissions_allow(self) -> None:
        outside = self.root.parent / "outside-artifact-root"
        outside.mkdir()
        sha_directory = self.root / "sha256"
        sha_directory.mkdir(parents=True)
        digest = "sha256:" + hashlib.sha256(b"source").hexdigest()
        prefix_directory = sha_directory / digest.removeprefix("sha256:")[:2]
        try:
            os.symlink(outside, prefix_directory, target_is_directory=True)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"symlink creation is unavailable: {type(exc).__name__}")

        artifact_reference = ModelOutputArtifactRef(
            artifact_id=f"artifact-{digest.removeprefix('sha256:')}",
            digest=digest,
            byte_length=6,
            storage_path=ModelOutputArtifactStore.storage_path_for_digest(digest),
        )
        with self.assertRaises(ModelOutputArtifactIntegrityError):
            self.store.read_bytes(artifact_reference)

    def test_empty_invalid_utf8_and_oversized_sources_have_explicit_errors(self) -> None:
        with self.assertRaises(ModelOutputArtifactError):
            self.store.put_source("  \n")
        with self.assertRaises(ModelOutputArtifactError):
            self.store.put_bytes(b"\xff")
        limited = ModelOutputArtifactStore(self.root / "limited", max_artifact_bytes=8)
        with self.assertRaises(ModelOutputArtifactError):
            limited.put_source("x" * 9)


class GeneratedSourceValidationTests(unittest.TestCase):
    def test_empty_response_and_invalid_python_are_rejected_before_storage(self) -> None:
        empty_call = ProviderToolCall(
            name="submit_code",
            arguments=json.dumps({"source": " \n"}),
        )
        with self.assertRaises(EvaluationExecutionError) as empty_error:
            _solution_from_tool_call(empty_call, 100_000)
        self.assertEqual(
            empty_error.exception.diagnostic_record,
            "model_output_status=empty_response",
        )

        invalid_source = _solution_from_tool_call(
            ProviderToolCall(
                name="submit_code",
                arguments=json.dumps({"source": "def broken(:\n pass"}),
            ),
            100_000,
        )
        with self.assertRaises(EvaluationExecutionError) as invalid_error:
            _validate_python_source(invalid_source)
        self.assertEqual(
            invalid_error.exception.diagnostic_record,
            "model_output_status=invalid_code",
        )


class DockerCodingTaskRunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.sandbox = DockerSandbox(
            "python:3.12-slim-bookworm",
            limits=SandboxLimits(runtime_seconds=2),
            required_image_id=_IMAGE_ID,
        )

    def test_task_command_is_restricted_and_does_not_mount_or_forward_secrets(self) -> None:
        endpoint = "npipe:////./pipe/dockerDesktopLinuxEngine"
        command = self.sandbox._task_command(_IMAGE_ID, "evoagent-task-test", endpoint)
        for option in (
            "--network=none",
            "--user=65532:65532",
            "--read-only",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges:true",
            "--pids-limit=16",
            "--memory=134217728",
            "--memory-swap=134217728",
            "--cpus=0.5",
            "--pull=never",
        ):
            self.assertIn(option, command)
        self.assertNotIn("--mount", command)
        self.assertNotIn("--env", command)
        self.assertNotIn("-v", command)
        self.assertIn("--interactive", command)
        self.assertNotIn("/var/run/docker.sock", " ".join(command))

    def test_timeout_result_still_forces_container_cleanup(self) -> None:
        endpoint = "npipe:////./pipe/dockerDesktopLinuxEngine"
        with patch.object(self.sandbox, "_require_local_docker_endpoint", return_value=endpoint):
            with patch.object(self.sandbox, "_resolve_local_image", return_value=_IMAGE_ID):
                with patch.dict(os.environ, {"EVOAGENT_PROVIDER_API_KEY": _SECRET}):
                    with patch(
                        "evoagent.runtime.sandbox.subprocess.run",
                        side_effect=[
                            subprocess.TimeoutExpired(["docker", "run"], 2),
                            subprocess.CompletedProcess(["docker", "rm"], 0, b"", b""),
                        ],
                    ) as run:
                        result = self.sandbox.run_callable(
                            source="def parse(value): return value",
                            function_name="parse",
                            argument="visible input",
                            image_digest=_IMAGE_ID,
                            timeout_seconds=1,
                        )
        self.assertEqual(result.status, "timeout")
        self.assertEqual(run.call_count, 2)
        self.assertEqual(run.call_args_list[1].args[0][2:4], ["rm", "--force"])
        self.assertNotIn("EVOAGENT_PROVIDER_API_KEY", run.call_args_list[0].kwargs["env"])
        self.assertNotIn(_SECRET, run.call_args_list[0].kwargs["env"].values())

    def test_cleanup_treats_an_already_removed_container_as_clean(self) -> None:
        with patch(
            "evoagent.runtime.sandbox.subprocess.run",
            return_value=subprocess.CompletedProcess(
                ["docker", "rm"],
                1,
                b"",
                b"Error: No such container: evoagent-task-test",
            ),
        ) as run:
            self.sandbox._remove_container("evoagent-task-test", "npipe:////./pipe/docker")
        self.assertTrue(run.call_args.kwargs["capture_output"])

    def test_cleanup_fails_closed_when_docker_executable_disappears(self) -> None:
        with patch(
            "evoagent.runtime.sandbox.subprocess.run",
            side_effect=FileNotFoundError("docker executable unavailable"),
        ):
            with self.assertRaisesRegex(
                DockerUnavailableError, "cleanup could not be verified"
            ):
                self.sandbox._remove_container("evoagent-task-test", "npipe:////./pipe/docker")

    def test_cleanup_fails_closed_when_engine_cannot_confirm_removal(self) -> None:
        with patch(
            "evoagent.runtime.sandbox.subprocess.run",
            return_value=subprocess.CompletedProcess(
                ["docker", "rm"],
                1,
                b"",
                b"failed to connect to the Docker API",
            ),
        ):
            with self.assertRaisesRegex(
                DockerUnavailableError, "cleanup could not be verified"
            ):
                self.sandbox._remove_container("evoagent-task-test", "npipe:////./pipe/docker")

    def test_real_local_container_executes_only_when_engine_is_available(self) -> None:
        if shutil.which("docker") is None:
            self.skipTest("Docker CLI is unavailable")
        sandbox = DockerSandbox(
            "python:3.12-slim-bookworm",
            required_image_id=_PINNED_M6_IMAGE_ID,
        )
        try:
            sandbox.smoke()
        except DockerUnavailableError as exc:
            self.skipTest(f"local Docker engine/image unavailable: {exc}")
        result = DockerSandbox(
            "python:3.12-slim-bookworm",
            limits=SandboxLimits(runtime_seconds=2),
            required_image_id=_PINNED_M6_IMAGE_ID,
        ).run_callable(
            source="def uppercase(value): return value.upper()",
            function_name="uppercase",
            argument="offline",
            image_digest=_PINNED_M6_IMAGE_ID,
            timeout_seconds=2,
        )
        self.assertEqual(result.status, "returned")
        self.assertEqual(result.value, "OFFLINE")

    def test_real_timed_out_task_forces_container_cleanup(self) -> None:
        if shutil.which("docker") is None:
            self.skipTest("Docker CLI is unavailable")
        probe = DockerSandbox(
            "python:3.12-slim-bookworm",
            required_image_id=_PINNED_M6_IMAGE_ID,
        )
        try:
            probe.smoke()
        except DockerUnavailableError as exc:
            self.skipTest(f"local Docker engine/image unavailable: {exc}")

        container_name = "evoagent-task-00000000000000000000000000000001"
        sandbox = DockerSandbox(
            "python:3.12-slim-bookworm",
            limits=SandboxLimits(runtime_seconds=2),
            required_image_id=_PINNED_M6_IMAGE_ID,
        )
        endpoint = sandbox._require_local_docker_endpoint()
        with patch(
            "evoagent.runtime.sandbox.uuid.uuid4", return_value=UUID(int=1)
        ):
            with patch(
                "evoagent.runtime.sandbox.subprocess.run", wraps=subprocess.run
            ) as docker_run:
                result = sandbox.run_callable(
                    source="while True:\n    pass\ndef parse(value): return value\n",
                    function_name="parse",
                    argument="timeout",
                    image_digest=_PINNED_M6_IMAGE_ID,
                    timeout_seconds=1,
                )

        self.assertEqual(result.status, "timeout")
        commands = [call.args[0] for call in docker_run.call_args_list]
        self.assertTrue(
            any(command[2:4] == ["rm", "--force"] for command in commands)
        )
        remaining = subprocess.run(
            [
                sandbox.docker_executable,
                f"--host={endpoint}",
                "ps",
                "-a",
                "--filter",
                f"name={container_name}",
                "--format",
                "{{.Names}}",
            ],
            check=False,
            shell=False,
            capture_output=True,
            timeout=5,
            env=_docker_environment(),
        )
        self.assertEqual(remaining.returncode, 0)
        self.assertEqual(remaining.stdout.strip(), b"")

    def test_direct_real_engine_run_requires_frozen_worker_context(self) -> None:
        config = load_config(
            Path(__file__).resolve().parents[1]
            / "configs"
            / "m6-date-parse-hc-smoke.yaml"
        )
        image_reference = config.evaluation.runtime.container_image
        assert image_reference is not None
        self.assertEqual(config.evaluation.runtime.container_image_digest, _PINNED_M6_IMAGE_ID)
        provider = SimulatedCodingProvider(_CORRECT_SOURCE)

        with TemporaryDirectory(prefix="m6-direct-engine-guard-") as directory:
            database = Path(directory) / "guard.sqlite3"
            with SQLiteStore(database) as store:
                evaluator = CodingBenchmarkEvaluator(
                    config.evaluation.model,
                    config.evaluation.task_limits,
                    _PINNED_M6_IMAGE_ID,
                    provider=provider,
                    sandbox=DockerSandbox(
                        image_reference,
                        required_image_id=_PINNED_M6_IMAGE_ID,
                    ),
                    artifact_store=ModelOutputArtifactStore.for_database(database),
                    baseline_protocol=config.evaluation.baseline_protocol,
                )
                engine = EvolutionEngine(store, evaluator=evaluator, allow_real=True)
                experiment_id = engine.create_experiment(config)

                with self.assertRaises(EvaluationIdentityMismatchError):
                    engine.run(experiment_id)

                checkpoint = store.get_experiment(experiment_id)
                self.assertEqual(checkpoint.state.value, "failed")
                self.assertEqual(store.list_attempts(experiment_id), ())
                self.assertEqual(store.count_provider_requests(experiment_id), 0)
                self.assertEqual(store.certification_count(experiment_id), 0)
                self.assertEqual(provider.requests, [])


if __name__ == "__main__":
    unittest.main()
