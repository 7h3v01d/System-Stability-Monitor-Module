"""Windows process list from a single system call.

psutil asks about one process at a time, and for protected processes falls back
to a much slower route. With hundreds of processes that took many seconds and
starved the window of CPU time. NtQuerySystemInformation returns everything in
one call, needs no special rights, and ctypes releases the GIL while it runs.
"""

from __future__ import annotations

import ctypes
import os
import time

from .models import ProcessInfo

_u32, _i64, _size = ctypes.c_uint32, ctypes.c_int64, ctypes.c_size_t


class UnicodeString(ctypes.Structure):
    _fields_ = [("Length", ctypes.c_uint16), ("MaximumLength", ctypes.c_uint16),
                ("Buffer", ctypes.c_void_p)]


class ProcessRecord(ctypes.Structure):
    """The leading part of SYSTEM_PROCESS_INFORMATION."""

    _fields_ = [
        ("NextEntryOffset", _u32), ("NumberOfThreads", _u32),
        ("WorkingSetPrivateSize", _i64), ("HardFaultCount", _u32),
        ("ThreadsHighWatermark", _u32), ("CycleTime", _i64),
        ("CreateTime", _i64), ("UserTime", _i64), ("KernelTime", _i64),
        ("ImageName", UnicodeString), ("BasePriority", ctypes.c_int32),
        ("UniqueProcessId", _size), ("InheritedFrom", _size),
        ("HandleCount", _u32), ("SessionId", _u32), ("UniqueProcessKey", _size),
        ("PeakVirtualSize", _size), ("VirtualSize", _size), ("PageFaultCount", _u32),
        ("PeakWorkingSetSize", _size), ("WorkingSetSize", _size),
    ]


_EPOCH_AS_FILETIME = 116444736000000000  # 1970-01-01 in 100 ns ticks since 1601


def parse(buffer):
    """Yield (pid, name, created, cpu_seconds, memory) from a result buffer."""
    offset = 0
    while True:
        record = ProcessRecord.from_buffer(buffer, offset)
        pid = record.UniqueProcessId
        if pid:  # 0 is the idle process
            name = record.ImageName
            text = ctypes.wstring_at(name.Buffer, name.Length // 2) if name.Buffer else "System"
            yield (pid, text, (record.CreateTime - _EPOCH_AS_FILETIME) / 1e7,
                   (record.UserTime + record.KernelTime) / 1e7,
                   record.WorkingSetPrivateSize)  # Task Manager's "Memory" figure
        if not record.NextEntryOffset:
            return
        offset += record.NextEntryOffset


def windowed_pids() -> set[int]:
    """PIDs that own a normal, visible top-level window (Task Manager's "Apps")."""
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32")
    dwm = ctypes.WinDLL("dwmapi")
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetWindow.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    dwm.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p,
                                          wintypes.DWORD]
    found: set[int] = set()

    def visit(hwnd, _):
        if (user32.IsWindowVisible(hwnd) and user32.GetWindowTextLengthW(hwnd)
                and not user32.GetWindow(hwnd, 4)  # GW_OWNER: skip dialogs and popups
                and not user32.GetWindowLongW(hwnd, -20) & 0x80):  # tool window
            cloaked = wintypes.DWORD()  # suspended Store apps are "visible" but hidden
            dwm.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
            if not cloaked.value:
                pid = wintypes.DWORD()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                found.add(pid.value)
        return True

    user32.EnumWindows(callback_type(visit), 0)
    return found


def exe_path(pid: int) -> str:
    """Full path of a process's program, or "" if Windows will not say."""
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        buffer = ctypes.create_unicode_buffer(32768)
        length = wintypes.DWORD(len(buffer))
        ok = kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(length))
        return buffer.value if ok else ""
    finally:
        kernel32.CloseHandle(handle)


def file_description(path: str) -> str:
    """The "File description" from a program's properties, or ""."""
    from ctypes import wintypes

    version = ctypes.WinDLL("version")
    version.GetFileVersionInfoSizeW.argtypes = [wintypes.LPCWSTR, ctypes.c_void_p]
    version.GetFileVersionInfoW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
    version.VerQueryValueW.argtypes = [
        ctypes.c_void_p, wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(wintypes.UINT)]
    size = version.GetFileVersionInfoSizeW(path, None)
    if not size:
        return ""
    data = ctypes.create_string_buffer(size)
    if not version.GetFileVersionInfoW(path, 0, size, data):
        return ""
    value, length = ctypes.c_void_p(), wintypes.UINT()

    def query(key):
        return version.VerQueryValueW(data, key, ctypes.byref(value),
                                      ctypes.byref(length)) and length.value

    languages = []
    if query("\\VarFileInfo\\Translation") and length.value >= 4:
        pair = (ctypes.c_uint16 * 2).from_address(value.value)
        languages.append(f"{pair[0]:04x}{pair[1]:04x}")
    for language in (*languages, "040904b0", "040904e4"):
        if query(f"\\StringFileInfo\\{language}\\FileDescription"):
            return ctypes.wstring_at(value.value).strip()
    return ""


class WindowsProcessLister:
    _SYSTEM_PROCESS_INFORMATION = 5
    _LENGTH_MISMATCH = 0xC0000004

    def __init__(self):
        self._query = ctypes.WinDLL("ntdll").NtQuerySystemInformation
        self._query.argtypes = [ctypes.c_int, ctypes.c_void_p, _u32, ctypes.POINTER(_u32)]
        self._query.restype = _u32
        self._size = 1 << 20
        self._previous: dict[tuple[int, float], float] = {}
        self._previous_at = 0.0
        self._details: dict[tuple[int, float], tuple[str, str]] = {}
        self._descriptions: dict[str, str] = {}

    def _describe(self, key) -> tuple[str, str]:
        """(path, description), looked up once per process and once per program."""
        if key not in self._details:
            try:
                path = exe_path(key[0])
                if path and path not in self._descriptions:
                    self._descriptions[path] = file_description(path)
                self._details[key] = (path, self._descriptions.get(path, ""))
            except OSError:
                self._details[key] = ("", "")
        return self._details[key]

    def _read(self):
        for _ in range(8):
            buffer = ctypes.create_string_buffer(self._size)
            needed = _u32()
            status = self._query(self._SYSTEM_PROCESS_INFORMATION, buffer, self._size,
                                 ctypes.byref(needed))
            if status == 0:
                return buffer
            if status != self._LENGTH_MISMATCH:
                raise OSError(f"NtQuerySystemInformation failed: {status:#x}")
            self._size = max(self._size * 2, needed.value + (1 << 16))
        raise OSError("process list kept outgrowing its buffer")

    def __call__(self) -> list[ProcessInfo]:
        buffer = self._read()
        now = time.monotonic()
        capacity = max(now - self._previous_at, 1e-6) * (os.cpu_count() or 1)
        current, result = {}, []
        try:
            windows = windowed_pids()
        except OSError:
            windows = set()
        for pid, name, created, cpu_seconds, memory in parse(buffer):
            key = (pid, created)
            current[key] = cpu_seconds
            used = cpu_seconds - self._previous.get(key, cpu_seconds)
            cpu = max(0.0, min(100.0, 100.0 * used / capacity))
            result.append(ProcessInfo(pid, name, cpu, memory, created, pid in windows,
                                      *self._describe(key)))
        self._previous, self._previous_at = current, now
        for key in self._details.keys() - current.keys():
            del self._details[key]
        return result
