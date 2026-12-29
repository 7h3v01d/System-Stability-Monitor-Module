"""Immutable data passed from the sampling thread to consumers."""

from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class GpuStats:
    name: str
    load: float | None = None            # percent
    memory_used: int | None = None       # bytes
    memory_total: int | None = None      # bytes
    temperature: float | None = None     # Celsius
    power_watts: float | None = None

    @property
    def memory_percent(self) -> float | None:
        if self.memory_used is None or not self.memory_total:
            return None
        return 100.0 * self.memory_used / self.memory_total


@dataclass(frozen=True)
class VolumeStats:
    mount: str
    used: int
    total: int
    percent: float


@dataclass(frozen=True)
class ProcessInfo:
    pid: int
    name: str
    cpu: float          # percent of the whole machine, 0-100
    memory: int         # resident bytes
    create_time: float  # guards against PID reuse when ending a process
    has_window: bool = False  # shown under "Apps"
    exe: str = ""             # full path, where Windows allows reading it
    description: str = ""     # friendly name from the program file

    @property
    def title(self) -> str:
        return self.description or self.name


@dataclass(frozen=True)
class Snapshot:
    timestamp: float
    cpu: float
    per_core: tuple[float, ...]
    cpu_freq_mhz: float | None
    cpu_temperature: float | None
    memory_percent: float
    memory_used: int
    memory_total: int
    swap_percent: float
    disk_read_bps: float
    disk_write_bps: float
    net_recv_bps: float
    net_sent_bps: float
    gpus: tuple[GpuStats, ...] = ()
    volumes: tuple[VolumeStats, ...] = ()
    uptime_seconds: float = 0.0
    peak_alert: bool = False
    active_alerts: tuple[str, ...] = ()

    @property
    def gpu(self) -> float | None:
        """Load of the busiest GPU, or None if no GPU reading is available."""
        loads = [g.load for g in self.gpus if g.load is not None]
        return max(loads) if loads else None

    @property
    def gpu_temperature(self) -> float | None:
        temps = [g.temperature for g in self.gpus if g.temperature is not None]
        return max(temps) if temps else None

    def to_dict(self) -> dict:
        data = asdict(self)
        data["gpu"] = self.gpu
        return data
