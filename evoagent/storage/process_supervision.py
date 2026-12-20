"""Fail-closed process-tree supervision for frozen Worker subprocesses."""

from __future__ import annotations

import locale
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

_SIGKILL_NAME = "SIGKILL"


class ProcessSupervisionError(RuntimeError):
    """The frozen child could not be placed under reliable lifecycle supervision."""


@dataclass(frozen=True, slots=True)
class _WindowsProcess:
    process_handle: int
    thread_handle: int
    process_id: int
    stdout_handle: int
    stderr_handle: int


def is_process_running(process_id: int) -> bool:
    """Return whether a prior Worker PID is still present; uncertainty is fail-closed."""
    if process_id < 1:
        raise ValueError("process ID must be positive")
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel32.OpenProcess(0x00100000, False, process_id)  # SYNCHRONIZE
        if not handle:
            error = ctypes.get_last_error()
            if error == 87:  # ERROR_INVALID_PARAMETER means that PID is not present.
                return False
            if error == 5:  # ERROR_ACCESS_DENIED means a process may still be alive.
                return True
            raise ProcessSupervisionError(f"OpenProcess failed (winerror={error})")
        try:
            return bool(
                kernel32.WaitForSingleObject(handle, 0) == 0x00000102  # WAIT_TIMEOUT
            )
        finally:
            kernel32.CloseHandle(handle)
    if sys.platform.startswith("linux"):
        state = _linux_process_state(process_id)
        if state is not None:
            return state not in {"Z", "X"}
    try:
        os.kill(process_id, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def is_process_tree_running(process_id: int) -> bool:
    """Check a frozen Worker's session group, including descendants on Linux."""
    if os.name != "nt" and sys.platform.startswith("linux"):
        try:
            entries = os.scandir("/proc")
        except OSError:
            return is_process_running(process_id)
        with entries:
            for item in entries:
                if not item.name.isdecimal():
                    continue
                state, process_group = _linux_process_group(item.path)
                if process_group == process_id and state not in {None, "Z", "X"}:
                    return True
        return False
    return is_process_running(process_id)


def _linux_process_state(process_id: int) -> str | None:
    state, _process_group = _linux_process_group(f"/proc/{process_id}")
    return state


def _linux_process_group(process_path: str) -> tuple[str | None, int | None]:
    try:
        with open(os.path.join(process_path, "stat"), encoding="ascii") as stream:
            content = stream.read()
    except OSError:
        return None, None
    closing_parenthesis = content.rfind(")")
    if closing_parenthesis < 0:
        return None, None
    fields = content[closing_parenthesis + 1 :].split()
    if len(fields) < 3:
        return None, None
    try:
        return fields[0], int(fields[2])
    except ValueError:
        return None, None


def run_supervised_process(
    command: Sequence[str],
    *,
    cwd: str,
    env: dict[str, str],
    timeout_seconds: float | None,
) -> subprocess.CompletedProcess[str]:
    """Run one command and terminate its process tree on every exit path."""
    if os.name == "nt":
        return _run_windows_job(command, cwd, env, timeout_seconds)
    if sys.platform.startswith("linux"):
        return _run_linux_process_group(command, cwd, env, timeout_seconds)
    raise ProcessSupervisionError("this platform has no supported process-tree supervisor")


def _run_linux_process_group(
    command: Sequence[str],
    cwd: str,
    env: dict[str, str],
    timeout_seconds: float | None,
) -> subprocess.CompletedProcess[str]:
    child_env = dict(env)
    child_env["EVOAGENT_EXPECTED_PARENT_PID"] = str(os.getpid())
    process = subprocess.Popen(
        list(command),
        cwd=cwd,
        env=child_env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
        close_fds=True,
    )
    try:
        stdout, stderr = process.communicate(timeout=timeout_seconds)
    except BaseException:
        _stop_linux_group(process)
        raise

    _stop_linux_group(process)
    return subprocess.CompletedProcess(command, process.returncode or 0, stdout, stderr)


def _stop_linux_group(process: subprocess.Popen[str]) -> None:
    process_group_id = process.pid
    _signal_linux_group(process_group_id, signal.SIGTERM)
    try:
        process.wait(timeout=0.75)
    except subprocess.TimeoutExpired:
        pass
    if _linux_group_exists(process_group_id):
        _signal_linux_group(
            process_group_id,
            signal.Signals(getattr(signal, _SIGKILL_NAME)),
        )
    if process.poll() is None:
        process.wait(timeout=5)
    _wait_linux_group_exit(process_group_id)
    if process.stdout is not None:
        process.stdout.close()
    if process.stderr is not None:
        process.stderr.close()


def _signal_linux_group(process_group_id: int, signum: signal.Signals) -> None:
    kill_process_group = getattr(os, "killpg", None)
    if kill_process_group is None:
        raise ProcessSupervisionError("process-group signals are unavailable on this platform")
    try:
        kill_process_group(process_group_id, signum)
    except ProcessLookupError:
        return


def _linux_group_exists(process_group_id: int) -> bool:
    kill_process_group = getattr(os, "killpg", None)
    if kill_process_group is None:
        raise ProcessSupervisionError("process-group checks are unavailable on this platform")
    try:
        kill_process_group(process_group_id, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _wait_linux_group_exit(process_group_id: int) -> None:
    deadline = time.monotonic() + 5
    while _linux_group_exists(process_group_id):
        if time.monotonic() >= deadline:
            raise ProcessSupervisionError("frozen process group did not exit after termination")
        time.sleep(0.025)


def _run_windows_job(
    command: Sequence[str],
    cwd: str,
    env: dict[str, str],
    timeout_seconds: float | None,
) -> subprocess.CompletedProcess[str]:
    import ctypes

    job = _create_kill_on_close_job(ctypes)
    child: _WindowsProcess | None = None
    stdout_chunks: list[bytes] = []
    stderr_chunks: list[bytes] = []
    reader_errors: list[int] = []
    readers: tuple[threading.Thread, ...] = ()
    timed_out = False
    job_terminated = False
    try:
        child = _create_windows_process_in_job(ctypes, job, command, cwd, env)
        _resume_windows_child(ctypes, child.thread_handle)
        readers = (
            _start_pipe_reader(ctypes, child.stdout_handle, stdout_chunks, reader_errors),
            _start_pipe_reader(ctypes, child.stderr_handle, stderr_chunks, reader_errors),
        )
        timed_out = _wait_for_windows_child(
            ctypes,
            child.process_handle,
            timeout_seconds=timeout_seconds,
        )
        _terminate_job_and_wait(ctypes, job)
        job_terminated = True
        _join_pipe_readers(readers)
        if reader_errors:
            raise ProcessSupervisionError("frozen child output pipe failed")
        stdout = b"".join(stdout_chunks)
        stderr = b"".join(stderr_chunks)
        if timed_out:
            assert timeout_seconds is not None
            raise subprocess.TimeoutExpired(
                command,
                timeout_seconds,
                output=stdout,
                stderr=stderr,
            )
        exit_code = _windows_exit_code(ctypes, child.process_handle)
        encoding = locale.getpreferredencoding(False)
        return subprocess.CompletedProcess(
            command,
            exit_code,
            stdout.decode(encoding, errors="strict"),
            stderr.decode(encoding, errors="strict"),
        )
    except BaseException:
        if child is not None and not job_terminated:
            _terminate_job_and_wait(ctypes, job)
        if readers:
            _join_pipe_readers(readers)
        raise
    finally:
        if child is not None:
            _close_handle(ctypes, child.stdout_handle)
            _close_handle(ctypes, child.stderr_handle)
            _close_handle(ctypes, child.process_handle)
            if child.thread_handle:
                _close_handle(ctypes, child.thread_handle)
        _close_handle(ctypes, job)


def _create_kill_on_close_job(ctypes: Any) -> int:
    from ctypes import wintypes

    class BasicLimitInformation(ctypes.Structure):  # type: ignore[misc]
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_longlong),
            ("PerJobUserTimeLimit", ctypes.c_longlong),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class IoCounters(ctypes.Structure):  # type: ignore[misc]
        _fields_ = [(name, ctypes.c_ulonglong) for name in (
            "ReadOperationCount",
            "WriteOperationCount",
            "OtherOperationCount",
            "ReadTransferCount",
            "WriteTransferCount",
            "OtherTransferCount",
        )]

    class ExtendedLimitInformation(ctypes.Structure):  # type: ignore[misc]
        _fields_ = [
            ("BasicLimitInformation", BasicLimitInformation),
            ("IoInfo", IoCounters),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.SetInformationJobObject.argtypes = [
        wintypes.HANDLE,
        wintypes.INT,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        _raise_winerror(ctypes, "CreateJobObjectW")
    limits = ExtendedLimitInformation()
    limits.BasicLimitInformation.LimitFlags = 0x00002000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not kernel32.SetInformationJobObject(
        job,
        9,  # JobObjectExtendedLimitInformation
        ctypes.byref(limits),
        ctypes.sizeof(limits),
    ):
        error = ctypes.get_last_error()
        _close_handle(ctypes, job)
        raise ProcessSupervisionError(f"SetInformationJobObject failed (winerror={error})")
    return _handle_value(ctypes, job)


def _create_windows_process_in_job(
    ctypes: Any,
    job: int,
    command: Sequence[str],
    cwd: str,
    env: dict[str, str],
) -> _WindowsProcess:
    from ctypes import wintypes

    class SecurityAttributes(ctypes.Structure):  # type: ignore[misc]
        _fields_ = [
            ("nLength", wintypes.DWORD),
            ("lpSecurityDescriptor", ctypes.c_void_p),
            ("bInheritHandle", wintypes.BOOL),
        ]

    class StartupInfo(ctypes.Structure):  # type: ignore[misc]
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("lpReserved", wintypes.LPWSTR),
            ("lpDesktop", wintypes.LPWSTR),
            ("lpTitle", wintypes.LPWSTR),
            ("dwX", wintypes.DWORD),
            ("dwY", wintypes.DWORD),
            ("dwXSize", wintypes.DWORD),
            ("dwYSize", wintypes.DWORD),
            ("dwXCountChars", wintypes.DWORD),
            ("dwYCountChars", wintypes.DWORD),
            ("dwFillAttribute", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("wShowWindow", wintypes.WORD),
            ("cbReserved2", wintypes.WORD),
            ("lpReserved2", ctypes.c_void_p),
            ("hStdInput", wintypes.HANDLE),
            ("hStdOutput", wintypes.HANDLE),
            ("hStdError", wintypes.HANDLE),
        ]

    class StartupInfoEx(ctypes.Structure):  # type: ignore[misc]
        _fields_ = [
            ("StartupInfo", StartupInfo),
            ("lpAttributeList", ctypes.c_void_p),
        ]

    class ProcessInformation(ctypes.Structure):  # type: ignore[misc]
        _fields_ = [
            ("hProcess", wintypes.HANDLE),
            ("hThread", wintypes.HANDLE),
            ("dwProcessId", wintypes.DWORD),
            ("dwThreadId", wintypes.DWORD),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreatePipe.argtypes = [
        ctypes.POINTER(wintypes.HANDLE),
        ctypes.POINTER(wintypes.HANDLE),
        ctypes.POINTER(SecurityAttributes),
        wintypes.DWORD,
    ]
    kernel32.SetHandleInformation.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD]
    kernel32.SetHandleInformation.restype = wintypes.BOOL
    kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(SecurityAttributes),
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.InitializeProcThreadAttributeList.argtypes = [
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_size_t),
    ]
    kernel32.InitializeProcThreadAttributeList.restype = wintypes.BOOL
    kernel32.UpdateProcThreadAttribute.argtypes = [
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.c_size_t,
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.c_void_p,
        ctypes.c_void_p,
    ]
    kernel32.UpdateProcThreadAttribute.restype = wintypes.BOOL
    kernel32.DeleteProcThreadAttributeList.argtypes = [ctypes.c_void_p]
    kernel32.CreateProcessW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.LPWSTR,
        ctypes.POINTER(SecurityAttributes),
        ctypes.POINTER(SecurityAttributes),
        wintypes.BOOL,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.LPCWSTR,
        ctypes.c_void_p,
        ctypes.POINTER(ProcessInformation),
    ]
    kernel32.ResumeThread.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CreateProcessW.restype = wintypes.BOOL
    kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]

    handles: list[int] = []
    attribute_buffer: Any = None
    attributes_initialized = False
    process_info: Any = None
    process_created = False
    try:
        security = SecurityAttributes(
            ctypes.sizeof(SecurityAttributes), None, True
        )
        stdout_read, stdout_write = _create_pipe(ctypes, kernel32, security)
        handles.extend((stdout_read, stdout_write))
        stderr_read, stderr_write = _create_pipe(ctypes, kernel32, security)
        handles.extend((stderr_read, stderr_write))
        stdin_handle = kernel32.CreateFileW(
            "NUL",
            0x80000000,  # GENERIC_READ
            0x00000003,  # FILE_SHARE_READ | FILE_SHARE_WRITE
            ctypes.byref(security),
            3,  # OPEN_EXISTING
            0x00000080,  # FILE_ATTRIBUTE_NORMAL
            None,
        )
        if not stdin_handle or _handle_value(ctypes, stdin_handle) == ctypes.c_void_p(-1).value:
            _raise_winerror(ctypes, "CreateFileW(NUL)")
        stdin_value = _handle_value(ctypes, stdin_handle)
        handles.append(stdin_value)
        handle_list = (wintypes.HANDLE * 3)(
            stdin_value,
            stdout_write,
            stderr_write,
        )
        job_list = (wintypes.HANDLE * 1)(job)
        attribute_size = ctypes.c_size_t()
        kernel32.InitializeProcThreadAttributeList(None, 2, 0, ctypes.byref(attribute_size))
        attribute_buffer = ctypes.create_string_buffer(attribute_size.value)
        attribute_list = ctypes.cast(attribute_buffer, ctypes.c_void_p)
        if not kernel32.InitializeProcThreadAttributeList(
            attribute_list,
            2,
            0,
            ctypes.byref(attribute_size),
        ):
            _raise_winerror(ctypes, "InitializeProcThreadAttributeList")
        attributes_initialized = True
        if not kernel32.UpdateProcThreadAttribute(
            attribute_list,
            0,
            0x0002000D,  # PROC_THREAD_ATTRIBUTE_JOB_LIST
            ctypes.cast(job_list, ctypes.c_void_p),
            ctypes.sizeof(job_list),
            None,
            None,
        ):
            _raise_winerror(ctypes, "UpdateProcThreadAttribute(job list)")
        if not kernel32.UpdateProcThreadAttribute(
            attribute_list,
            0,
            0x00020002,  # PROC_THREAD_ATTRIBUTE_HANDLE_LIST
            ctypes.cast(handle_list, ctypes.c_void_p),
            ctypes.sizeof(handle_list),
            None,
            None,
        ):
            _raise_winerror(ctypes, "UpdateProcThreadAttribute(handle list)")

        startup = StartupInfoEx()
        startup.StartupInfo.cb = ctypes.sizeof(StartupInfoEx)
        startup.StartupInfo.dwFlags = 0x00000100  # STARTF_USESTDHANDLES
        startup.StartupInfo.hStdInput = stdin_value
        startup.StartupInfo.hStdOutput = stdout_write
        startup.StartupInfo.hStdError = stderr_write
        startup.lpAttributeList = attribute_list
        process_info = ProcessInformation()
        sorted_environment = sorted(env.items(), key=lambda item: item[0].casefold())
        environment_block = "\0".join(f"{key}={value}" for key, value in sorted_environment)
        environment_block += "\0\0"
        environment_buffer = ctypes.create_unicode_buffer(environment_block)
        command_line = ctypes.create_unicode_buffer(subprocess.list2cmdline(list(command)))
        creation_flags = 0x00000004 | 0x00080000 | 0x00000400
        created = kernel32.CreateProcessW(
            command[0],
            command_line,
            None,
            None,
            True,
            creation_flags,
            ctypes.cast(environment_buffer, ctypes.c_void_p),
            cwd,
            ctypes.byref(startup),
            ctypes.byref(process_info),
        )
        if not created:
            _raise_winerror(ctypes, "CreateProcessW(in Job Object)")
        process_created = True
        child = _WindowsProcess(
            _handle_value(ctypes, process_info.hProcess),
            _handle_value(ctypes, process_info.hThread),
            int(process_info.dwProcessId),
            _handle_value(ctypes, stdout_read),
            _handle_value(ctypes, stderr_read),
        )
        _close_handle(ctypes, stdin_value)
        _close_handle(ctypes, stdout_write)
        _close_handle(ctypes, stderr_write)
        handles = [child.stdout_handle, child.stderr_handle]
        return child
    except BaseException:
        if process_created and process_info is not None:
            kernel32.TerminateJobObject(job, 0xC000013A)
            kernel32.WaitForSingleObject(job, 5000)
            _close_handle(ctypes, process_info.hProcess)
            _close_handle(ctypes, process_info.hThread)
        for handle in handles:
            _close_handle(ctypes, handle)
        raise
    finally:
        if attributes_initialized:
            kernel32.DeleteProcThreadAttributeList(attribute_list)


def _create_pipe(ctypes: Any, kernel32: Any, security: Any) -> tuple[int, int]:
    from ctypes import wintypes

    read_handle = wintypes.HANDLE()
    write_handle = wintypes.HANDLE()
    if not kernel32.CreatePipe(
        ctypes.byref(read_handle),
        ctypes.byref(write_handle),
        ctypes.byref(security),
        0,
    ):
        _raise_winerror(ctypes, "CreatePipe")
    if not kernel32.SetHandleInformation(read_handle, 0x00000001, 0):
        _close_handle(ctypes, read_handle)
        _close_handle(ctypes, write_handle)
        _raise_winerror(ctypes, "SetHandleInformation")
    return _handle_value(ctypes, read_handle), _handle_value(ctypes, write_handle)


def _resume_windows_child(ctypes: Any, thread_handle: int) -> None:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.ResumeThread.argtypes = [ctypes.c_void_p]
    previous_suspend_count = kernel32.ResumeThread(thread_handle)
    if previous_suspend_count != 1:
        _raise_winerror(ctypes, "ResumeThread")


def _start_pipe_reader(
    ctypes: Any,
    handle: int,
    destination: list[bytes],
    errors: list[int],
) -> threading.Thread:
    reader = threading.Thread(
        target=_read_windows_pipe,
        args=(ctypes, handle, destination, errors),
        daemon=True,
    )
    reader.start()
    return reader


def _read_windows_pipe(
    ctypes: Any,
    handle: int,
    destination: list[bytes],
    errors: list[int],
) -> None:
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.ReadFile.argtypes = [
        wintypes.HANDLE,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.c_void_p,
    ]
    while True:
        buffer = ctypes.create_string_buffer(65_536)
        amount = wintypes.DWORD()
        if not kernel32.ReadFile(handle, buffer, len(buffer), ctypes.byref(amount), None):
            error = ctypes.get_last_error()
            if error not in (109, 232):  # ERROR_BROKEN_PIPE / ERROR_NO_DATA
                errors.append(error)
            return
        if amount.value == 0:
            return
        destination.append(buffer.raw[: amount.value])


def _join_pipe_readers(readers: tuple[threading.Thread, ...]) -> None:
    for reader in readers:
        reader.join(timeout=5)
        if reader.is_alive():
            raise ProcessSupervisionError("frozen child output pipe did not close")


def _terminate_job_and_wait(ctypes: Any, job: int) -> None:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.TerminateJobObject.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    kernel32.TerminateJobObject.restype = ctypes.c_int
    kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    terminated = kernel32.TerminateJobObject(job, 0xC000013A)
    wait_result = kernel32.WaitForSingleObject(job, 5000)
    if wait_result != 0:
        error = ctypes.get_last_error()
        if not terminated or wait_result == 0xFFFFFFFF:
            raise ProcessSupervisionError(
                f"Job Object termination could not be verified (winerror={error})"
            )
        raise ProcessSupervisionError("Job Object processes did not exit after termination")


def _wait_for_windows_child(
    ctypes: Any,
    process_handle: int,
    *,
    timeout_seconds: float | None,
) -> bool:
    """Poll in bounded intervals so Python can deliver Ctrl+C between waits."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    deadline = (
        None if timeout_seconds is None else time.monotonic() + max(0, timeout_seconds)
    )
    while True:
        if deadline is None:
            wait_ms = 100
        else:
            remaining = deadline - time.monotonic()
            wait_ms = 0 if remaining <= 0 else max(1, min(100, int(remaining * 1000)))
        wait_result = kernel32.WaitForSingleObject(process_handle, wait_ms)
        if wait_result == 0:
            return False
        if wait_result == 0x00000102:  # WAIT_TIMEOUT
            if deadline is not None and time.monotonic() >= deadline:
                return True
            continue
        _raise_winerror(ctypes, "WaitForSingleObject(process)")


def _windows_exit_code(ctypes: Any, process_handle: int) -> int:
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    exit_code = wintypes.DWORD()
    if not kernel32.GetExitCodeProcess(process_handle, ctypes.byref(exit_code)):
        _raise_winerror(ctypes, "GetExitCodeProcess")
    return int(exit_code.value)


def _handle_value(ctypes: Any, handle: Any) -> int:
    value = ctypes.cast(handle, ctypes.c_void_p).value
    if value is None:
        return 0
    return int(value)


def _close_handle(ctypes: Any, handle: object) -> None:
    if not handle:
        return
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle(handle)


def _raise_winerror(ctypes: Any, operation: str) -> None:
    error = ctypes.get_last_error()
    raise ProcessSupervisionError(f"{operation} failed (winerror={error})")
