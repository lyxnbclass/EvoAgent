"""Docker-only, fixed-fixture sandbox smoke verification."""

from __future__ import annotations

import json
import os
import re
import subprocess
import uuid
from typing import Final
from urllib.parse import urlsplit

from pydantic import Field

from evoagent.core.contracts import ContractModel

_IMAGE_REFERENCE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@-]{0,254}$")
_IMAGE_ID: Final[re.Pattern[str]] = re.compile(r"^sha256:[0-9a-f]{64}$")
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


class SandboxError(RuntimeError):
    """Sandbox fixture could not be safely executed or verified."""


class DockerUnavailableError(SandboxError):
    """Docker CLI, engine, or the requested local image is unavailable."""


class SandboxSmokeFailed(SandboxError):
    """The fixed container fixture failed an isolation check."""


class DockerSandbox:
    """Run only a fixed harmless smoke fixture in a restricted container."""

    def __init__(
        self,
        image_reference: str,
        *,
        limits: SandboxLimits | None = None,
        docker_executable: str = "docker",
    ) -> None:
        if not _IMAGE_REFERENCE.fullmatch(image_reference):
            raise ValueError("sandbox image reference contains unsupported characters")
        self.image_reference = image_reference
        self.limits = limits or SandboxLimits()
        self.docker_executable = docker_executable

    def smoke(self) -> SandboxSmokeReport:
        """Run the immutable fixture; never accepts commands or falls back to the host."""
        endpoint = self._require_local_docker_endpoint()
        image_id = self._resolve_local_image(endpoint)
        container_name = f"evoagent-smoke-{uuid.uuid4().hex}"
        command = self._run_command(image_id, container_name, endpoint)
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

    def _run_command(self, image_id: str, container_name: str, endpoint: str) -> list[str]:
        return [
            self.docker_executable,
            f"--host={endpoint}",
            "run",
            "--pull=never",
            "--rm",
            f"--name={container_name}",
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
        ]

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
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                env=_docker_environment(),
            )
        except FileNotFoundError:
            return
        except subprocess.TimeoutExpired as exc:
            raise SandboxSmokeFailed("container cleanup could not be verified") from exc
        except OSError as exc:
            raise SandboxSmokeFailed("container cleanup could not be verified") from exc
        if result.returncode != 0 and not _looks_like_missing_container(result.stderr):
            raise SandboxSmokeFailed("container cleanup could not be verified")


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
