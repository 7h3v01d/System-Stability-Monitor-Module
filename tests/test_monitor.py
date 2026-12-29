import csv
import json
import threading
import time

import psutil
import pytest

from sysmonitor import Config, GpuStats, Monitor, ProcessInfo, Snapshot, load_config, save_config
from sysmonitor.collectors import BackgroundReader, SystemCollector, list_processes, terminate_process
from sysmonitor.gpu import NullBackend, aggregate_engines
from sysmonitor.recorder import CsvRecorder


def sample(t=0.0, cpu=10.0, gpu=None):
    return Snapshot(
        timestamp=t, cpu=cpu, per_core=(cpu,), cpu_freq_mhz=None, cpu_temperature=None,
        memory_percent=40, memory_used=4, memory_total=10, swap_percent=0,
        disk_read_bps=0, disk_write_bps=0, net_recv_bps=0, net_sent_bps=0,
        gpus=() if gpu is None else (GpuStats("test", load=gpu),),
    )


def test_config_round_trip(tmp_path):
    path = tmp_path / "c.json"
    config = Config(interval=2.5)
    config.rules["cpu"].trigger = 90
    save_config(config, path)
    assert load_config(path) == config


@pytest.mark.parametrize("content", [
    "not json", "[1]", '{"mini_position": [1]}', '{"interval": "fast"}', '{"rules": {"cpu": {"bogus": 1}}}',
    '{"rules": {"cpu": {"trigger": 10, "recover": 90}}}',
])
def test_bad_config_falls_back_to_defaults(tmp_path, content):
    path = tmp_path / "c.json"
    path.write_text(content)
    assert load_config(path) == Config()


def test_partial_config_keeps_other_defaults(tmp_path):
    path = tmp_path / "c.json"
    path.write_text(json.dumps({"rules": {"cpu": {"trigger": 90}}}))
    rule = load_config(path).rules["cpu"]
    assert (rule.trigger, rule.recover) == (90, 80)


def test_pipeline_history_and_events():
    config = Config(history_seconds=30)
    monitor = Monitor(config)
    for t in range(40):
        monitor.process_sample(sample(t, cpu=99), t)
    assert monitor.peak_alert
    assert len(monitor.history()) == 31
    count, events = monitor.events_since(0)
    assert count == 1 and events[0].key == "cpu"
    assert monitor.events_since(count) == (1, [])


def test_failing_subscriber_does_not_stop_others():
    monitor, seen = Monitor(), []
    monitor.subscribe(lambda s: 1 / 0)
    remove = monitor.subscribe(seen.append)
    monitor.process_sample(sample(), 0)
    remove()
    monitor.process_sample(sample(1), 1)
    assert len(seen) == 1


def test_live_monitor_starts_and_stops():
    monitor = Monitor(Config(interval=0.25), collector=SystemCollector(NullBackend()))
    with monitor:
        monitor.set_process_sampling(True)
        first = monitor.wait_for_sample()
        deadline = time.monotonic() + 5
        while not monitor.processes() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert monitor.processes()
    assert first and 0 <= first.cpu <= 100 and first.memory_total > 0


def test_terminate_refuses_reused_pid():
    me = next(p for p in list_processes() if p.pid == psutil.Process().pid)
    stale = ProcessInfo(me.pid, me.name, 0, 0, me.create_time - 100)
    with pytest.raises(psutil.NoSuchProcess):
        terminate_process(stale)


def test_csv_header_written_once(tmp_path):
    path = tmp_path / "h.csv"
    recorder = CsvRecorder(path)
    recorder.write(sample(0))
    recorder.write(sample(1, gpu=50.0))
    rows = list(csv.reader(path.open()))
    assert len(rows) == 3 and rows[0][0] == "time"
    assert rows[1][3] == "" and rows[2][3] == "50.0"


def test_gpu_engine_aggregation():
    base = "luid_0x00000000_0x0000AAAA_phys_0_eng_"
    loads = aggregate_engines([
        (f"pid_1_{base}0_engtype_3D", 30), (f"pid_2_{base}0_engtype_3D", 25),
        (f"pid_1_{base}1_engtype_Copy", 40), ("garbage", 99),
    ])
    assert loads == [55]


def test_slow_read_does_not_block_and_goes_stale():
    release = threading.Event()
    reader = BackgroundReader(lambda: release.wait(5) and "done", 0.05, "none", max_age=10)
    started = time.monotonic()
    assert reader.get() == "none"
    assert time.monotonic() - started < 0.1
    release.set()
    deadline = time.monotonic() + 2
    while reader.get() == "none" and time.monotonic() < deadline:
        time.sleep(0.01)
    assert reader.get() == "done"
    reader._max_age = -1
    assert reader.get() == "none"
    assert reader.close()
