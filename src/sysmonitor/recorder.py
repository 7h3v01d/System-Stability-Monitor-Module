"""CSV history and the alert log."""

from __future__ import annotations

import csv
import logging
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .config import data_dir
from .models import Snapshot

COLUMNS = ("time", "cpu_percent", "memory_percent", "gpu_percent", "gpu_temp_c",
           "disk_read_bps", "disk_write_bps", "net_recv_bps", "net_sent_bps", "peak_alert")


def default_csv_path() -> Path:
    """One file per day, so no single file grows without limit."""
    return data_dir() / "history" / f"{datetime.now():%Y-%m-%d}.csv"


class CsvRecorder:
    def __init__(self, path: Path | None = None):
        self.path = path  # None means the daily default file

    def write(self, s: Snapshot) -> None:
        path = self.path or default_csv_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        new = not path.exists() or path.stat().st_size == 0

        def num(value):
            return "" if value is None else round(value, 1)

        with path.open("a", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            if new:
                writer.writerow(COLUMNS)
            writer.writerow([
                datetime.fromtimestamp(s.timestamp).isoformat(timespec="seconds"),
                num(s.cpu), num(s.memory_percent), num(s.gpu), num(s.gpu_temperature),
                num(s.disk_read_bps), num(s.disk_write_bps),
                num(s.net_recv_bps), num(s.net_sent_bps), int(s.peak_alert),
            ])


def setup_logging(verbose: bool = False) -> None:
    logger = logging.getLogger("sysmonitor")
    if logger.handlers:
        return
    logger.setLevel(logging.DEBUG if verbose else logging.INFO)
    try:
        data_dir().mkdir(parents=True, exist_ok=True)
        handler: logging.Handler = RotatingFileHandler(
            data_dir() / "sysmonitor.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    except OSError:
        handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logger.addHandler(handler)
