"""SysMonitor: system resource monitoring with hysteresis-based peak alerts."""

from .alerts import AlertEngine, AlertEvent, Rule
from .config import Config, load_config, save_config
from .engine import Monitor
from .models import GpuStats, ProcessInfo, Snapshot, VolumeStats

__version__ = "1.0.0"
__all__ = [
    "AlertEngine", "AlertEvent", "Config", "GpuStats", "Monitor", "ProcessInfo",
    "Rule", "Snapshot", "VolumeStats", "load_config", "save_config",
]
