"""The background monitor: sampling, alerting, history and subscribers."""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import replace

from .alerts import AlertEngine, AlertEvent
from .collectors import SystemCollector, list_processes
from .config import Config
from .models import ProcessInfo, Snapshot
from .recorder import CsvRecorder

log = logging.getLogger(__name__)


class Monitor:
    """Samples the system on a daemon thread.

    Nothing runs until start() is called (or the object is used in ``with``).
    Subscriber callbacks run on the sampling thread.
    """

    PROCESS_INTERVAL = 3.0

    def __init__(self, config: Config | None = None, collector=None, recorder=None):
        self.config = config or Config()
        self._collector = collector
        self._recorder = recorder or CsvRecorder()
        self._alerts = AlertEngine(self.config.build_rules())
        self._lock = threading.Lock()
        self._latest: Snapshot | None = None
        self._history: deque[Snapshot] = deque()
        self._events: deque[AlertEvent] = deque(maxlen=500)
        self._event_count = 0
        self._processes: tuple[ProcessInfo, ...] = ()
        self._subscribers: list[Callable[[Snapshot], None]] = []
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._want_processes = threading.Event()
        self._threads: list[threading.Thread] = []

    # Lifecycle -------------------------------------------------------------

    def start(self) -> Monitor:
        if self._threads:
            return self
        self._stop.clear()
        self._collector = self._collector or SystemCollector()
        for target, name in ((self._sample_loop, "sampler"), (self._process_loop, "processes")):
            thread = threading.Thread(target=target, name=f"sysmonitor-{name}", daemon=True)
            thread.start()
            self._threads.append(thread)
        return self

    def stop(self) -> None:
        if not self._threads:
            return
        self._stop.set()
        for thread in self._threads:
            thread.join(timeout=5)
        self._threads.clear()
        self._collector.close()
        self._collector = None
        self._ready.clear()

    def __enter__(self) -> Monitor:
        return self.start()

    def __exit__(self, *exc) -> None:
        self.stop()

    # Consumers -------------------------------------------------------------

    def snapshot(self) -> Snapshot | None:
        with self._lock:
            return self._latest

    def wait_for_sample(self, timeout: float = 5.0) -> Snapshot | None:
        self._ready.wait(timeout)
        return self.snapshot()

    def history(self) -> list[Snapshot]:
        with self._lock:
            return list(self._history)

    def events_since(self, count: int) -> tuple[int, list[AlertEvent]]:
        """Return (new_count, events raised after the first ``count``)."""
        with self._lock:
            new = min(self._event_count - count, len(self._events))
            return self._event_count, list(self._events)[len(self._events) - new:]

    def subscribe(self, callback: Callable[[Snapshot], None]) -> Callable[[], None]:
        with self._lock:
            self._subscribers.append(callback)

        def unsubscribe():
            with self._lock:
                if callback in self._subscribers:
                    self._subscribers.remove(callback)

        return unsubscribe

    @property
    def peak_alert(self) -> bool:
        latest = self.snapshot()
        return bool(latest and latest.peak_alert)

    def set_process_sampling(self, enabled: bool) -> None:
        """Listing processes is comparatively costly, so it is opt-in."""
        if enabled:
            self._want_processes.set()
        else:
            self._want_processes.clear()

    def processes(self) -> tuple[ProcessInfo, ...]:
        with self._lock:
            return self._processes

    def apply_config(self, config: Config) -> None:
        rules = config.build_rules()
        with self._lock:
            self.config = config
            self._alerts.set_rules(rules)

    # Internals -------------------------------------------------------------

    def process_sample(self, sample: Snapshot, now: float) -> Snapshot:
        """Run alerting and bookkeeping for one raw sample."""
        values = {"cpu": sample.cpu, "gpu": sample.gpu, "memory": sample.memory_percent,
                  "gpu_temperature": sample.gpu_temperature}
        with self._lock:
            events = self._alerts.update(values, now, sample.timestamp)
            sample = replace(sample, peak_alert=self._alerts.peak_alert,
                             active_alerts=self._alerts.active)
            self._latest = sample
            self._history.append(sample)
            oldest = sample.timestamp - self.config.history_seconds
            while self._history and self._history[0].timestamp < oldest:
                self._history.popleft()
            self._events.extend(events)
            self._event_count += len(events)
            subscribers = list(self._subscribers)
            record = self.config.record_csv
        self._ready.set()

        for event in events:
            log.info("%s", event)
        if record:
            try:
                self._recorder.write(sample)
            except OSError as exc:
                log.warning("Could not write history: %s", exc)
        for callback in subscribers:
            try:
                callback(sample)
            except Exception:
                log.exception("Subscriber failed")
        return sample

    def _sample_loop(self) -> None:
        # A short first wait gets data on screen quickly.
        delay = 0.2
        while not self._stop.wait(delay):
            started = time.monotonic()
            try:
                self.process_sample(self._collector.sample(), started)
            except Exception:
                log.exception("Sampling failed")
            delay = max(0.05, self.config.interval - (time.monotonic() - started))

    def _process_loop(self) -> None:
        next_run, first = 0.0, True
        while not self._stop.wait(0.2):
            if not self._want_processes.is_set():
                first = True
                continue
            if time.monotonic() < next_run:
                continue
            try:
                processes = tuple(list_processes())
                with self._lock:
                    self._processes = processes
            except Exception:
                log.exception("Process listing failed")
            # CPU figures need two readings, so take the second one quickly.
            next_run = time.monotonic() + (0.5 if first else self.PROCESS_INTERVAL)
            first = False
