"""Kept so `python src/main_gui.py` still opens the dashboard."""

import sys

from sysmonitor.cli import main

if __name__ == "__main__":
    sys.exit(main(["gui"]))
