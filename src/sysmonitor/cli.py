"""Command line entry point."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

from . import __version__
from .config import load_config
from .engine import Monitor
from .formatting import duration, percent, size, speed
from .models import Snapshot
from .recorder import CsvRecorder, setup_logging


def _bar(value: float | None, width: int = 30) -> str:
    filled = 0 if value is None else round(width * min(100.0, value) / 100)
    return "[" + "#" * filled + "-" * (width - filled) + "]"


def render(s: Snapshot) -> str:
    lines = [f"SysMonitor {__version__}   uptime {duration(s.uptime_seconds)}", ""]
    lines.append(f"CPU    {_bar(s.cpu)} {percent(s.cpu)}")
    lines.append(f"Memory {_bar(s.memory_percent)} {percent(s.memory_percent)}  "
                 f"{size(s.memory_used)} / {size(s.memory_total)}")
    if not s.gpus:
        lines.append("GPU    no supported GPU found")
    for gpu in s.gpus:
        extra = "" if gpu.temperature is None else f"  {gpu.temperature:.0f} C"
        lines.append(f"GPU    {_bar(gpu.load)} {percent(gpu.load)}{extra}  {gpu.name}")
    lines.append("")
    lines.append(f"Disk   read {speed(s.disk_read_bps)}, write {speed(s.disk_write_bps)}")
    lines.append(f"Net    down {speed(s.net_recv_bps)}, up {speed(s.net_sent_bps)}")
    lines.append("")
    status = "PEAK ALERT - throttle heavy work" if s.peak_alert else "Normal"
    lines.append(f"Status: {status}")
    if s.active_alerts:
        lines.append("Active alerts: " + ", ".join(s.active_alerts))
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="sysmonitor", description="System resource monitor")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--interval", type=float, help="seconds between samples (0.25-10)")
    parser.add_argument("--config", type=Path, help="alternative config file")
    parser.add_argument("--verbose", action="store_true", help="log debug detail")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("gui", help="desktop dashboard (default)")
    sub.add_parser("mini", help="start as a small always-on-top readout")
    sub.add_parser("cli", help="live view in the terminal")
    sub.add_parser("diag", help="time each sensor, to track down lag")
    once = sub.add_parser("once", help="print one reading and exit")
    once.add_argument("--json", action="store_true")
    log = sub.add_parser("log", help="record readings to a CSV file")
    log.add_argument("-o", "--output", type=Path, default=Path("sysmonitor.csv"))
    log.add_argument("--duration", type=float, help="stop after this many seconds")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    setup_logging(args.verbose)
    config = load_config(args.config)
    if args.interval is not None:
        config.interval = min(10.0, max(0.25, args.interval))
    command = args.command or "gui"

    if command == "diag":
        from .diagnostics import run as diagnose
        print(diagnose())
        return 0

    if command in ("gui", "mini"):
        try:
            from .gui.app import run
        except ImportError as exc:
            print(f"The dashboard needs PySide6 and pyqtgraph ({exc}).\n"
                  "Install them with: pip install -r requirements.txt", file=sys.stderr)
            return 1
        return run(config, args.config, mini=command == "mini")

    if command == "log":
        config.record_csv = False  # write only to the file the user asked for
    monitor = Monitor(config)
    try:
        with monitor:
            if command == "once":
                time.sleep(1.0)  # give the rate counters a meaningful window
                after = time.time()
                snapshot = monitor.wait_for_sample()
                while snapshot is None or snapshot.timestamp < after:
                    time.sleep(0.05)
                    snapshot = monitor.snapshot()
                print(json.dumps(snapshot.to_dict(), indent=2) if args.json else render(snapshot))
            elif command == "log":
                recorder = CsvRecorder(args.output)
                monitor.subscribe(recorder.write)
                print(f"Recording to {args.output.resolve()} (Ctrl+C to stop)")
                end = time.monotonic() + args.duration if args.duration else None
                while end is None or time.monotonic() < end:
                    time.sleep(0.2)
            else:
                if os.name == "nt":
                    os.system("")  # turns on ANSI escape handling
                monitor.wait_for_sample()
                print("\033[2J", end="")
                while True:
                    text = render(monitor.snapshot()).replace("\n", "\033[K\n")
                    print(f"\033[H{text}\033[K\n\033[J(Ctrl+C to quit)", flush=True)
                    time.sleep(config.interval)
    except KeyboardInterrupt:
        print()
    return 0
