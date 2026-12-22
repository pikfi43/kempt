"""Memory limit and lifetime binding for a helper process (Windows Job Object)."""

from __future__ import annotations

import sys
from collections.abc import Callable


def confine_process(pid: int, memory_bytes: int) -> Callable[[], None]:
    """Caps the committed memory of a child and ties its life to the returned handle.

    Returns a function that closes the job; closing it (or exiting this process) kills the child.
    Raises OSError if the limit cannot be applied.
    """
    if sys.platform != "win32":
        return lambda: None

    import ctypes
    from ctypes import wintypes

    class BASIC_LIMITS(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", wintypes.LARGE_INTEGER),
            ("PerJobUserTimeLimit", wintypes.LARGE_INTEGER),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [(name, ctypes.c_uint64) for name in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount",
        )]

    class EXTENDED_LIMITS(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", BASIC_LIMITS),
            ("IoInfo", IO_COUNTERS),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    process_memory, kill_on_close = 0x00000100, 0x00002000
    extended_limit_information = 9
    set_quota_and_terminate = 0x0100 | 0x0001

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    limits = EXTENDED_LIMITS()
    limits.BasicLimitInformation.LimitFlags = process_memory | kill_on_close
    limits.ProcessMemoryLimit = memory_bytes
    process = kernel32.OpenProcess(set_quota_and_terminate, False, pid)
    applied = bool(process) and bool(
        kernel32.SetInformationJobObject(job, extended_limit_information, ctypes.byref(limits), ctypes.sizeof(limits))
    ) and bool(kernel32.AssignProcessToJobObject(job, process))
    error = ctypes.get_last_error()
    if process:
        kernel32.CloseHandle(process)
    if not applied:
        kernel32.CloseHandle(job)
        raise ctypes.WinError(error)

    def close() -> None:
        kernel32.CloseHandle(job)

    return close
