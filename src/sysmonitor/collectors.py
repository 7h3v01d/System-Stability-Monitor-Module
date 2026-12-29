"""Reads hardware counters and turns them into Snapshots."""

from __future__ import annotations

import logging
import sys
import threading
import time

import psutil

from .gpu import detect_backend
from .models import ProcessInfo, Snapshot, VolumeStats
from .winproc import WindowsProcessLister

log = logging.getLogger(__name__)


def _safe(func, default=None):
    """One failing sensor should not take the whole sample down with it."""
    try:
        return func()
    except Exception as exc:
        log.debug("sensor read failed: %s", exc)
        return default


def _cpu_temperature() -> float | None:
    sensors = getattr(psutil, "sensors_temperatures", None)  # not on Windows
    if sensors is None:
        return None
    readings = _safe(sensors, {}) or {}
    for chip in ("coretemp", "k10temp", "cpu_thermal", "zenpower"):
        if readings.get(chip):
            return max(r.current for r in readings[chip])
    return None


class BackgroundReader:
    """Runs a possibly slow read on its own thread so sampling never waits.

    A sleeping disk, a network drive or a powered-down laptop GPU can take
    seconds to answer. get() returns the last answer immediately.
    """

    def __init__(self, func, interval: float, default, max_age: float):
        self._func, self._interval = func, interval
        self._default, self._max_age = default, max_age
        self._value, self._at = default, float("-inf")
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True,
                                        name="sysmonitor-reader")
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            value = _safe(self._func, self._default)
            self._value, self._at = value, time.monotonic()
            self._stop.wait(self._interval)

    def get(self):
        # A reading that has gone stale is reported as missing, not repeated.
        return self._value if time.monotonic() - self._at <= self._max_age else self._default

    def close(self) -> bool:
        """Return False if a read is still stuck in progress."""
        self._stop.set()
        self._thread.join(timeout=2)
        return not self._thread.is_alive()


def read_volumes() -> tuple[VolumeStats, ...]:
    volumes = []
    for part in psutil.disk_partitions():
        if "cdrom" in part.opts or part.fstype in ("", "squashfs"):
            continue
        usage = _safe(lambda p=part.mountpoint: psutil.disk_usage(p))
        if usage and usage.total:
            volumes.append(VolumeStats(part.mountpoint, usage.used, usage.total, usage.percent))
    return tuple(volumes)


class SystemCollector:

    def __init__(self, gpu_backend=None):
        self.gpu = gpu_backend if gpu_backend is not None else detect_backend()
        psutil.cpu_percent(percpu=True)  # first call only sets the baseline
        self._last_time = time.monotonic()
        self._last_disk = _safe(psutil.disk_io_counters)
        self._last_net = _safe(psutil.net_io_counters)
        self._gpu_reader = BackgroundReader(self.gpu.read, 1.0, (), max_age=10.0)
        self._volume_reader = BackgroundReader(read_volumes, 15.0, (), max_age=float("inf"))

    def sample(self) -> Snapshot:
        now = time.monotonic()
        elapsed = max(now - self._last_time, 1e-6)
        per_core = tuple(psutil.cpu_percent(percpu=True))
        memory = psutil.virtual_memory()
        swap = _safe(psutil.swap_memory)
        freq = _safe(psutil.cpu_freq)
        disk = _safe(psutil.disk_io_counters)
        net = _safe(psutil.net_io_counters)

        def rate(new, old, attr):
            if new is None or old is None:
                return 0.0
            return max(0.0, (getattr(new, attr) - getattr(old, attr)) / elapsed)

        snapshot = Snapshot(
            timestamp=time.time(),
            cpu=sum(per_core) / len(per_core) if per_core else 0.0,
            per_core=per_core,
            cpu_freq_mhz=freq.current if freq and freq.current else None,
            cpu_temperature=_cpu_temperature(),
            memory_percent=memory.percent,
            memory_used=memory.total - memory.available,
            memory_total=memory.total,
            swap_percent=swap.percent if swap else 0.0,
            disk_read_bps=rate(disk, self._last_disk, "read_bytes"),
            disk_write_bps=rate(disk, self._last_disk, "write_bytes"),
            net_recv_bps=rate(net, self._last_net, "bytes_recv"),
            net_sent_bps=rate(net, self._last_net, "bytes_sent"),
            gpus=self._gpu_reader.get(),
            volumes=self._volume_reader.get(),
            uptime_seconds=time.time() - psutil.boot_time(),
        )
        self._last_time, self._last_disk, self._last_net = now, disk, net
        return snapshot

    def close(self) -> None:
        self._volume_reader.close()
        if self._gpu_reader.close():  # never free handles a read is still using
            _safe(self.gpu.close)


_names: dict[tuple[int, float], str] = {}


_windows_lister = None


def list_processes() -> list[ProcessInfo]:
    """CPU figures are measured since the previous call (zero the first time)."""
    global _windows_lister
    if sys.platform == "win32" and _windows_lister is not False:
        try:
            _windows_lister = _windows_lister or WindowsProcessLister()
            return _windows_lister()
        except Exception:
            log.warning("Fast process list failed; using the slow one", exc_info=True)
            _windows_lister = False
    return _list_with_psutil()


def _list_with_psutil() -> list[ProcessInfo]:
    cores = psutil.cpu_count() or 1
    result = []
    for proc in psutil.process_iter():
        if proc.pid == 0:  # Windows "System Idle Process"
            continue
        try:
            with proc.oneshot():
                cpu = proc.cpu_percent() / cores
                created = proc.create_time()
                name = _names.get((proc.pid, created))
                if name is None:
                    name = _names[(proc.pid, created)] = proc.name()
                memory = proc.memory_info().rss
        except psutil.Error:
            continue
        result.append(ProcessInfo(proc.pid, name, min(cpu, 100.0), memory, created))
    alive = {(p.pid, p.create_time) for p in result}
    for key in _names.keys() - alive:
        del _names[key]
    return result


def terminate_process(info: ProcessInfo) -> None:
    """Ask a process to exit, refusing if its PID now belongs to another one."""
    proc = psutil.Process(info.pid)
    # The two process listers round the start time differently.
    if abs(proc.create_time() - info.create_time) > 0.01:
        raise psutil.NoSuchProcess(info.pid, msg="the process has already exited")
    proc.terminate()
