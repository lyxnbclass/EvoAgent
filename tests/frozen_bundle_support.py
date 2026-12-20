"""Temporary source-bundle fixtures for isolated REAL Worker tests."""

from __future__ import annotations

import shutil
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from evoagent.storage.source_bundle import SourceBundlePayload, SourceBundleStore

_ROOT = Path(__file__).resolve().parents[1]

_MOCK_ADAPTER = r'''from __future__ import annotations

import datetime
import json
import os
import re
import stat
import subprocess
import sys
import time
from pathlib import Path

from evoagent.core.contracts import BaselineProtocol, ModelProfile, TaskLimits
from evoagent.evaluation.coding_benchmark import CodingBenchmarkEvaluator
from evoagent.runtime.provider import (
    ProviderFailureDiagnostic,
    ProviderResponseError,
    ProviderToolCall,
)
from evoagent.runtime.sandbox import SandboxCallResult, SandboxSmokeReport

_SIMPLE_SOURCE = """def parse_date(value: str) -> str:
    return value
"""
_VALID_SOURCE = """from datetime import date
import re

def parse_date(value: str) -> str:
    if not isinstance(value, str) or re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) is None:
        raise ValueError
    return date.fromisoformat(value).isoformat()
"""


class MockCodingProvider:
    def __init__(self) -> None:
        self.calls = 0

    def validate_ready(self) -> None:
        hold = os.environ.get("EVOAGENT_TEST_HOLD_VALIDATION_FILE")
        if hold:
            Path(os.environ["EVOAGENT_TEST_VALIDATION_STARTED_FILE"]).write_text(
                str(os.getpid()), encoding="ascii"
            )
            _wait_for_test_release(hold)
        return None

    def request_tool_call(self, *, system_prompt: str, user_prompt: str,
                          timeout_seconds: float) -> ProviderToolCall:
        del system_prompt, user_prompt, timeout_seconds
        self.calls += 1
        provider_pid_file = os.environ.get("EVOAGENT_TEST_PROVIDER_PID_FILE")
        if provider_pid_file:
            Path(provider_pid_file).write_text(str(os.getpid()), encoding="ascii")
        grandchild_pid_file = os.environ.get("EVOAGENT_TEST_GRANDCHILD_PID_FILE")
        if grandchild_pid_file:
            grandchild = subprocess.Popen(
                [sys.executable, "-c", "import time; time.sleep(120)"]
            )
            Path(grandchild_pid_file).write_text(str(grandchild.pid), encoding="ascii")
        hold = os.environ.get("EVOAGENT_TEST_HOLD_PROVIDER_FILE")
        if hold:
            Path(os.environ["EVOAGENT_TEST_PROVIDER_STARTED_FILE"]).write_text(
                str(os.getpid()), encoding="ascii"
            )
            _wait_for_test_release(hold)
        fail_at = int(os.environ.get("EVOAGENT_TEST_MOCK_FAIL_AT", "0"))
        if fail_at == self.calls:
            raise ProviderResponseError(
                "simulated provider failure",
                diagnostic=ProviderFailureDiagnostic("http_error", "provider_http_response", 429),
            )
        if os.environ.get("EVOAGENT_TEST_CORRUPT_BUNDLE_AFTER_REQUEST") == "1":
            bundle_path = Path(os.environ["EVOAGENT_SOURCE_BUNDLE_PATH"])
            bundle_path.chmod(stat.S_IWRITE)
            bundle_bytes = bundle_path.read_bytes()
            bundle_path.write_bytes(bundle_bytes[:-1] + b"x")
        source = _SIMPLE_SOURCE if self.calls == 1 else _VALID_SOURCE
        return ProviderToolCall(
            name="submit_code",
            arguments=json.dumps({"source": source}),
            input_tokens=120,
            output_tokens=80,
        )


class MockCodingSandbox:
    def __init__(self, image_reference: str, *, required_image_id: str | None = None,
                 limits: object | None = None) -> None:
        del limits
        self.image_reference = image_reference
        self.image_id = required_image_id or ("sha256:" + "a" * 64)

    def smoke(self) -> SandboxSmokeReport:
        return SandboxSmokeReport(
            image_reference=self.image_reference,
            image_id=self.image_id,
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

    @staticmethod
    def run_callable(*, source: str, function_name: str, argument: object,
                     image_digest: str, timeout_seconds: float,
                     max_payload_bytes: int = 100_000) -> SandboxCallResult:
        del function_name, image_digest, timeout_seconds, max_payload_bytes
        hold = os.environ.get("EVOAGENT_TEST_HOLD_SCORE_FILE")
        if hold:
            Path(os.environ["EVOAGENT_TEST_SCORE_STARTED_FILE"]).write_text(
                str(os.getpid()), encoding="ascii"
            )
            _wait_for_test_release(hold)
        if "re.fullmatch" not in source or not isinstance(argument, str):
            return SandboxCallResult(status="returned", value=argument)
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", argument) is None:
            return SandboxCallResult(status="raised", exception_type="ValueError")
        try:
            value = datetime.date.fromisoformat(argument).isoformat()
        except ValueError:
            return SandboxCallResult(status="raised", exception_type="ValueError")
        return SandboxCallResult(status="returned", value=value)


def _wait_for_test_release(path: str) -> None:
    deadline = time.monotonic() + 45
    while not Path(path).exists() and time.monotonic() < deadline:
        time.sleep(0.025)


def build_real_evaluator(profile: ModelProfile, task_limits: TaskLimits,
                         image_reference: str, image_digest: str,
                         artifact_store: object | None,
                         baseline_protocol: BaselineProtocol) -> CodingBenchmarkEvaluator:
    return CodingBenchmarkEvaluator(
        profile,
        task_limits,
        image_digest,
        provider=MockCodingProvider(),
        sandbox=MockCodingSandbox(image_reference, required_image_id=image_digest),
        artifact_store=artifact_store,
        baseline_protocol=baseline_protocol,
    )
'''


def prepare_mock_source_bundle(
    root: str | Path,
    database: str | Path,
    *,
    mutate_worktree_before_receipt_insert: bool = False,
) -> tuple[Path, SourceBundlePayload]:
    """Copy first-party sources, add a local provider double, and publish the ZIP."""
    project_root = Path(root).resolve()
    source_root = project_root / "source-tree"
    shutil.copytree(
        _ROOT / "evoagent",
        source_root / "evoagent",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    package_root = source_root / "evoagent"
    (package_root / "_frozen_test_adapter.py").write_text(
        _MOCK_ADAPTER,
        encoding="utf-8",
    )
    benchmark = package_root / "evaluation" / "coding_benchmark.py"
    benchmark.write_text(
        benchmark.read_text(encoding="utf-8")
        + "\n\n"
        + "def build_real_evaluator(profile, task_limits, image_reference, image_digest, "
        + "artifact_store, baseline_protocol):\n"
        + "    from evoagent._frozen_test_adapter import build_real_evaluator as factory\n"
        + "    return factory(profile, task_limits, image_reference, image_digest, "
        + "artifact_store, baseline_protocol)\n",
        encoding="utf-8",
    )
    engine = package_root / "core" / "engine.py"
    engine.write_text(
        engine.read_text(encoding="utf-8")
        + "\n\n"
        + "_production_candidate_root_for_database = _candidate_repository_root_for_database\n"
        + "def _candidate_repository_root_for_database(database_path):\n"
        + "    test_root = __import__('os').environ.get('EVOAGENT_TEST_CANDIDATE_ROOT')\n"
        + "    if test_root:\n"
        + "        return Path(test_root)\n"
        + "    return _production_candidate_root_for_database(database_path)\n",
        encoding="utf-8",
    )
    replay = package_root / "evaluation" / "offline_replay.py"
    replay.write_text(
        replay.read_text(encoding="utf-8")
        + "\n\nfrom evoagent._frozen_test_adapter import MockCodingSandbox as DockerSandbox\n",
        encoding="utf-8",
    )
    worker = package_root / "worker.py"
    worker.write_text(
        worker.read_text(encoding="utf-8")
        + "\n\n"
        + "from evoagent.runtime.sandbox import DockerSandbox as _TestDockerSandbox\n"
        + "def _test_cleanup_job_containers(self, experiment_id, job_id):\n"
        + "    del self, experiment_id, job_id\n"
        + "    marker = __import__('os').environ.get('EVOAGENT_TEST_CLEANUP_MARKER')\n"
        + "    if marker:\n"
        + "        __import__('pathlib').Path(marker).write_text('verified', encoding='ascii')\n"
        + "_TestDockerSandbox.cleanup_job_containers = _test_cleanup_job_containers\n",
        encoding="utf-8",
    )
    if mutate_worktree_before_receipt_insert:
        store_path = package_root / "storage" / "sqlite_store.py"
        source = store_path.read_text(encoding="utf-8")
        needle = (
            '            self._connection.execute(\n'
            '                """\n'
            '                INSERT INTO certified_evaluations ('
        )
        hook = (
            '            _mutation_target = __import__("os").environ.get('
            '"EVOAGENT_TEST_WORKTREE_MUTATION_TARGET")\n'
            '            if _mutation_target:\n'
            '                __import__("pathlib").Path(_mutation_target).write_text('
            '"# Worktree version B\\n", encoding="utf-8")\n'
        )
        if source.count(needle) != 1:
            raise AssertionError("certification insert hook anchor changed")
        store_path.write_text(source.replace(needle, hook + needle), encoding="utf-8")

    payload = SourceBundleStore.for_database(database).build_and_publish(source_root)
    return source_root, payload


def patch_engine_bundle_factory(payload: SourceBundlePayload):
    """Make Engine use an already published test-only source tree bundle."""
    prepared_store = SimpleNamespace(build_and_publish=lambda _root: payload)
    factory = SimpleNamespace(for_database=lambda _database: prepared_store)
    return patch("evoagent.core.engine.SourceBundleStore", factory)
