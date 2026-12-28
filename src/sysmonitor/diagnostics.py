"""Times every sensor read on this machine, to find the cause of pauses."""

import platform
import time

import psutil

from .collectors import list_processes, read_volumes
from .config import data_dir
from .gpu import detect_backend

RUNS = 5


def run() -> str:
    lines = [f"{platform.platform()}  Python {platform.python_version()}"]
    started = time.perf_counter()
    gpu = detect_backend()
    lines.append(f"GPU method: {gpu.name} (setup {1000 * (time.perf_counter() - started):.0f} ms)")
    lines.append(f"Processes: {len(psutil.pids())}")
    lines.append("")
    lines.append(f"{'sensor':<14}{'typical ms':>12}{'worst ms':>10}")
    checks = {
        "cpu": lambda: psutil.cpu_percent(percpu=True),
        "cpu speed": psutil.cpu_freq,
        "memory": psutil.virtual_memory,
        "swap": psutil.swap_memory,
        "disk activity": psutil.disk_io_counters,
        "network": psutil.net_io_counters,
        "drive space": read_volumes,
        "gpu": gpu.read,
        "process list": list_processes,
    }
    for name, check in checks.items():
        times = []
        try:
            for _ in range(RUNS):
                started = time.perf_counter()
                check()
                times.append(1000 * (time.perf_counter() - started))
                time.sleep(0.2)
        except Exception as exc:
            lines.append(f"{name:<14}failed: {exc}")
            continue
        times.sort()
        lines.append(f"{name:<14}{times[RUNS // 2]:>12.1f}{times[-1]:>10.1f}")
    gpu.close()
    report = "\n".join(lines)
    data_dir().mkdir(parents=True, exist_ok=True)
    (data_dir() / "diagnostics.txt").write_text(report, encoding="utf-8")
    return report
