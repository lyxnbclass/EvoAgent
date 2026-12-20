from __future__ import annotations

import os
import subprocess
import sys
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from evoagent.storage.process_supervision import (
    ProcessSupervisionError,
    _run_linux_process_group,
    _run_windows_job,
    _WindowsProcess,
    is_process_running,
    run_supervised_process,
)

_ROOT = Path(__file__).resolve().parents[1]


class ProcessSupervisionTests(unittest.TestCase):
    def test_normal_process_completes_and_is_reaped(self) -> None:
        with TemporaryDirectory(prefix="m6-supervision-normal-") as directory:
            pid_file = Path(directory) / "pid.txt"
            result = run_supervised_process(
                [
                    sys.executable,
                    "-c",
                    "import os, pathlib; "
                    "pathlib.Path(os.environ['PID_FILE']).write_text(str(os.getpid()))",
                ],
                cwd=str(_ROOT),
                env={**os.environ, "PID_FILE": str(pid_file)},
                timeout_seconds=5,
            )
            child_pid = int(pid_file.read_text(encoding="ascii"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(is_process_running(child_pid))

    def test_timeout_terminates_and_waits_for_grandchild(self) -> None:
        with TemporaryDirectory(prefix="m6-supervision-timeout-") as directory:
            pid_file = Path(directory) / "pids.txt"
            child_code = (
                "import os,pathlib,subprocess,sys,time; "
                "p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(120)']); "
                "pathlib.Path(os.environ['PID_FILE']).write_text(f'{os.getpid()} {p.pid}'); "
                "time.sleep(120)"
            )
            environment = {**os.environ, "PID_FILE": str(pid_file)}
            with self.assertRaises(subprocess.TimeoutExpired):
                run_supervised_process(
                    [sys.executable, "-c", child_code],
                    cwd=str(_ROOT),
                    env=environment,
                    timeout_seconds=1,
                )
            pids = tuple(map(int, pid_file.read_text(encoding="ascii").split()))
            self._assert_processes_stopped(pids)

    def test_hard_parent_termination_stops_child_and_grandchild_os_processes(self) -> None:
        with TemporaryDirectory(prefix="m6-supervision-parent-death-") as directory:
            root = Path(directory)
            target_code = _hard_stop_target_code()
            target_file = root / "target.py"
            target_file.write_text(target_code, encoding="utf-8")
            pids_file = root / "pids.txt"
            helper_code = (
                "import os,sys; from evoagent.storage.process_supervision import "
                "run_supervised_process; "
                "run_supervised_process([sys.executable, sys.argv[1]], cwd=sys.argv[2], "
                "env={**os.environ, 'PID_FILE': sys.argv[3]}, timeout_seconds=60)"
            )
            helper = subprocess.Popen(
                [sys.executable, "-c", helper_code, str(target_file), str(_ROOT), str(pids_file)],
                cwd=_ROOT,
                env={**os.environ, "EVOAGENT_ALLOW_REAL": "0"},
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            try:
                self._wait_for_file(pids_file, timeout=10)
                pids = tuple(map(int, pids_file.read_text(encoding="ascii").split()))
                helper_pid = helper.pid
                helper.kill()
                helper.wait(timeout=5)
                print(
                    f"hard-stop supervisor exited: pid={helper_pid} "
                    f"returncode={helper.returncode}"
                )
                self._assert_processes_stopped(pids)
            finally:
                if helper.poll() is None:
                    helper.kill()
                    helper.wait(timeout=5)
                if pids_file.exists():
                    self._kill_leftovers(
                        tuple(map(int, pids_file.read_text(encoding="ascii").split()))
                    )

    def test_windows_job_initialization_failure_fails_before_process_creation(self) -> None:
        with (
            patch(
                "evoagent.storage.process_supervision._create_kill_on_close_job",
                side_effect=ProcessSupervisionError("injected Job Object failure"),
            ),
            patch(
                "evoagent.storage.process_supervision._create_windows_process_in_job"
            ) as create_process,
        ):
            with self.assertRaisesRegex(ProcessSupervisionError, "injected"):
                _run_windows_job(
                    [sys.executable, "-c", "pass"],
                    str(_ROOT),
                    dict(os.environ),
                    1,
                )
        create_process.assert_not_called()

    def test_windows_job_association_failure_fails_before_child_resume(self) -> None:
        with (
            patch("evoagent.storage.process_supervision._create_kill_on_close_job", return_value=7),
            patch(
                "evoagent.storage.process_supervision._create_windows_process_in_job",
                side_effect=ProcessSupervisionError("injected job association failure"),
            ) as create_process,
            patch("evoagent.storage.process_supervision._resume_windows_child") as resume,
            patch("evoagent.storage.process_supervision._close_handle") as close_handle,
        ):
            with self.assertRaisesRegex(ProcessSupervisionError, "association"):
                _run_windows_job(
                    [sys.executable, "-c", "raise SystemExit('must not run')"],
                    str(_ROOT),
                    dict(os.environ),
                    1,
                )
        create_process.assert_called_once()
        resume.assert_not_called()
        close_handle.assert_called_once_with(unittest.mock.ANY, 7)

    def test_windows_resume_failure_terminates_atomic_job_child(self) -> None:
        process = _WindowsProcess(10, 11, 123, 12, 13)
        with (
            patch("evoagent.storage.process_supervision._create_kill_on_close_job", return_value=7),
            patch(
                "evoagent.storage.process_supervision._create_windows_process_in_job",
                return_value=process,
            ),
            patch(
                "evoagent.storage.process_supervision._resume_windows_child",
                side_effect=ProcessSupervisionError("injected resume failure"),
            ),
            patch("evoagent.storage.process_supervision._terminate_job_and_wait") as stop,
            patch("evoagent.storage.process_supervision._close_handle"),
        ):
            with self.assertRaisesRegex(ProcessSupervisionError, "resume"):
                _run_windows_job(
                    [sys.executable, "-c", "pass"],
                    str(_ROOT),
                    dict(os.environ),
                    1,
                )
        stop.assert_called_once()

    def test_startup_exception_does_not_fall_back_to_unmanaged_execution(self) -> None:
        with patch(
            "evoagent.storage.process_supervision.subprocess.Popen",
            side_effect=OSError("injected process creation failure"),
        ) as popen:
            with self.assertRaisesRegex(OSError, "injected"):
                _run_linux_process_group(
                    [sys.executable, "-c", "pass"],
                    cwd=str(_ROOT),
                    env=dict(os.environ),
                    timeout_seconds=1,
                )
        popen.assert_called_once()

    def test_keyboard_interrupt_runs_tree_termination_path(self) -> None:
        process = Mock()
        process.pid = 123
        process.communicate.side_effect = KeyboardInterrupt
        process.stdout = None
        process.stderr = None
        with (
            patch(
                "evoagent.storage.process_supervision.subprocess.Popen",
                return_value=process,
            ),
            patch("evoagent.storage.process_supervision._stop_linux_group") as stop,
        ):
            with self.assertRaises(KeyboardInterrupt):
                _run_linux_process_group(
                    [sys.executable, "-c", "pass"],
                    cwd=str(_ROOT),
                    env=dict(os.environ),
                    timeout_seconds=1,
                )
        stop.assert_called_once_with(process)

    def test_keyboard_interrupt_stops_real_child_and_grandchild_processes(self) -> None:
        with TemporaryDirectory(prefix="m6-supervision-cancel-") as directory:
            root = Path(directory)
            pids_file = root / "pids.txt"
            cancelled_file = root / "cancelled.txt"
            target_code = (
                "import os,pathlib,subprocess,sys,time; "
                "p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(120)']); "
                "pathlib.Path(os.environ['PID_FILE']).write_text("
                "f'{os.getpid()} {p.pid}', encoding='ascii'); time.sleep(120)"
            )
            helper_code = "\n".join(
                (
                    "import _thread, os, pathlib, sys, threading, time",
                    "from evoagent.storage.process_supervision import run_supervised_process",
                    "pid_file = pathlib.Path(sys.argv[1])",
                    "def interrupt_after_start():",
                    "    deadline = time.monotonic() + 8",
                    "    while not pid_file.exists() and time.monotonic() < deadline:",
                    "        time.sleep(0.01)",
                    "    _thread.interrupt_main()",
                    "threading.Thread(target=interrupt_after_start, daemon=True).start()",
                    "try:",
                    "    run_supervised_process(",
                    "        [sys.executable, '-c', sys.argv[3]], cwd=sys.argv[4],",
                    "        env={**os.environ, 'PID_FILE': str(pid_file)}, timeout_seconds=30)",
                    "except KeyboardInterrupt:",
                    "    pathlib.Path(sys.argv[2]).write_text('cancelled', encoding='ascii')",
                    "    raise SystemExit(130)",
                )
            )
            helper = subprocess.Popen(
                [
                    sys.executable,
                    "-c",
                    helper_code,
                    str(pids_file),
                    str(cancelled_file),
                    target_code,
                    str(_ROOT),
                ],
                cwd=_ROOT,
                env={**os.environ, "EVOAGENT_ALLOW_REAL": "0"},
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            try:
                helper.wait(timeout=12)
                self.assertEqual(helper.returncode, 130)
                self.assertTrue(cancelled_file.exists())
                pids = tuple(map(int, pids_file.read_text(encoding="ascii").split()))
                self._assert_processes_stopped(pids)
                print(f"cancelled process tree verified exited: pids={pids}")
            finally:
                if helper.poll() is None:
                    helper.kill()
                    helper.wait(timeout=5)
                if pids_file.exists():
                    self._kill_leftovers(
                        tuple(map(int, pids_file.read_text(encoding="ascii").split()))
                    )

    @classmethod
    def _wait_for_file(cls, path: Path, *, timeout: float) -> None:
        deadline = time.monotonic() + timeout
        while not path.exists() and time.monotonic() < deadline:
            time.sleep(0.025)
        if not path.exists():
            raise AssertionError(f"timed out waiting for {path.name}")

    @classmethod
    def _assert_processes_stopped(cls, process_ids: tuple[int, ...]) -> None:
        deadline = time.monotonic() + 5
        while any(is_process_running(pid) for pid in process_ids) and time.monotonic() < deadline:
            time.sleep(0.025)
        alive = tuple(pid for pid in process_ids if is_process_running(pid))
        if alive:
            cls._kill_leftovers(alive)
            raise AssertionError(f"supervised processes remain alive: {alive}")

    @staticmethod
    def _kill_leftovers(process_ids: tuple[int, ...]) -> None:
        for process_id in process_ids:
            if not is_process_running(process_id):
                continue
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(process_id), "/T", "/F"],
                    check=False,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                )
            else:
                os.kill(process_id, 9)


def _hard_stop_target_code() -> str:
    return "\n".join(
        (
            "import os, pathlib, signal, subprocess, sys, time",
            "if sys.platform.startswith('linux'):",
            "    import ctypes",
            "    libc = ctypes.CDLL(None, use_errno=True)",
            "    expected = int(os.environ['EVOAGENT_EXPECTED_PARENT_PID'])",
            "    if libc.prctl(1, signal.SIGTERM, 0, 0, 0) != 0:",
            "        raise OSError(ctypes.get_errno(), 'prctl failed')",
            "    def stop_group(signum, frame):",
            "        del signum, frame",
            "        os.killpg(os.getpgrp(), signal.SIGKILL)",
            "        os._exit(128 + signal.SIGTERM)",
            "    signal.signal(signal.SIGTERM, stop_group)",
            "    if os.getppid() != expected:",
            "        stop_group(signal.SIGTERM, None)",
            "grandchild = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])",
            "pathlib.Path(os.environ['PID_FILE']).write_text(",
            "    f'{os.getpid()} {grandchild.pid}', encoding='ascii')",
            "time.sleep(120)",
        )
    )


if __name__ == "__main__":
    unittest.main()
