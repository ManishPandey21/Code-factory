"""Exclusive lock files, the shared in-process locks, and liveness of a lock owner."""
from __future__ import annotations
import contextlib
import json
import os
import socket
import threading

from code_factory.core.errors import FactoryError


VERIFY_LOCK = threading.Lock()


GIT_LOCK = threading.Lock()  # worktree add and branch commits share one Git dir


def alive(pid):
    """True unless the local process is positively known to be gone."""
    try:
        pid = int(pid)
    except (ValueError, TypeError):
        return True
    if pid <= 0:
        return True
    if os.name == 'nt':
        # os.kill(pid, 0) on Windows calls TerminateProcess: it would KILL the
        # process being probed. Query it instead. (Not exercised on Windows here.)
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL('kernel32', use_last_error=True)
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        k32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
        k32.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ctypes.get_last_error() != 87  # ERROR_INVALID_PARAMETER: no such process
        try:
            code = wintypes.DWORD()
            return not k32.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value == 259  # STILL_ACTIVE
        finally:
            k32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


@contextlib.contextmanager
def lock(home, filename='coordinator.lock'):
    target = home / filename
    try:
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise FactoryError(f'{filename} exists; no automatic lock stealing. After verifying its owner exited, use '
                           'recover --ticket ID for a stale RUNNING/REVIEWING ticket, or unlock when no ticket is in flight.')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump({'pid': os.getpid(), 'host': socket.gethostname()}, f)
            f.flush()
            os.fsync(f.fileno())
        yield
    finally:
        target.unlink(missing_ok=True)
