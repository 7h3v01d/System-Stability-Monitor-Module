"""Drop-in replacement for the original monitor module.

    from monitor import monitor
    if monitor.get_stats()["peak_alert"]:
        ...throttle...

Unlike the original, nothing starts until the first get_stats() call.
"""

from sysmonitor import Config, Monitor


class SystemMonitor:
    def __init__(self, threshold=95.0, recovery_threshold=80.0, trigger_seconds=2):
        config = Config()
        for key in ("cpu", "gpu"):
            rule = config.rules[key]
            rule.trigger, rule.recover = threshold, recovery_threshold
            rule.trigger_seconds = trigger_seconds
        self._monitor = Monitor(config)

    def get_stats(self):
        """Return a fresh dict. Values are zero until the first sample arrives."""
        snapshot = self._monitor.start().snapshot()
        if snapshot is None:
            return {"cpu": 0.0, "gpu": 0.0, "peak_alert": False}
        return {"cpu": round(snapshot.cpu, 1), "gpu": round(snapshot.gpu or 0.0, 1),
                "peak_alert": snapshot.peak_alert}

    def stop(self):
        self._monitor.stop()


monitor = SystemMonitor()
