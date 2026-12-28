"""GPU backends.

* NVIDIA: NVML (no nvidia-smi subprocess per sample).
* AMD / Intel on Windows: the "GPU Engine" performance counters that Task
  Manager uses.
"""

from __future__ import annotations

import ctypes
import logging
import re
import sys
from collections import defaultdict
from collections.abc import Iterable

from .models import GpuStats

log = logging.getLogger(__name__)


class NullBackend:
    name = "none"

    def read(self) -> tuple[GpuStats, ...]:
        return ()

    def close(self) -> None:
        pass


class NvmlBackend:
    name = "NVML"

    def __init__(self):
        import pynvml  # provided by the nvidia-ml-py package

        self._nv = pynvml
        pynvml.nvmlInit()
        try:
            count = pynvml.nvmlDeviceGetCount()
            if not count:
                raise RuntimeError("no NVIDIA devices")
            self._devices = []
            for i in range(count):
                handle = pynvml.nvmlDeviceGetHandleByIndex(i)
                name = pynvml.nvmlDeviceGetName(handle)
                if isinstance(name, bytes):
                    name = name.decode(errors="replace")
                self._devices.append((handle, name))
        except Exception:
            pynvml.nvmlShutdown()
            raise

    def _try(self, func, *args):
        # Not every card supports every query (power on many laptops, say).
        try:
            return func(*args)
        except self._nv.NVMLError:
            return None

    def read(self) -> tuple[GpuStats, ...]:
        nv = self._nv
        result = []
        for handle, name in self._devices:
            util = self._try(nv.nvmlDeviceGetUtilizationRates, handle)
            mem = self._try(nv.nvmlDeviceGetMemoryInfo, handle)
            temp = self._try(nv.nvmlDeviceGetTemperature, handle, nv.NVML_TEMPERATURE_GPU)
            power = self._try(nv.nvmlDeviceGetPowerUsage, handle)
            result.append(GpuStats(
                name=name,
                load=None if util is None else float(util.gpu),
                memory_used=None if mem is None else int(mem.used),
                memory_total=None if mem is None else int(mem.total),
                temperature=None if temp is None else float(temp),
                power_watts=None if power is None else power / 1000.0,
            ))
        return tuple(result)

    def close(self) -> None:
        self._try(self._nv.nvmlShutdown)


_INSTANCE = re.compile(r"luid_(0x[0-9a-f]+_0x[0-9a-f]+)_phys_(\d+)_eng_(\d+)", re.IGNORECASE)


def aggregate_engines(samples: Iterable[tuple[str, float]]) -> list[float]:
    """Turn per-process, per-engine counters into one load figure per adapter.

    Processes sharing an engine are summed; an adapter's load is its busiest
    engine, which is how Task Manager reports it.
    """
    engines: dict[tuple[str, str], float] = defaultdict(float)
    for instance, value in samples:
        if match := _INSTANCE.search(instance):
            luid, phys, engine = match.groups()
            engines[(f"{luid}_{phys}", engine)] += value
    adapters: dict[str, float] = defaultdict(float)
    for (adapter, _), value in engines.items():
        adapters[adapter] = max(adapters[adapter], min(100.0, value))
    return [adapters[a] for a in sorted(adapters)]


class _CounterValue(ctypes.Structure):
    class _Union(ctypes.Union):
        _fields_ = [("doubleValue", ctypes.c_double), ("largeValue", ctypes.c_longlong)]

    _fields_ = [("CStatus", ctypes.c_uint32), ("u", _Union)]


class _CounterItem(ctypes.Structure):
    _fields_ = [("szName", ctypes.c_wchar_p), ("FmtValue", _CounterValue)]


class PdhBackend:
    name = "Windows performance counters"
    _MORE_DATA = 0x800007D2
    _FMT_DOUBLE = 0x00000200

    def __init__(self):
        if sys.platform != "win32":
            raise RuntimeError("Windows only")
        pdh = ctypes.WinDLL("pdh")
        handle, dword = ctypes.c_void_p, ctypes.c_uint32
        for func, args in (
            (pdh.PdhOpenQueryW, [ctypes.c_wchar_p, ctypes.c_size_t, ctypes.POINTER(handle)]),
            (pdh.PdhAddEnglishCounterW,
             [handle, ctypes.c_wchar_p, ctypes.c_size_t, ctypes.POINTER(handle)]),
            (pdh.PdhCollectQueryData, [handle]),
            (pdh.PdhGetFormattedCounterArrayW,
             [handle, dword, ctypes.POINTER(dword), ctypes.POINTER(dword), ctypes.c_void_p]),
            (pdh.PdhCloseQuery, [handle]),
        ):
            func.argtypes, func.restype = args, dword
        self._pdh = pdh
        self._query, self._counter = handle(), handle()
        if pdh.PdhOpenQueryW(None, 0, ctypes.byref(self._query)):
            raise OSError("PdhOpenQuery failed")
        path = r"\GPU Engine(*)\Utilization Percentage"
        if pdh.PdhAddEnglishCounterW(self._query, path, 0, ctypes.byref(self._counter)):
            self.close()
            raise OSError("GPU Engine counters are not available")
        pdh.PdhCollectQueryData(self._query)  # rate counters need a baseline

    def _samples(self) -> list[tuple[str, float]]:
        pdh = self._pdh
        if pdh.PdhCollectQueryData(self._query):
            return []
        size, count = ctypes.c_uint32(0), ctypes.c_uint32(0)
        status = pdh.PdhGetFormattedCounterArrayW(
            self._counter, self._FMT_DOUBLE, ctypes.byref(size), ctypes.byref(count), None)
        if status != self._MORE_DATA:
            return []
        buffer = ctypes.create_string_buffer(size.value)
        if pdh.PdhGetFormattedCounterArrayW(
                self._counter, self._FMT_DOUBLE, ctypes.byref(size), ctypes.byref(count), buffer):
            return []
        items = ctypes.cast(buffer, ctypes.POINTER(_CounterItem))
        return [(items[i].szName, items[i].FmtValue.u.doubleValue)
                for i in range(count.value) if items[i].FmtValue.CStatus in (0, 1)]

    def read(self) -> tuple[GpuStats, ...]:
        loads = aggregate_engines(self._samples())
        return tuple(GpuStats(name=f"GPU {i}", load=load) for i, load in enumerate(loads))

    def close(self) -> None:
        self._pdh.PdhCloseQuery(self._query)


def detect_backend():
    for backend in (NvmlBackend, PdhBackend):
        try:
            return backend()
        except Exception as exc:  # missing library, driver or hardware
            log.debug("%s unavailable: %s", backend.name, exc)
    return NullBackend()
