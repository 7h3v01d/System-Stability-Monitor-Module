"""The parser is tested on a hand-built buffer, so this runs on any system."""

import ctypes
import sys

import pytest

from sysmonitor.winproc import _EPOCH_AS_FILETIME, ProcessRecord, parse


@pytest.mark.skipif(ctypes.sizeof(ctypes.c_void_p) != 8, reason="64-bit layout")
def test_layout_matches_windows_x64():
    offsets = {"CreateTime": 0x20, "ImageName": 0x38, "UniqueProcessId": 0x50,
               "WorkingSetSize": 0x90}
    for field, offset in offsets.items():
        assert getattr(ProcessRecord, field).offset == offset


def test_parse_walks_records_and_skips_idle():
    step = ctypes.sizeof(ProcessRecord) + 32
    buffer = ctypes.create_string_buffer(step * 3)
    records = [ProcessRecord.from_buffer(buffer, i * step) for i in range(3)]
    records[0].NextEntryOffset = records[1].NextEntryOffset = step
    records[1].UniqueProcessId = 4
    records[2].UniqueProcessId = 1234
    records[2].CreateTime = _EPOCH_AS_FILETIME + 50_000_000
    records[2].UserTime, records[2].KernelTime = 20_000_000, 10_000_000
    records[2].WorkingSetPrivateSize = 4096
    text = "app.exe".encode("utf-16-le" if ctypes.sizeof(ctypes.c_wchar) == 2 else "utf-32-le")
    at = 2 * step + ctypes.sizeof(ProcessRecord)
    buffer[at:at + len(text)] = text
    records[2].ImageName.Buffer = ctypes.addressof(buffer) + at
    records[2].ImageName.Length = len("app.exe") * 2
    assert list(parse(buffer)) == [(4, "System", -_EPOCH_AS_FILETIME / 1e7, 0.0, 0),
                                   (1234, "app.exe", 5.0, 3.0, 4096)]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_fast_list_agrees_with_psutil():
    import psutil

    from sysmonitor.winproc import WindowsProcessLister

    me = next(p for p in WindowsProcessLister()() if p.pid == psutil.Process().pid)
    assert me.name.lower().startswith("python") and me.memory > 0
    assert abs(me.create_time - psutil.Process().create_time()) <= 0.01


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_names_the_running_python():
    import os

    from sysmonitor.winproc import exe_path, file_description

    path = exe_path(os.getpid())
    assert path.lower().endswith(".exe")
    assert "python" in file_description(path).lower()
