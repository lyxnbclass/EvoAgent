"""Docker-only, fixed-fixture sandbox smoke verification."""

from __future__ import annotations

import json
import os
import re
import subprocess
import uuid
from typing import Final, Literal
from urllib.parse import urlsplit

from pydantic import Field

from evoagent.core.contracts import ContractModel

_IMAGE_REFERENCE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@-]{0,254}$")
_IMAGE_ID: Final[re.Pattern[str]] = re.compile(r"^sha256:[0-9a-f]{64}$")
_CONTAINER_ID: Final[re.Pattern[str]] = re.compile(r"^[a-f0-9]{12,64}$")
_EXECUTION_ID: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,95}$")
_JOB_CONTAINER_INVENTORY_TIMEOUT_SECONDS: Final[int] = 15
_SAFE_FIXTURE: Final[str] = """
import errno, json, os, socket

def read_first(*paths):
    for path in paths:
        try:
            with open(path, encoding="ascii") as stream:
                value = stream.read().strip()
            if value:
                return value
        except OSError:
            pass
    return None

def mount_info(target):
    try:
        with open('/proc/self/mountinfo', encoding='ascii') as stream:
            for line in stream:
                fields = line.split()
                if len(fields) < 10 or fields[4] != target:
                    continue
                separator = fields.index('-')
                return fields[5].split(','), fields[separator + 1]
    except (OSError, ValueError):
        pass
    return [], None

uid = os.getuid()
with open('/proc/self/status', encoding='ascii') as stream:
    process_status = stream.read()
status = {line.split(':', 1)[0]: line.split(':', 1)[1].strip()
          for line in process_status.splitlines() if ':' in line}
root_options, _ = mount_info('/')
tmp_options, tmp_type = mount_info('/tmp')
memory_text = read_first('/sys/fs/cgroup/memory.max',
                         '/sys/fs/cgroup/memory/memory.limit_in_bytes')
pids_text = read_first('/sys/fs/cgroup/pids.max', '/sys/fs/cgroup/pids/pids.max')
cpu_text = read_first('/sys/fs/cgroup/cpu.max')
if cpu_text:
    quota_text, period_text = cpu_text.split()[:2]
    cpu_cores = None if quota_text == 'max' else int(quota_text) / int(period_text)
else:
    quota_text = read_first('/sys/fs/cgroup/cpu/cpu.cfs_quota_us')
    period_text = read_first('/sys/fs/cgroup/cpu/cpu.cfs_period_us')
    cpu_cores = (int(quota_text) / int(period_text)
                 if quota_text and period_text and int(quota_text) > 0 else None)

probe = socket.socket()
probe.settimeout(0.5)
try:
    network_blocked = probe.connect_ex(('192.0.2.1', 9)) in (
        errno.ENETUNREACH, errno.EHOSTUNREACH
    )
finally:
    probe.close()
tmp_path = '/tmp/evoagent-smoke-probe'
with open(tmp_path, 'w', encoding='ascii') as stream:
    stream.write('ok')
os.unlink(tmp_path)

print(json.dumps({
    'uid': uid,
    'cap_eff': status.get('CapEff'),
    'no_new_privs': status.get('NoNewPrivs') == '1',
    'rootfs_read_only': 'ro' in root_options,
    'tmpfs_writable': tmp_type == 'tmpfs' and 'rw' in tmp_options,
    'network_blocked': network_blocked,
    'docker_socket_visible': os.path.lexists('/var/run/docker.sock'),
    'memory_limit_bytes': int(memory_text) if memory_text and memory_text != 'max' else None,
    'pids_limit': int(pids_text) if pids_text and pids_text != 'max' else None,
    'cpu_cores': cpu_cores,
}))
""".strip()

_CODING_TASK_HARNESS: Final[str] = r'''
import json, os, subprocess, sys, tempfile

def emit(payload):
    sys.__stdout__.write(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))

try:
    request = json.load(sys.stdin)
    sys.stdin.close()
    source = request["source"]
    function_name = request["function_name"]
    argument = request["argument"]
    timeout_seconds = request["timeout_seconds"]
    with tempfile.TemporaryDirectory(prefix="ea-task-") as directory:
        module_path = os.path.join(directory, "solution.py")
        with open(module_path, "w", encoding="utf-8") as stream:
            stream.write(source)
        child_script = r"""
import contextlib, importlib.util, io, json, sys

def emit(payload):
    sys.__stdout__.write(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))

try:
    argument = json.load(sys.stdin)
    sys.stdin.close()
    module_path, function_name = sys.argv[1:3]
    spec = importlib.util.spec_from_file_location("candidate_solution", module_path)
    if spec is None or spec.loader is None:
        raise ImportError
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    function = getattr(module, function_name)
    with contextlib.redirect_stdout(io.StringIO()):
        value = function(argument)
    emit({"status": "returned", "value": value})
except BaseException as exc:
    emit({"status": "raised", "exception_type": type(exc).__name__})
"""
        try:
            result = subprocess.run(
                [sys.executable, "-I", "-c", child_script, module_path, function_name],
                check=False,
                shell=False,
                input=json.dumps(argument, ensure_ascii=False).encode("utf-8"),
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=timeout_seconds,
                cwd=directory,
                env={"PYTHONIOENCODING": "utf-8"},
            )
        except subprocess.TimeoutExpired:
            emit({"status": "timeout"})
        else:
            if result.returncode != 0 or len(result.stdout) > 65_536:
                emit({"status": "error"})
            else:
                response = json.loads(result.stdout.decode("utf-8", errors="strict"))
                if response.get("status") not in ("returned", "raised"):
                    emit({"status": "error"})
                else:
                    emit(response)
except BaseException:
    emit({"status": "error"})
'''.strip()


class SandboxLimits(ContractModel):
    memory_bytes: int = Field(default=134_217_728, strict=True, ge=16_777_216, le=536_870_912)
    cpu_cores: float = Field(default=0.5, gt=0.0, le=2.0)
    pids: int = Field(default=16, strict=True, ge=2, le=128)
    runtime_seconds: int = Field(default=15, strict=True, ge=1, le=60)
    tmpfs_bytes: int = Field(default=16_777_216, strict=True, ge=1_048_576, le=67_108_864)


class SandboxSmokeReport(ContractModel):
    image_reference: str
    image_id: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    uid: int = Field(strict=True, ge=1)
    cap_eff: str
    no_new_privs: bool
    rootfs_read_only: bool
    tmpfs_writable: bool
    network_blocked: bool
    docker_socket_visible: bool
    memory_limit_bytes: int = Field(strict=True, ge=1)
    pids_limit: int = Field(strict=True, ge=1)
    cpu_cores: float = Field(gt=0.0)


class SandboxCallResult(ContractModel):
    status: Literal["returned", "raised", "timeout", "error"]
    value: object | None = None
    exception_type: str | None = Field(default=None, max_length=80)


class SandboxError(RuntimeError):
    """Sandbox fixture could not be safely executed or verified."""


class DockerUnavailableError(SandboxError):
    """Docker CLI, engine, or the requested local image is unavailable."""


class SandboxSmokeFailed(SandboxError):
    """The fixed container fixture failed an isolation check."""


class SandboxExecutionFailed(SandboxError):
    """A coding task could not be executed inside the verified container."""


class DockerSandbox:
    """Run only a fixed harmless smoke fixture in a restricted container."""

    def __init__(
        self,
        image_reference: str,
        *,
        limits: SandboxLimits | None = None,
        docker_executable: str = "docker",
        required_image_id: str | None = None,
    ) -> None:
        if not _IMAGE_REFERENCE.fullmatch(image_reference):
            raise ValueError("sandbox image reference contains unsupported characters")
        self.image_reference = image_reference
        self.limits = limits or SandboxLimits()
        self.docker_executable = docker_executable
        if required_image_id is not None and not _IMAGE_ID.fullmatch(required_image_id):
            raise ValueError("required sandbox image identity must be a SHA-256 digest")
        self.required_image_id = required_image_id
        self._experiment_id: str | None = None
        self._job_id: str | None = None

    def bind_execution_scope(self, experiment_id: str, job_id: str) -> None:
        """Tag task containers so recovery can remove only this job's containers."""
        if not _EXECUTION_ID.fullmatch(experiment_id) or not _EXECUTION_ID.fullmatch(job_id):
            raise ValueError("sandbox execution scope contains an invalid identifier")
        if self._experiment_id not in (None, experiment_id) or self._job_id not in (None, job_id):
            raise SandboxError("sandbox execution scope cannot be rebound")
        self._experiment_id = experiment_id
        self._job_id = job_id

    def cleanup_job_containers(self, experiment_id: str, job_id: str) -> None:
        """Remove and verify only containers carrying this exact experiment/job label pair."""
        if not _EXECUTION_ID.fullmatch(experiment_id) or not _EXECUTION_ID.fullmatch(job_id):
            raise ValueError("sandbox cleanup scope contains an invalid identifier")
        endpoint = self._require_local_docker_endpoint()
        container_ids = self._list_job_containers(endpoint, experiment_id, job_id)
        if container_ids:
            try:
                result = subprocess.run(
                    [
                        self.docker_executable,
                        f"--host={endpoint}",
                        "rm",
                        "--force",
                        *container_ids,
                    ],
                    check=False,
                    shell=False,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    timeout=10,
                    env=_docker_environment(),
                )
            except (FileNotFoundError, subprocess.TimeoutExpired, OSError) as exc:
                raise DockerUnavailableError(
                    "Docker job-container cleanup could not be verified"
                ) from exc
            if result.returncode != 0 and not _looks_like_engine_error(result.stderr):
                raise SandboxSmokeFailed(
                    "job-container cleanup failed and could not be verified"
                )
            if result.returncode != 0:
                raise DockerUnavailableError(
                    "Docker became unavailable during job-container cleanup"
                )
        if self._list_job_containers(endpoint, experiment_id, job_id):
            raise SandboxSmokeFailed("job containers remain after scoped cleanup")

    def _list_job_containers(
        self,
        endpoint: str,
        experiment_id: str,
        job_id: str,
    ) -> tuple[str, ...]:
        try:
            result = subprocess.run(
                [
                    self.docker_executable,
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
                timeout=_JOB_CONTAINER_INVENTORY_TIMEOUT_SECONDS,
                env=_docker_environment(),
            )
        except (FileNotFoundError, subprocess.TimeoutExpired, OSError) as exc:
            raise DockerUnavailableError(
                "Docker job-container inventory could not be verified"
            ) from exc
        if result.returncode != 0:
            if _looks_like_engine_error(result.stderr):
                raise DockerUnavailableError("Docker engine is unavailable for job recovery")
            raise SandboxSmokeFailed("Docker rejected the scoped job-container inventory")
        try:
            values = result.stdout.decode("ascii", errors="strict").splitlines()
        except UnicodeDecodeError as exc:
            raise SandboxSmokeFailed("Docker returned an invalid job-container identifier") from exc
        container_ids = tuple(dict.fromkeys(values))
        if any(not _CONTAINER_ID.fullmatch(value) for value in container_ids):
            raise SandboxSmokeFailed("Docker returned an invalid job-container identifier")
        return container_ids

    def smoke(self) -> SandboxSmokeReport:
        """Run the immutable fixture; never accepts commands or falls back to the host."""
        endpoint = self._require_local_docker_endpoint()
        image_id = self._resolve_local_image(endpoint)
        self._verify_required_image(image_id)
        container_name = f"evoagent-smoke-{uuid.uuid4().hex}"
        command = self._run_command(
            image_id,
            container_name,
            endpoint,
            experiment_id=self._experiment_id,
            job_id=self._job_id,
        )
        try:
            result = subprocess.run(
                command,
                check=False,
                shell=False,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=self.limits.runtime_seconds + 8,
                env=_docker_environment(),
            )
        except FileNotFoundError as exc:
            raise DockerUnavailableError("Docker executable is unavailable") from exc
        except subprocess.TimeoutExpired as exc:
            raise SandboxSmokeFailed("fixed sandbox fixture exceeded its wall-time limit") from exc
        finally:
            self._remove_container(container_name, endpoint)
        if result.returncode != 0:
            if _looks_like_engine_error(result.stderr):
                raise DockerUnavailableError("Docker engine is unavailable")
            raise SandboxSmokeFailed("Docker rejected or failed the fixed sandbox fixture")
        if len(result.stdout) > 65_536:
            raise SandboxSmokeFailed("fixed sandbox fixture returned oversized output")
        try:
            payload = json.loads(result.stdout.decode("utf-8", errors="strict"))
            report = SandboxSmokeReport.model_validate(
                payload
                | {
                    "image_reference": self.image_reference,
                    "image_id": image_id,
                }
            )
        except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError) as exc:
            raise SandboxSmokeFailed(
                "fixed sandbox fixture returned invalid verification data"
            ) from exc
        self._verify_report(report)
        return report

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
        """Run a fixed callable without mounts, network, env secrets, or host fallback."""
        if len(source.encode("utf-8")) > 100_000:
            raise SandboxExecutionFailed("candidate source exceeds its byte limit")
        if not function_name.isidentifier() or timeout_seconds <= 0:
            raise ValueError("coding task callable or timeout is invalid")
        if not _IMAGE_ID.fullmatch(image_digest):
            raise ValueError("coding task runtime must be pinned to a SHA-256 image identity")
        endpoint = self._require_local_docker_endpoint()
        image_id = self._resolve_local_image(endpoint)
        if image_id != image_digest:
            raise DockerUnavailableError("local sandbox image differs from the frozen runtime")
        self._verify_required_image(image_id)
        container_name = f"evoagent-task-{uuid.uuid4().hex}"
        command = self._task_command(
            image_id,
            container_name,
            endpoint,
            experiment_id=self._experiment_id,
            job_id=self._job_id,
        )
        payload = json.dumps(
            {
                "source": source,
                "function_name": function_name,
                "argument": argument,
                "timeout_seconds": min(timeout_seconds, self.limits.runtime_seconds),
            },
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        if len(payload) > max_payload_bytes:
            raise SandboxExecutionFailed("coding task payload exceeds its byte limit")
        did_timeout = False
        try:
            result = subprocess.run(
                command,
                check=False,
                shell=False,
                input=payload,
                capture_output=True,
                timeout=min(timeout_seconds, self.limits.runtime_seconds) + 2,
                env=_docker_environment(),
            )
        except FileNotFoundError as exc:
            raise DockerUnavailableError("Docker executable is unavailable") from exc
        except subprocess.TimeoutExpired:
            did_timeout = True
            result = None
        finally:
            self._remove_container(container_name, endpoint)
        if did_timeout:
            return SandboxCallResult(status="timeout")
        assert result is not None
        if result.returncode != 0:
            if _looks_like_engine_error(result.stderr):
                raise DockerUnavailableError("Docker engine became unavailable during a task")
            raise SandboxExecutionFailed("restricted coding task container failed")
        if len(result.stdout) > 65_536:
            raise SandboxExecutionFailed("restricted coding task returned oversized output")
        try:
            response = json.loads(result.stdout.decode("utf-8", errors="strict"))
            return SandboxCallResult.model_validate(response)
        except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError) as exc:
            raise SandboxExecutionFailed("restricted coding task returned invalid output") from exc

    def _resolve_local_image(self, endpoint: str | None = None) -> str:
        selected_endpoint = endpoint or self._require_local_docker_endpoint()
        try:
            result = subprocess.run(
                [
                    self.docker_executable,
                    f"--host={selected_endpoint}",
                    "image",
                    "inspect",
                    "--format={{.Id}}",
                    self.image_reference,
                ],
                check=False,
                shell=False,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=5,
                env=_docker_environment(),
            )
        except FileNotFoundError as exc:
            raise DockerUnavailableError("Docker executable is unavailable") from exc
        except subprocess.TimeoutExpired as exc:
            raise DockerUnavailableError(
                "Docker engine did not respond to local image inspection"
            ) from exc
        if result.returncode != 0:
            if _looks_like_engine_error(result.stderr):
                raise DockerUnavailableError("Docker engine is unavailable")
            raise DockerUnavailableError("requested sandbox image is not available locally")
        try:
            image_id = result.stdout.decode("ascii", errors="strict").strip()
        except UnicodeDecodeError as exc:
            raise DockerUnavailableError("Docker returned an invalid local image identity") from exc
        if not _IMAGE_ID.fullmatch(image_id):
            raise DockerUnavailableError("Docker did not return a content-addressed image identity")
        return image_id

    def _require_local_docker_endpoint(self) -> str:
        context = os.environ.get("DOCKER_CONTEXT")
        endpoint = os.environ.get("DOCKER_HOST")
        if context is None and endpoint is None:
            result = self._docker_control_command("context", "show")
            if result.returncode != 0:
                raise DockerUnavailableError("could not resolve the active local Docker context")
            context = result.stdout.decode("utf-8", errors="ignore").strip()
        if context is not None:
            result = self._docker_control_command(
                "context",
                "inspect",
                "--format={{.Endpoints.docker.Host}}",
                context,
            )
            if result.returncode != 0:
                raise DockerUnavailableError("could not inspect the active Docker context")
            endpoint = result.stdout.decode("utf-8", errors="ignore").strip()
        if endpoint is None or not _is_supported_local_docker_endpoint(endpoint):
            raise DockerUnavailableError(
                "sandbox requires a local named-pipe or Unix-socket Docker engine"
            )
        return endpoint

    def _docker_control_command(self, *arguments: str) -> subprocess.CompletedProcess[bytes]:
        try:
            return subprocess.run(
                [self.docker_executable, *arguments],
                check=False,
                shell=False,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=5,
                env=_docker_environment(),
            )
        except FileNotFoundError as exc:
            raise DockerUnavailableError("Docker executable is unavailable") from exc
        except subprocess.TimeoutExpired as exc:
            raise DockerUnavailableError("Docker context inspection timed out") from exc

    def _run_command(
        self,
        image_id: str,
        container_name: str,
        endpoint: str,
        *,
        experiment_id: str | None = None,
        job_id: str | None = None,
    ) -> list[str]:
        command = [
            self.docker_executable,
            f"--host={endpoint}",
            "run",
            "--pull=never",
            "--rm",
            f"--name={container_name}",
        ]
        command.extend(_job_container_labels(experiment_id, job_id))
        command.extend([
            "--network=none",
            # Docker uses a private PID namespace by default; `--pid=private` is invalid.
            "--ipc=private",
            "--user=65532:65532",
            "--read-only",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges:true",
            f"--pids-limit={self.limits.pids}",
            f"--memory={self.limits.memory_bytes}",
            f"--memory-swap={self.limits.memory_bytes}",
            f"--cpus={self.limits.cpu_cores:g}",
            f"--tmpfs=/tmp:rw,noexec,nosuid,nodev,size={self.limits.tmpfs_bytes}",
            "--ulimit=core=0:0",
            "--ulimit=nofile=64:64",
            "--entrypoint=python",
            image_id,
            "-I",
            "-c",
            _SAFE_FIXTURE,
        ])
        return command

    def _task_command(
        self,
        image_id: str,
        container_name: str,
        endpoint: str,
        *,
        experiment_id: str | None = None,
        job_id: str | None = None,
    ) -> list[str]:
        command = [
            self.docker_executable,
            f"--host={endpoint}",
            "run",
            "--pull=never",
            "--rm",
            "--interactive",
            f"--name={container_name}",
        ]
        command.extend(_job_container_labels(experiment_id, job_id))
        command.extend([
            "--network=none",
            "--ipc=private",
            "--user=65532:65532",
            "--read-only",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges:true",
            f"--pids-limit={self.limits.pids}",
            f"--memory={self.limits.memory_bytes}",
            f"--memory-swap={self.limits.memory_bytes}",
            f"--cpus={self.limits.cpu_cores:g}",
            f"--tmpfs=/tmp:rw,noexec,nosuid,nodev,size={self.limits.tmpfs_bytes}",
            "--ulimit=core=0:0",
            "--ulimit=nofile=64:64",
            "--entrypoint=python",
            image_id,
            "-I",
            "-c",
            _CODING_TASK_HARNESS,
        ])
        return command

    def _verify_required_image(self, image_id: str) -> None:
        if self.required_image_id is not None and image_id != self.required_image_id:
            raise DockerUnavailableError("local sandbox image differs from the frozen runtime")

    def _verify_report(self, report: SandboxSmokeReport) -> None:
        if report.uid == 0:
            raise SandboxSmokeFailed("sandbox fixture ran as root")
        try:
            if int(report.cap_eff, 16) != 0:
                raise SandboxSmokeFailed("sandbox retains effective Linux capabilities")
        except ValueError as exc:
            raise SandboxSmokeFailed("sandbox capability report is invalid") from exc
        if not report.no_new_privs or not report.rootfs_read_only or not report.tmpfs_writable:
            raise SandboxSmokeFailed(
                "sandbox filesystem or privilege restrictions were not verified"
            )
        if not report.network_blocked or report.docker_socket_visible:
            raise SandboxSmokeFailed("sandbox network or Docker socket isolation was not verified")
        if report.memory_limit_bytes > self.limits.memory_bytes:
            raise SandboxSmokeFailed("sandbox memory cgroup exceeds the configured limit")
        if report.pids_limit > self.limits.pids:
            raise SandboxSmokeFailed("sandbox PID cgroup exceeds the configured limit")
        if report.cpu_cores > self.limits.cpu_cores + 0.01:
            raise SandboxSmokeFailed("sandbox CPU cgroup exceeds the configured limit")

    def _remove_container(self, container_name: str, endpoint: str) -> None:
        try:
            result = subprocess.run(
                [self.docker_executable, f"--host={endpoint}", "rm", "--force", container_name],
                check=False,
                shell=False,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=5,
                env=_docker_environment(),
            )
        except FileNotFoundError as exc:
            # The run command may already have created a container before cleanup.
            # If Docker vanished, absence of a cleanup command is not proof of removal.
            raise DockerUnavailableError(
                "Docker executable disappeared; container cleanup could not be verified"
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise SandboxSmokeFailed(
                "container cleanup timed out and could not be verified"
            ) from exc
        except OSError as exc:
            raise DockerUnavailableError(
                "Docker became unavailable; container cleanup could not be verified"
            ) from exc
        if result.returncode == 0 or _looks_like_missing_container(result.stderr or b""):
            return
        if _looks_like_engine_error(result.stderr or b""):
            raise DockerUnavailableError(
                "Docker engine became unavailable; container cleanup could not be verified"
            )
        raise SandboxSmokeFailed("container cleanup failed and could not be verified")


def _looks_like_engine_error(stderr: bytes) -> bool:
    message = stderr.decode("utf-8", errors="ignore").casefold()
    return any(
        marker in message
        for marker in (
            "cannot connect to the docker daemon",
            "failed to connect to the docker api",
            "error during connect",
            "is the docker daemon running",
            "no such file or directory",
            "the system cannot find the file specified",
        )
    )


def _job_container_labels(
    experiment_id: str | None,
    job_id: str | None,
) -> list[str]:
    if (experiment_id is None) != (job_id is None):
        raise ValueError("sandbox job labels require both experiment and job IDs")
    if experiment_id is None or job_id is None:
        return []
    if not _EXECUTION_ID.fullmatch(experiment_id) or not _EXECUTION_ID.fullmatch(job_id):
        raise ValueError("sandbox job labels contain an invalid identifier")
    return [
        f"--label=evoagent.experiment_id={experiment_id}",
        f"--label=evoagent.job_id={job_id}",
    ]


def _looks_like_missing_container(stderr: bytes) -> bool:
    message = stderr.decode("utf-8", errors="ignore").casefold()
    return "no such container" in message or "not found" in message


def _docker_environment() -> dict[str, str]:
    keep = (
        "PATH",
        "SYSTEMROOT",
        "WINDIR",
        "TEMP",
        "TMP",
        "USERPROFILE",
        "DOCKER_CONFIG",
    )
    return {key: os.environ[key] for key in keep if key in os.environ}


def _is_supported_local_docker_endpoint(endpoint: str) -> bool:
    if any(ord(character) < 0x20 for character in endpoint):
        return False
    parsed = urlsplit(endpoint)
    if parsed.netloc or parsed.query or parsed.fragment:
        return False
    if os.name == "nt":
        prefix = "//./pipe/"
        if parsed.scheme != "npipe" or not parsed.path.startswith(prefix):
            return False
        pipe_name = parsed.path.removeprefix(prefix)
        return bool(pipe_name) and not any(character in pipe_name for character in "/\\%")
    return parsed.scheme == "unix" and parsed.path.startswith("/") and parsed.path != "/"
