from __future__ import annotations

import json
import os
import subprocess
import unittest
from unittest.mock import patch

from evoagent.runtime.sandbox import (
    DockerSandbox,
    DockerUnavailableError,
    SandboxLimits,
    SandboxSmokeFailed,
    _docker_environment,
)


class DockerSandboxTests(unittest.TestCase):
    def setUp(self) -> None:
        self.sandbox = DockerSandbox("python:3.12-slim-bookworm")
        self.image_id = "sha256:" + "a" * 64

    def test_command_contains_restrictions_and_accepts_no_user_command(self) -> None:
        endpoint = "unix:///var/run/docker.sock"
        command = self.sandbox._run_command(self.image_id, "evoagent-smoke-test", endpoint)
        joined = " ".join(command)
        self.assertEqual(command[:3], ["docker", f"--host={endpoint}", "run"])
        self.assertNotIn("--pid=private", command)
        self.assertNotIn("--pid=host", command)
        self.assertIn("--ipc=private", command)
        self.assertNotIn("--ipc=host", command)
        for expected in (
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
            self.assertIn(expected, command)
        self.assertNotIn("--privileged", command)
        self.assertNotIn("--mount", command)
        self.assertNotIn("-v", command)
        self.assertEqual(command[-4:], [self.image_id, "-I", "-c", command[-1]])
        self.assertIn("connect_ex", command[-1])
        self.assertIn("errno.ENETUNREACH", command[-1])
        self.assertIn("errno.EHOSTUNREACH", command[-1])
        self.assertNotIn("/var/run/docker.sock", " ".join(command[3:-1]))
        self.assertIn("--tmpfs=/tmp:rw,noexec,nosuid,nodev,size=16777216", joined)

    def test_remote_docker_endpoint_is_rejected_without_invoking_docker(self) -> None:
        with patch.dict(os.environ, {"DOCKER_HOST": "tcp://example.invalid:2375"}, clear=True):
            with patch("evoagent.runtime.sandbox.subprocess.run") as run:
                with self.assertRaises(DockerUnavailableError):
                    self.sandbox._resolve_local_image()
        run.assert_not_called()

    def test_local_windows_npipe_endpoint_is_accepted(self) -> None:
        endpoint = "npipe:////./pipe/dockerDesktopLinuxEngine"
        with patch("evoagent.runtime.sandbox.os.name", "nt"):
            with patch.dict(os.environ, {"DOCKER_HOST": endpoint}, clear=True):
                self.assertEqual(self.sandbox._require_local_docker_endpoint(), endpoint)

    def test_remote_windows_npipe_endpoint_is_rejected(self) -> None:
        endpoint = "npipe:////remote-host/pipe/docker_engine"
        with patch("evoagent.runtime.sandbox.os.name", "nt"):
            with patch.dict(os.environ, {"DOCKER_HOST": endpoint}, clear=True):
                with patch("evoagent.runtime.sandbox.subprocess.run") as run:
                    with self.assertRaises(DockerUnavailableError):
                        self.sandbox._require_local_docker_endpoint()
        run.assert_not_called()

    def test_docker_subprocess_environment_cannot_override_checked_endpoint(self) -> None:
        with patch.dict(
            os.environ,
            {
                "DOCKER_CONTEXT": "untrusted-remote",
                "DOCKER_HOST": "tcp://example.invalid:2375",
                "DOCKER_TLS_VERIFY": "1",
                "DOCKER_CERT_PATH": "C:/untrusted/certs",
            },
            clear=False,
        ):
            environment = _docker_environment()
        self.assertNotIn("DOCKER_CONTEXT", environment)
        self.assertNotIn("DOCKER_HOST", environment)
        self.assertNotIn("DOCKER_TLS_VERIFY", environment)
        self.assertNotIn("DOCKER_CERT_PATH", environment)

    def test_engine_unavailable_refuses_smoke_without_host_fallback(self) -> None:
        endpoint = "unix:///var/run/docker.sock"
        with patch.object(self.sandbox, "_require_local_docker_endpoint", return_value=endpoint):
            with patch(
                "evoagent.runtime.sandbox.subprocess.run",
                side_effect=[
                    subprocess.CompletedProcess(
                        args=["docker", "image", "inspect"],
                        returncode=1,
                        stdout=b"",
                        stderr=b"failed to connect to the Docker API",
                    )
                ],
            ) as run:
                with self.assertRaises(DockerUnavailableError):
                    self.sandbox.smoke()
        self.assertEqual(run.call_count, 1)
        self.assertEqual(
            run.call_args.args[0][:4],
            ["docker", f"--host={endpoint}", "image", "inspect"],
        )

    def test_successful_fixture_report_requires_all_isolation_checks(self) -> None:
        fixture_result = {
            "uid": 65532,
            "cap_eff": "0000000000000000",
            "no_new_privs": True,
            "rootfs_read_only": True,
            "tmpfs_writable": True,
            "network_blocked": True,
            "docker_socket_visible": False,
            "memory_limit_bytes": 134_217_728,
            "pids_limit": 16,
            "cpu_cores": 0.5,
        }
        endpoint = "unix:///var/run/docker.sock"
        with patch.object(self.sandbox, "_require_local_docker_endpoint", return_value=endpoint):
            with patch(
                "evoagent.runtime.sandbox.subprocess.run",
                side_effect=[
                    subprocess.CompletedProcess(
                        args=["docker", "image", "inspect"],
                        returncode=0,
                        stdout=self.image_id.encode(),
                        stderr=b"",
                    ),
                    subprocess.CompletedProcess(
                        args=["docker", "run"],
                        returncode=0,
                        stdout=json.dumps(fixture_result).encode(),
                        stderr=b"",
                    ),
                    subprocess.CompletedProcess(
                        args=["docker", "rm"], returncode=0, stdout=b"", stderr=b""
                    ),
                ],
            ) as run:
                report = self.sandbox.smoke()
        self.assertEqual(report.uid, 65532)
        self.assertEqual(report.image_id, self.image_id)
        for call in run.call_args_list:
            self.assertEqual(call.args[0][1], f"--host={endpoint}")
            self.assertNotIn("DOCKER_HOST", call.kwargs["env"])
            self.assertNotIn("DOCKER_CONTEXT", call.kwargs["env"])
            self.assertNotIn("DOCKER_TLS_VERIFY", call.kwargs["env"])

    def test_resource_policy_rejects_unbounded_or_excessive_values(self) -> None:
        with self.assertRaises(ValueError):
            SandboxLimits(memory_bytes=1_073_741_824)
        with self.assertRaises(ValueError):
            SandboxLimits(runtime_seconds=0)

    def test_report_rejects_unverified_network_and_resource_limits(self) -> None:
        report = {
            "image_reference": "python:3.12-slim-bookworm",
            "image_id": self.image_id,
            "uid": 65532,
            "cap_eff": "0000000000000000",
            "no_new_privs": True,
            "rootfs_read_only": True,
            "tmpfs_writable": True,
            "network_blocked": False,
            "docker_socket_visible": False,
            "memory_limit_bytes": 134_217_728,
            "pids_limit": 16,
            "cpu_cores": 0.5,
        }
        with self.assertRaises(SandboxSmokeFailed):
            self.sandbox._verify_report(self.sandbox_report(report))

    @staticmethod
    def sandbox_report(payload: dict[str, object]):
        from evoagent.runtime.sandbox import SandboxSmokeReport

        return SandboxSmokeReport.model_validate(payload)
