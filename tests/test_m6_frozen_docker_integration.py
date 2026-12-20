"""Host-only Docker integration for the frozen M6 Worker and replay path.

These tests require the exact image frozen by the M6 smoke configuration. They
never contact a model provider: the frozen test bundle supplies a local Provider
double while retaining the production Docker sandbox, Worker and replay code.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import time
import unittest
import uuid
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from evoagent.core.config import load_config
from evoagent.core.engine import EvolutionEngine
from evoagent.evaluation.offline_replay import replay_receipt
from evoagent.runtime.sandbox import (
    DockerSandbox,
    DockerUnavailableError,
    _docker_environment,
)
from evoagent.storage.model_artifacts import ModelOutputArtifactStore
from evoagent.storage.process_supervision import is_process_tree_running
from evoagent.storage.source_bundle import SourceBundlePayload, SourceBundleStore
from evoagent.storage.sqlite_store import SQLiteStore

_ROOT = Path(__file__).resolve().parents[1]
_CONFIG = _ROOT / "configs" / "m6-date-parse-hc-smoke.yaml"
_EXPECTED_IMAGE_ID = (
    "sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df"
)
_DOCKER_POLL_SECONDS = 0.5
_VALID_SOURCE = '''from datetime import date
import re

def parse_date(value: str) -> str:
    if not isinstance(value, str) or re.fullmatch(r"\\d{4}-\\d{2}-\\d{2}", value) is None:
        raise ValueError
    return date.fromisoformat(value).isoformat()
'''
_SLOW_SOURCE = '''def parse_date(value: str) -> str:
    while True:
        pass
'''
_MOCK_PROVIDER_MODULE = r'''from __future__ import annotations

import json
import os
import time
from pathlib import Path

from evoagent.runtime.provider import ProviderToolCall


class MockCodingProvider:
    """Append only call counts and PIDs; never persist prompts or source text."""

    def validate_ready(self) -> None:
        return None

    def request_tool_call(self, *, system_prompt: str, user_prompt: str,
                          timeout_seconds: float) -> ProviderToolCall:
        del system_prompt, user_prompt, timeout_seconds
        log_path = os.environ["EVOAGENT_TEST_PROVIDER_CALL_LOG"]
        path = Path(log_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        call_number = len(path.read_text(encoding="ascii").splitlines()) + 1 if path.exists() else 1
        with path.open("a", encoding="ascii") as stream:
            stream.write(f"{call_number} {os.getpid()}\n")

        pid_path = os.environ.get("EVOAGENT_TEST_PROVIDER_PID_FILE")
        if pid_path:
            Path(pid_path).write_text(str(os.getpid()), encoding="ascii")
        hold_path = os.environ.get("EVOAGENT_TEST_PROVIDER_HOLD_FILE")
        if hold_path:
            Path(os.environ["EVOAGENT_TEST_PROVIDER_STARTED_FILE"]).write_text(
                str(os.getpid()), encoding="ascii"
            )
            deadline = time.monotonic() + 90
            while not Path(hold_path).exists() and time.monotonic() < deadline:
                time.sleep(0.02)

        source = os.environ.get(
            "EVOAGENT_TEST_PROVIDER_SOURCE",
            ''' + json.dumps(_VALID_SOURCE) + r'''
        )
        return ProviderToolCall(
            name="submit_code",
            arguments=json.dumps({"source": source}),
            input_tokens=434,
            output_tokens=185,
        )
'''


def _prepare_frozen_test_bundle(
    root: Path,
    database: Path,
) -> SourceBundlePayload:
    source_root = root / "bundle-source"
    shutil.copytree(
        _ROOT / "evoagent",
        source_root / "evoagent",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    package = source_root / "evoagent"
    (package / "_m6_docker_test_provider.py").write_text(
        _MOCK_PROVIDER_MODULE,
        encoding="utf-8",
    )
    benchmark = package / "evaluation" / "coding_benchmark.py"
    benchmark.write_text(
        benchmark.read_text(encoding="utf-8")
        + "\n\n"
        + "def build_real_evaluator(profile, task_limits, image_reference, image_digest, "
        + "artifact_store, baseline_protocol):\n"
        + "    from evoagent._m6_docker_test_provider import MockCodingProvider\n"
        + "    from evoagent.runtime.sandbox import DockerSandbox\n"
        + "    return CodingBenchmarkEvaluator(profile, task_limits, image_digest, "
        + "provider=MockCodingProvider(), "
        + "sandbox=DockerSandbox(image_reference, required_image_id=image_digest), "
        + "artifact_store=artifact_store, baseline_protocol=baseline_protocol)\n",
        encoding="utf-8",
    )
    engine_path = package / "core" / "engine.py"
    engine_path.write_text(
        engine_path.read_text(encoding="utf-8")
        + "\n\n"
        + "_m6_original_candidate_root = _candidate_repository_root_for_database\n"
        + "def _candidate_repository_root_for_database(database_path):\n"
        + "    value = __import__('os').environ.get('EVOAGENT_TEST_CANDIDATE_ROOT')\n"
        + "    return Path(value) if value else _m6_original_candidate_root(database_path)\n",
        encoding="utf-8",
    )
    payload = SourceBundleStore.for_database(database).build_and_publish(source_root)
    return payload


def _patch_bundle_factory(payload: SourceBundlePayload):
    store = SimpleNamespace(build_and_publish=lambda _root: payload)
    factory = SimpleNamespace(for_database=lambda _database: store)
    return patch("evoagent.core.engine.SourceBundleStore", factory)


def _clean_environment(extra: dict[str, str]) -> dict[str, str]:
    environment = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("GIT_CONFIG_") and key != "EVOAGENT_PROVIDER_API_KEY"
    }
    environment.update(extra)
    environment["EVOAGENT_ALLOW_REAL"] = "0"
    environment.pop("EVOAGENT_PROVIDER_API_KEY", None)
    return environment


def _start_outer_worker(
    database: Path,
    extra_environment: dict[str, str],
) -> subprocess.Popen[bytes]:
    script = (
        "import sys; from evoagent.storage.sqlite_store import SQLiteStore; "
        "from evoagent.worker import PersistentWorker; "
        "store=SQLiteStore(sys.argv[1]); "
        "worker=PersistentWorker(store, worker_id='m6-frozen-docker-worker', "
        "lease_seconds=10, allow_real=True); worker.poll_once(); store.close()"
    )
    return subprocess.Popen(
        [sys.executable, "-c", script, str(database)],
        cwd=_ROOT,
        env=_clean_environment(extra_environment),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )


def _enqueue_test_job(store: SQLiteStore, experiment_id: str):
    return store.enqueue_job(
        experiment_id,
        operation="run",
        idempotency_key=f"m6-frozen-docker-{uuid.uuid4().hex}",
        request_fingerprint=f"sha256:{uuid.uuid4().hex}{uuid.uuid4().hex}",
    )[0]


def _sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _tree_digests(root: Path) -> tuple[tuple[str, str], ...]:
    if not root.exists():
        return ()
    return tuple(
        (path.relative_to(root).as_posix(), _sha256(path))
        for path in sorted(root.rglob("*"))
        if path.is_file()
    )


class FrozenDockerIntegrationTests(unittest.TestCase):
    """Real daemon tests; each test owns a unique temporary DB and label scope."""

    def setUp(self) -> None:
        self._real_flag = os.environ.get("EVOAGENT_ALLOW_REAL")
        self._provider_key = os.environ.pop("EVOAGENT_PROVIDER_API_KEY", None)
        self._git_config = {
            key: value for key, value in os.environ.items() if key.startswith("GIT_CONFIG_")
        }
        for key in self._git_config:
            os.environ.pop(key, None)
        os.environ["EVOAGENT_ALLOW_REAL"] = "0"

    def tearDown(self) -> None:
        if self._real_flag is None:
            os.environ.pop("EVOAGENT_ALLOW_REAL", None)
        else:
            os.environ["EVOAGENT_ALLOW_REAL"] = self._real_flag
        if self._provider_key is not None:
            os.environ["EVOAGENT_PROVIDER_API_KEY"] = self._provider_key
        os.environ.update(self._git_config)

    def _require_fixed_docker(self) -> DockerSandbox:
        if shutil.which("docker") is None:
            self.skipTest("Docker CLI unavailable in this execution environment")
        config = load_config(_CONFIG)
        image = config.evaluation.runtime.container_image
        self.assertEqual(config.evaluation.runtime.container_image_digest, _EXPECTED_IMAGE_ID)
        if image is None:
            self.fail("smoke config has no fixed image reference")
        sandbox = DockerSandbox(image, required_image_id=_EXPECTED_IMAGE_ID)
        try:
            report = sandbox.smoke()
        except DockerUnavailableError as exc:
            self.skipTest(f"Docker Engine or the exact pinned image is unavailable: {exc}")
        self.assertEqual(report.image_id, _EXPECTED_IMAGE_ID)
        return sandbox

    def test_test_bundle_injects_provider_without_replacing_docker_or_replay(self) -> None:
        with TemporaryDirectory(prefix="m6-frozen-docker-bundle-fixture-") as directory:
            root = Path(directory)
            payload = _prepare_frozen_test_bundle(root, root / "fixture.sqlite3")
            with zipfile.ZipFile(io.BytesIO(payload.archive)) as archive:
                provider_source = archive.read("evoagent/_m6_docker_test_provider.py")
                benchmark_source = archive.read("evoagent/evaluation/coding_benchmark.py")
                sandbox_source = archive.read("evoagent/runtime/sandbox.py")
                replay_source = archive.read("evoagent/evaluation/offline_replay.py")
                worker_source = archive.read("evoagent/worker.py")
            compile(provider_source, "frozen mock Provider", "exec")
            benchmark_text = benchmark_source.decode("utf-8")
            self.assertIn("MockCodingProvider()", benchmark_text)
            self.assertIn("DockerSandbox(image_reference", benchmark_text)
            self.assertEqual(sandbox_source, (_ROOT / "evoagent/runtime/sandbox.py").read_bytes())
            self.assertEqual(
                replay_source,
                (_ROOT / "evoagent/evaluation/offline_replay.py").read_bytes(),
            )
            self.assertEqual(worker_source, (_ROOT / "evoagent/worker.py").read_bytes())

    def test_running_container_poll_uses_one_filtered_cli_call(self) -> None:
        sandbox = SimpleNamespace(
            _require_local_docker_endpoint=lambda: "npipe:////./pipe/dockerDesktopLinuxEngine",
            docker_executable="docker",
        )
        output = (
            "a" * 64 + "|evoagent-task-test|running|experiment-test|job-test\n"
        ).encode("ascii")
        with patch(
            "subprocess.run",
            return_value=subprocess.CompletedProcess(["docker", "ps"], 0, output, b""),
        ) as docker_run:
            detail = self._wait_for_running_container(
                sandbox, "experiment-test", "job-test"
            )

        self.assertEqual(detail["id"], "a" * 64)
        self.assertEqual(detail["state"], "running")
        self.assertEqual(docker_run.call_count, 1)
        self.assertIn("ps", docker_run.call_args.args[0])
        self.assertNotIn("inspect", docker_run.call_args.args[0])

    def test_docker_cli_cleanup_error_does_not_mask_primary_failure(self) -> None:
        sandbox = SimpleNamespace()
        primary_error = OSError(1455, "paging file too small")
        owned_ids = {"a" * 64}
        with (
            patch.object(self, "_docker_ids", side_effect=primary_error),
            patch.object(self, "_remove_owned_containers") as remove_owned,
        ):
            self._cleanup_processes_and_containers(
                sandbox,
                "experiment-test",
                "job-test",
                container_ids=owned_ids,
                outer_processes=(),
                process_ids=set(),
                primary_error=primary_error,
            )

        remove_owned.assert_called_once_with(sandbox, owned_ids)
        self.assertTrue(any("1455" in note for note in primary_error.__notes__))

    def _new_experiment(self, root: Path, database: Path) -> tuple[str, str, SourceBundlePayload]:
        payload = _prepare_frozen_test_bundle(root, database)
        config = load_config(_CONFIG)
        with SQLiteStore(database) as store:
            with _patch_bundle_factory(payload):
                experiment_id = EvolutionEngine(store).create_experiment(config)
            job = _enqueue_test_job(store, experiment_id)
        return experiment_id, job.job_id, payload

    def _docker_ids(
        self,
        sandbox: DockerSandbox,
        experiment_id: str,
        job_id: str,
    ) -> tuple[str, ...]:
        endpoint = sandbox._require_local_docker_endpoint()
        result = subprocess.run(
            [
                sandbox.docker_executable,
                f"--host={endpoint}",
                "ps",
                "--all",
                "--quiet",
                f"--filter=label=evoagent.experiment_id={experiment_id}",
                f"--filter=label=evoagent.job_id={job_id}",
            ],
            check=False,
            shell=False,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=5,
            env=_docker_environment(),
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
        return tuple(line for line in result.stdout.decode("ascii").splitlines() if line)

    def _sandbox_container_inventory(self, sandbox: DockerSandbox) -> dict[str, str]:
        endpoint = sandbox._require_local_docker_endpoint()
        result = subprocess.run(
            [
                sandbox.docker_executable,
                f"--host={endpoint}",
                "ps",
                "--all",
                "--format",
                "{{.ID}}|{{.Names}}",
            ],
            check=False,
            shell=False,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=5,
            env=_docker_environment(),
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
        inventory: dict[str, str] = {}
        for line in result.stdout.decode("ascii").splitlines():
            container_id, name = line.split("|", maxsplit=1)
            if name.startswith(("evoagent-task-", "evoagent-smoke-")):
                inventory[container_id] = name
        return inventory

    def _container_details(self, sandbox: DockerSandbox, container_id: str) -> dict[str, str]:
        endpoint = sandbox._require_local_docker_endpoint()
        fmt = (
            '{{.Id}}|{{.Name}}|{{.State.Status}}|'
            '{{index .Config.Labels "evoagent.experiment_id"}}|'
            '{{index .Config.Labels "evoagent.job_id"}}'
        )
        result = subprocess.run(
            [
                sandbox.docker_executable,
                f"--host={endpoint}",
                "inspect",
                "--format",
                fmt,
                container_id,
            ],
            check=False,
            shell=False,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=5,
            env=_docker_environment(),
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
        values = result.stdout.decode("ascii").strip().split("|")
        self.assertEqual(len(values), 5)
        return dict(
            zip(("id", "name", "state", "experiment_id", "job_id"), values, strict=True)
        )

    def _remove_owned_containers(
        self,
        sandbox: DockerSandbox,
        container_ids: set[str],
    ) -> None:
        if not container_ids:
            return
        endpoint = sandbox._require_local_docker_endpoint()
        for container_id in sorted(container_ids):
            self.assertRegex(container_id, r"^[a-f0-9]{12,64}$")
        errors: list[str] = []
        remove_error: str | None = None
        try:
            removed = subprocess.run(
                [
                    sandbox.docker_executable,
                    f"--host={endpoint}",
                    "rm",
                    "--force",
                    *sorted(container_ids),
                ],
                check=False,
                shell=False,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=10,
                env=_docker_environment(),
            )
            if removed.returncode != 0:
                remove_error = removed.stderr.decode("utf-8", "replace")[:500]
        except (OSError, subprocess.TimeoutExpired) as exc:
            remove_error = f"Docker rm: {type(exc).__name__}: {exc}"
        for container_id in sorted(container_ids):
            try:
                inspect = subprocess.run(
                    [
                        sandbox.docker_executable,
                        f"--host={endpoint}",
                        "inspect",
                        container_id,
                    ],
                    check=False,
                    shell=False,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    timeout=5,
                    env=_docker_environment(),
                )
            except (OSError, subprocess.TimeoutExpired) as exc:
                errors.append(f"inspect {container_id[:12]}: {type(exc).__name__}: {exc}")
                continue
            message = inspect.stderr.decode("utf-8", "replace").casefold()
            if inspect.returncode == 0:
                details = f"; Docker rm reported: {remove_error}" if remove_error else ""
                errors.append(f"container {container_id[:12]} remains after removal{details}")
            elif not ("no such object" in message or "no such container" in message):
                errors.append(f"Docker did not confirm removal of {container_id[:12]}")
        if errors:
            raise AssertionError("owned Docker container cleanup failed: " + "; ".join(errors))

    def _wait_for_file(self, path: Path, timeout: float = 15) -> None:
        deadline = time.monotonic() + timeout
        while not path.exists() and time.monotonic() < deadline:
            time.sleep(0.025)
        self.assertTrue(path.exists(), f"timed out waiting for {path.name}")

    def _wait_for_running_container(
        self,
        sandbox: DockerSandbox,
        experiment_id: str,
        job_id: str,
        timeout: float = 20,
    ) -> dict[str, str]:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            endpoint = sandbox._require_local_docker_endpoint()
            result = subprocess.run(
                [
                    sandbox.docker_executable,
                    f"--host={endpoint}",
                    "ps",
                    "--no-trunc",
                    "--filter",
                    "status=running",
                    "--filter",
                    f"label=evoagent.experiment_id={experiment_id}",
                    "--filter",
                    f"label=evoagent.job_id={job_id}",
                    "--format",
                    '{{.ID}}|{{.Names}}|{{.State}}|{{.Label "evoagent.experiment_id"}}|'
                    '{{.Label "evoagent.job_id"}}',
                ],
                check=False,
                shell=False,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=5,
                env=_docker_environment(),
            )
            self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
            for line in result.stdout.decode("ascii").splitlines():
                values = line.split("|")
                self.assertEqual(len(values), 5)
                detail = dict(
                    zip(
                        ("id", "name", "state", "experiment_id", "job_id"),
                        values,
                        strict=True,
                    )
                )
                if detail["name"].startswith("evoagent-task-"):
                    return detail
            time.sleep(_DOCKER_POLL_SECONDS)
        self.fail("no running Docker evaluation container appeared for the test job")

    def _wait_for_process_exit(self, process_id: int, timeout: float = 10) -> None:
        deadline = time.monotonic() + timeout
        while is_process_tree_running(process_id) and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertFalse(is_process_tree_running(process_id), "frozen Worker process tree survived")

    def _stop_owned_process(self, process_id: int) -> None:
        if not is_process_tree_running(process_id):
            return
        if os.name == "nt":
            result = subprocess.run(
                ["taskkill", "/PID", str(process_id), "/T", "/F"],
                check=False,
                shell=False,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=10,
            )
            if result.returncode != 0 and is_process_tree_running(process_id):
                details = result.stderr.decode("utf-8", "replace")[:300]
                raise AssertionError(f"taskkill could not stop test PID {process_id}: {details}")
        else:
            os.kill(process_id, 9)
        self._wait_for_process_exit(process_id)

    def _cleanup_processes_and_containers(
        self,
        sandbox: DockerSandbox,
        experiment_id: str,
        job_id: str,
        *,
        container_ids: set[str],
        outer_processes: tuple[subprocess.Popen[bytes] | None, ...],
        process_ids: set[int],
        primary_error: BaseException | None,
    ) -> None:
        errors: list[str] = []
        for process in outer_processes:
            if process is None:
                continue
            try:
                process_running = process.poll() is None
            except Exception as exc:
                process_running = True
                errors.append(f"outer PID {process.pid} poll: {type(exc).__name__}: {exc}")
            if process_running:
                try:
                    process.kill()
                except Exception as exc:
                    errors.append(f"outer PID {process.pid} kill: {type(exc).__name__}: {exc}")
                try:
                    process.wait(timeout=10)
                except Exception as exc:
                    errors.append(f"outer PID {process.pid} wait: {type(exc).__name__}: {exc}")
            try:
                if is_process_tree_running(process.pid):
                    self._stop_owned_process(process.pid)
            except Exception as exc:
                errors.append(f"outer PID {process.pid} tree: {type(exc).__name__}: {exc}")
        for process_id in sorted(process_ids):
            try:
                self._stop_owned_process(process_id)
            except Exception as exc:
                errors.append(f"frozen PID {process_id}: {type(exc).__name__}: {exc}")
        try:
            container_ids.update(self._docker_ids(sandbox, experiment_id, job_id))
        except Exception as exc:
            errors.append(f"container inventory: {type(exc).__name__}: {exc}")
        try:
            self._remove_owned_containers(sandbox, container_ids)
        except Exception as exc:
            errors.append(f"owned container removal: {type(exc).__name__}: {exc}")
        if errors:
            message = "test cleanup could not be fully verified: " + "; ".join(errors)
            if primary_error is None:
                raise AssertionError(message)
            primary_error.add_note(message)

    def _create_owned_container(
        self,
        sandbox: DockerSandbox,
        *,
        experiment_id: str,
        job_id: str,
        name: str,
    ) -> str:
        endpoint = sandbox._require_local_docker_endpoint()
        image = _EXPECTED_IMAGE_ID
        result = subprocess.run(
            [
                sandbox.docker_executable,
                f"--host={endpoint}",
                "run",
                "--detach",
                "--pull=never",
                f"--name={name}",
                f"--label=evoagent.experiment_id={experiment_id}",
                f"--label=evoagent.job_id={job_id}",
                "--network=none",
                "--read-only",
                "--user=65532:65532",
                "--cap-drop=ALL",
                "--security-opt=no-new-privileges:true",
                "--pids-limit=8",
                "--memory=67108864",
                "--memory-swap=67108864",
                "--cpus=0.25",
                "--entrypoint=python",
                image,
                "-I",
                "-c",
                "import time; time.sleep(300)",
            ],
            check=False,
            shell=False,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=15,
            env=_docker_environment(),
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
        container_id = result.stdout.decode("ascii").strip()
        self.assertRegex(container_id, r"^[a-f0-9]{12,64}$")
        details = self._container_details(sandbox, container_id)
        self.assertEqual(details["state"], "running")
        self.assertEqual(details["experiment_id"], experiment_id)
        self.assertEqual(details["job_id"], job_id)
        return container_id

    def test_frozen_worker_real_docker_scoring_and_offline_replay(self) -> None:
        sandbox = self._require_fixed_docker()
        with TemporaryDirectory(prefix="m6-frozen-docker-replay-") as directory:
            root = Path(directory)
            database = root / "worker.sqlite3"
            experiment_id, job_id, payload = self._new_experiment(root, database)
            call_log = root / "provider-calls.log"
            candidate_root = root / "candidate-git"
            child_env = {
                "EVOAGENT_TEST_CANDIDATE_ROOT": str(candidate_root),
                "EVOAGENT_TEST_PROVIDER_CALL_LOG": str(call_log),
                "EVOAGENT_TEST_PROVIDER_SOURCE": _VALID_SOURCE,
            }
            container_inventory_before = self._sandbox_container_inventory(sandbox)
            outer = _start_outer_worker(database, child_env)
            owned_ids: set[str] = set()
            frozen_pids: set[int] = set()
            primary_error: BaseException | None = None
            try:
                output, _ = outer.communicate(timeout=240)
                self.assertEqual(outer.returncode, 0, output.decode("utf-8", "replace"))
                with SQLiteStore(database) as store:
                    checkpoint = store.get_experiment(experiment_id)
                    attempts = store.list_attempts(experiment_id)
                    certifications = store.list_certifications(experiment_id)
                    requests = store.list_provider_requests(experiment_id)
                    self.assertEqual(store.get_job(job_id).status.value, "completed")
                    self.assertEqual(len(attempts), 3)
                    self.assertTrue(all(item.status.value == "completed" for item in attempts))
                    self.assertEqual(store.certification_count(experiment_id), 3)
                    self.assertEqual(len(certifications), 3)
                    self.assertEqual(len(requests), 2)
                    self.assertTrue(all(item.status.value == "succeeded" for item in requests))
                    self.assertTrue(
                        all(
                            item.evaluation.evaluation_identity == checkpoint.evaluation_identity
                            for item in certifications
                        )
                    )
                    assert checkpoint.evaluation_identity is not None
                    self.assertEqual(
                        checkpoint.evaluation_identity.source_bundle_digest,
                        payload.digest,
                    )
                    receipt_digests = tuple(
                        item.evaluation.receipt_digest for item in certifications
                    )
                self.assertEqual(len(call_log.read_text(encoding="ascii").splitlines()), 2)
                frozen_pids.update(
                    int(line.split()[1])
                    for line in call_log.read_text(encoding="ascii").splitlines()
                )
                self.assertGreaterEqual(
                    len(_tree_digests(ModelOutputArtifactStore.for_database(database).root)),
                    1,
                )

                artifact_root = ModelOutputArtifactStore.for_database(database).root
                bundle_path = SourceBundleStore.for_database(database).path_for_digest(
                    payload.digest
                )
                before = (_sha256(database), _tree_digests(artifact_root), _sha256(bundle_path))
                for digest in receipt_digests:
                    replay = replay_receipt(database, digest)
                    self.assertEqual(replay.status, "consistent", replay.reason)
                    self.assertEqual(replay.original_score, replay.replayed_score)
                after = (_sha256(database), _tree_digests(artifact_root), _sha256(bundle_path))
                self.assertEqual(after, before)
                self.assertEqual(len(call_log.read_text(encoding="ascii").splitlines()), 2)
                owned_ids.update(self._docker_ids(sandbox, experiment_id, job_id))
                self.assertEqual(owned_ids, set(), "normal scoring/replay left test job containers")
                inventory_after = self._sandbox_container_inventory(sandbox)
                self.assertEqual(
                    inventory_after,
                    container_inventory_before,
                    "Worker or offline replay left a new task/smoke container",
                )
            except BaseException as exc:
                primary_error = exc
                raise
            finally:
                if call_log.exists():
                    frozen_pids.update(
                        int(line.split()[1])
                        for line in call_log.read_text(encoding="ascii").splitlines()
                        if len(line.split()) == 2
                    )
                self._cleanup_processes_and_containers(
                    sandbox,
                    experiment_id,
                    job_id,
                    container_ids=owned_ids,
                    outer_processes=(outer,),
                    process_ids=frozen_pids,
                    primary_error=primary_error,
                )

    def test_hard_stop_during_real_docker_evaluation_records_container_state(self) -> None:
        sandbox = self._require_fixed_docker()
        with TemporaryDirectory(prefix="m6-frozen-docker-hard-stop-") as directory:
            root = Path(directory)
            database = root / "hard-stop.sqlite3"
            experiment_id, job_id, _payload = self._new_experiment(root, database)
            call_log = root / "provider-calls.log"
            candidate_root = root / "candidate-git"
            provider_pid_file = root / "provider-pid.txt"
            outer = _start_outer_worker(
                database,
                {
                    "EVOAGENT_TEST_CANDIDATE_ROOT": str(candidate_root),
                    "EVOAGENT_TEST_PROVIDER_CALL_LOG": str(call_log),
                    "EVOAGENT_TEST_PROVIDER_SOURCE": _SLOW_SOURCE,
                    "EVOAGENT_TEST_PROVIDER_PID_FILE": str(provider_pid_file),
                },
            )
            owned_ids: set[str] = set()
            frozen_pid: int | None = None
            primary_error: BaseException | None = None
            try:
                detail = self._wait_for_running_container(sandbox, experiment_id, job_id)
                owned_ids.add(detail["id"])
                with SQLiteStore(database) as store:
                    requests = store.list_provider_requests(experiment_id)
                    self.assertEqual(len(requests), 1)
                    self.assertEqual(requests[0].status.value, "succeeded")
                    self.assertTrue(requests[0].dispatched_at)
                    self.assertEqual(store.certification_count(experiment_id), 0)
                frozen_pid = int(provider_pid_file.read_text(encoding="ascii"))
                print(
                    "live Docker evaluation observed: "
                    + json.dumps(
                        {
                            "container_id": detail["id"],
                            "state": detail["state"],
                            "experiment_id": detail["experiment_id"],
                            "job_id": detail["job_id"],
                            "outer_pid": outer.pid,
                            "frozen_worker_pid": frozen_pid,
                        },
                        sort_keys=True,
                    )
                )
                outer.kill()
                output, _ = outer.communicate(timeout=10)
                self.assertIsNotNone(outer.returncode)
                self._wait_for_process_exit(frozen_pid)
                remaining = self._docker_ids(sandbox, experiment_id, job_id)
                owned_ids.update(remaining)
                if remaining:
                    states = tuple(
                        self._container_details(sandbox, item)["state"] for item in remaining
                    )
                    print(
                        "Docker daemon state after outer hard stop: "
                        f"ids={remaining}, states={states}"
                    )
                else:
                    print("Docker daemon removed the --rm evaluation container after client exit")
                with SQLiteStore(database) as store:
                    requests_after = store.list_provider_requests(experiment_id)
                    self.assertEqual(len(requests_after), 1)
                    self.assertEqual(requests_after[0].input_tokens, 434)
                    self.assertEqual(requests_after[0].output_tokens, 185)
                    self.assertEqual(store.certification_count(experiment_id), 0)
                self.assertEqual(len(call_log.read_text(encoding="ascii").splitlines()), 1)
                print(
                    f"hard stop exited: outer_pid={outer.pid}, returncode={outer.returncode}, "
                    f"frozen_worker_pid={frozen_pid}; no receipt or extra mock request; "
                    f"stdout={output.decode('utf-8', 'replace')[:500]!r}"
                )
            except BaseException as exc:
                primary_error = exc
                raise
            finally:
                if frozen_pid is None and provider_pid_file.exists():
                    frozen_pid = int(provider_pid_file.read_text(encoding="ascii"))
                process_ids = set() if frozen_pid is None else {frozen_pid}
                self._cleanup_processes_and_containers(
                    sandbox,
                    experiment_id,
                    job_id,
                    container_ids=owned_ids,
                    outer_processes=(outer,),
                    process_ids=process_ids,
                    primary_error=primary_error,
                )

    def test_frozen_recovery_cleans_exact_job_containers_before_unknown_request_stops(self) -> None:
        sandbox = self._require_fixed_docker()
        with TemporaryDirectory(prefix="m6-frozen-docker-recovery-") as directory:
            root = Path(directory)
            database = root / "recovery.sqlite3"
            experiment_id, job_id, _payload = self._new_experiment(root, database)
            call_log = root / "provider-calls.log"
            provider_started = root / "provider-started.txt"
            provider_release = root / "provider-release.txt"
            candidate_root = root / "candidate-git"
            initial = _start_outer_worker(
                database,
                {
                    "EVOAGENT_TEST_CANDIDATE_ROOT": str(candidate_root),
                    "EVOAGENT_TEST_PROVIDER_CALL_LOG": str(call_log),
                    "EVOAGENT_TEST_PROVIDER_HOLD_FILE": str(provider_release),
                    "EVOAGENT_TEST_PROVIDER_STARTED_FILE": str(provider_started),
                },
            )
            owned_ids: set[str] = set()
            other_container_id: str | None = None
            recovery: subprocess.Popen[bytes] | None = None
            frozen_pid: int | None = None
            primary_error: BaseException | None = None
            try:
                self._wait_for_file(provider_started)
                frozen_pid = int(provider_started.read_text(encoding="ascii"))
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline:
                    with SQLiteStore(database) as store:
                        requests = store.list_provider_requests(experiment_id)
                    if requests and requests[0].dispatched_at is not None:
                        break
                    time.sleep(0.025)
                self.assertTrue(requests and requests[0].dispatched_at)
                self.assertEqual(requests[0].status.value, "reserved")
                initial.kill()
                initial.communicate(timeout=10)
                self._wait_for_process_exit(frozen_pid)

                orphan_id = self._create_owned_container(
                    sandbox,
                    experiment_id=experiment_id,
                    job_id=job_id,
                    name=f"evoagent-m6-recovery-{uuid.uuid4().hex[:16]}",
                )
                owned_ids.add(orphan_id)
                other_experiment = f"experiment-{uuid.uuid4().hex}"
                other_job = f"job-{uuid.uuid4().hex}"
                other_container_id = self._create_owned_container(
                    sandbox,
                    experiment_id=other_experiment,
                    job_id=other_job,
                    name=f"evoagent-m6-other-{uuid.uuid4().hex[:16]}",
                )
                with SQLiteStore(database) as store:
                    with store._transaction():
                        store._connection.execute(
                            "UPDATE jobs SET lease_expires_at = ? WHERE job_id = ?",
                            ("2000-01-01T00:00:00+00:00", job_id),
                        )

                recovery = _start_outer_worker(
                    database,
                    {
                        "EVOAGENT_TEST_CANDIDATE_ROOT": str(candidate_root),
                        "EVOAGENT_TEST_PROVIDER_CALL_LOG": str(call_log),
                    },
                )
                output, _ = recovery.communicate(timeout=45)
                self.assertEqual(recovery.returncode, 0, output.decode("utf-8", "replace"))
                self.assertEqual(self._docker_ids(sandbox, experiment_id, job_id), ())
                other_details = self._container_details(sandbox, other_container_id)
                self.assertEqual(other_details["state"], "running")
                self.assertEqual(other_details["experiment_id"], other_experiment)
                self.assertEqual(other_details["job_id"], other_job)
                with SQLiteStore(database) as store:
                    requests_after = store.list_provider_requests(experiment_id)
                    self.assertEqual(len(requests_after), 1)
                    self.assertTrue(requests_after[0].outcome_unknown)
                    self.assertIsNone(requests_after[0].input_tokens)
                    self.assertIsNone(requests_after[0].output_tokens)
                    self.assertEqual(store.count_provider_requests(experiment_id), 1)
                    self.assertEqual(store.get_job(job_id).status.value, "failed")
                    self.assertEqual(store.certification_count(experiment_id), 0)
                    attempts = store.list_attempts(experiment_id)
                    self.assertEqual(len(attempts), 1)
                    self.assertEqual(attempts[0].role.value, "train")
                    self.assertEqual(attempts[0].status.value, "failed")
                    attempt_error = store._connection.execute(
                        "SELECT error FROM evaluation_attempts WHERE attempt_id = ?",
                        (attempts[0].attempt_id,),
                    ).fetchone()
                    self.assertIsNotNone(attempt_error)
                    self.assertIn(
                        "provider_request_status=outcome_unknown",
                        str(attempt_error["error"]),
                    )
                self.assertEqual(len(call_log.read_text(encoding="ascii").splitlines()), 1)
                print(
                    f"scoped recovery removed container_id={orphan_id}; preserved "
                    f"other_container_id={other_container_id}; requests=1 outcome_unknown=true "
                    "receipts=0"
                )
            except BaseException as exc:
                primary_error = exc
                raise
            finally:
                if frozen_pid is None and provider_started.exists():
                    frozen_pid = int(provider_started.read_text(encoding="ascii"))
                if other_container_id is not None:
                    owned_ids.add(other_container_id)
                process_ids = set() if frozen_pid is None else {frozen_pid}
                self._cleanup_processes_and_containers(
                    sandbox,
                    experiment_id,
                    job_id,
                    container_ids=owned_ids,
                    outer_processes=(initial, recovery),
                    process_ids=process_ids,
                    primary_error=primary_error,
                )


if __name__ == "__main__":
    unittest.main()
