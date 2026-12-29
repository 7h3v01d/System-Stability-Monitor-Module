# SysMonitor

Desktop and command line system monitor, with a peak alert your own programs can
use to throttle heavy work.

## Quick start (Windows)

Needs Python 3.10 or newer. Double-click `run.bat`. The first run creates a
`venv` folder and downloads the dependencies.

```bat
run.bat                          dashboard
run.bat mini                     small always-on-top readout
run.bat cli                      live view in the terminal
run.bat once --json              one reading, for scripts
run.bat log -o usage.csv         record until Ctrl+C
run.bat diag                     time each sensor (for lag reports)
```

Other systems: `pip install -e ".[gui]"`, then `sysmonitor`.

## What it shows

- CPU (total and per logical processor), memory, swap
- GPU load; NVIDIA cards also report temperature, VRAM and power
- Network and disk throughput, drive space, uptime
- Processes grouped by app (with Apps, Background and Windows sections on Windows),
  filtering, sorting and ending one process or a whole group
- Mini view: drag it anywhere, double-click to expand; its position is remembered
- Friendly app names and icons in the process list (Windows)
- Alert history, tray notifications, optional daily CSV history

## Alerts

An alert starts when a value stays at or above its trigger level, and ends when it
stays below its recovery level. The gap prevents flapping.

| Alert           | Trigger | Recover below | Trigger after | Sets `peak_alert` |
|:----------------|--------:|--------------:|--------------:|:------------------|
| CPU             | 95%     | 80%           | 2 s           | yes               |
| GPU             | 95%     | 80%           | 2 s           | yes               |
| Memory          | 90%     | 80%           | 5 s           | no                |
| GPU temperature | 85 C    | 75 C          | 5 s           | no                |

Recovery must also hold for 2 seconds. `peak_alert` clears only when CPU and GPU
are both below their recovery levels. Change levels in the Settings tab.

## Using it in your own program

```python
from sysmonitor import Monitor

with Monitor() as monitor:
    while work_remaining():
        if monitor.peak_alert:
            time.sleep(1)        # back off
        else:
            do_next_chunk()
```

`monitor.subscribe(callback)` delivers every sample, on the sampling thread.
Code written for the first version (`from monitor import monitor`) still works.
It now starts on the first `get_stats()` call rather than on import.

## Where files go

Settings, log and history are in `%APPDATA%\SysMonitor` on Windows
(`~/.config/sysmonitor` elsewhere). Set `SYSMONITOR_HOME` to override.

## Limits

- CPU temperature is not available on Windows through the libraries used here.
- AMD and Intel GPUs: load only, from Windows performance counters.
- With an NVIDIA card present, integrated graphics are not listed.
- Ending another user's or a system process may need administrator rights.

## Layout

```
src/sysmonitor/   engine.py (thread)  alerts.py (rules)  collectors.py, gpu.py (hardware)
                  config.py  recorder.py  cli.py  gui/
src/monitor.py    compatibility with the first version
tests/            pip install -r requirements-dev.txt && python -m pytest
```
