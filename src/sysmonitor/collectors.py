"""Reads hardware counters and turns them into Snapshots."""

from __future__ import annotations

import logging
import time

import psutil

from .gpu import detect_backend
from .models import ProcessInfo, Snapshot, VolumeStats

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


class SystemCollector:
    VOLUME_REFRESH = 10.0

    def __init__(self, gpu_backend=None):
        self.gpu = gpu_backend if gpu_backend is not None else detect_backend()
        psutil.cpu_percent(percpu=True)  # first call only sets the baseline
        self._last_time = time.monotonic()
        self._last_disk = _safe(psutil.disk_io_counters)
        self._last_net = _safe(psutil.net_io_counters)
        self._volumes: tuple[VolumeStats, ...] = ()
        self._volumes_at = float("-inf")

    def _read_volumes(self, now: float) -> tuple[VolumeStats, ...]:
        if now - self._volumes_at < self.VOLUME_REFRESH:
            return self._volumes
        volumes = []
        for part in _safe(psutil.disk_partitions, []):
            if "cdrom" in part.opts or part.fstype in ("", "squashfs"):
                continue
            usage = _safe(lambda p=part.mountpoint: psutil.disk_usage(p))
            if usage and usage.total:
                volumes.append(VolumeStats(part.mountpoint, usage.used, usage.total, usage.percent))
        self._volumes, self._volumes_at = tuple(volumes), now
        return self._volumes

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
            gpus=_safe(self.gpu.read, ()),
            volumes=self._read_volumes(now),
            uptime_seconds=time.time() - psutil.boot_time(),
        )
        self._last_time, self._last_disk, self._last_net = now, disk, net
        return snapshot

    def close(self) -> None:
        _safe(self.gpu.close)


def list_processes() -> list[ProcessInfo]:
    """CPU figures are measured since the previous call (zero the first time)."""
    cores = psutil.cpu_count() or 1
    result = []
    for proc in psutil.process_iter():
        if proc.pid == 0:  # Windows "System Idle Process"
            continue
        try:
            with proc.oneshot():
                cpu = proc.cpu_percent() / cores
                name = proc.name()
                created = proc.create_time()
                memory = proc.memory_info().rss
        except psutil.Error:
            continue
        result.append(ProcessInfo(proc.pid, name, min(cpu, 100.0), memory, created))
    return result


def terminate_process(info: ProcessInfo) -> None:
    """Ask a process to exit, refusing if its PID now belongs to another one."""
    proc = psutil.Process(info.pid)
    if proc.create_time() != info.create_time:
        raise psutil.NoSuchProcess(info.pid, msg="the process has already exited")
    proc.terminate()
