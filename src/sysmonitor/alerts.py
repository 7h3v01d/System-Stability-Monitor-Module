"""Alert rules with hysteresis. Pure logic: no threads, clocks or hardware.

A rule fires after its value has stayed at or above ``trigger`` for
``trigger_seconds``, and clears after it has stayed below ``recover`` for
``recover_seconds``. The gap between the two levels stops flapping.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass


@dataclass(frozen=True)
class Rule:
    key: str                      # metric name, e.g. "cpu"
    label: str
    trigger: float
    recover: float
    trigger_seconds: float = 2.0
    recover_seconds: float = 2.0
    throttle: bool = False        # contributes to the peak_alert flag
    enabled: bool = True
    unit: str = "%"

    def __post_init__(self) -> None:
        if self.recover > self.trigger:
            raise ValueError(f"{self.key}: recover ({self.recover}) exceeds trigger ({self.trigger})")
        if self.trigger_seconds < 0 or self.recover_seconds < 0:
            raise ValueError(f"{self.key}: durations cannot be negative")


@dataclass(frozen=True)
class AlertEvent:
    timestamp: float
    key: str
    label: str
    active: bool
    value: float | None
    unit: str = "%"

    def __str__(self) -> str:
        reading = "no data" if self.value is None else f"{self.value:.0f}{self.unit}"
        return f"{self.label} {'ALERT' if self.active else 'recovered'} ({reading})"


@dataclass
class _State:
    active: bool = False
    pending_since: float | None = None  # when the opposite condition began


class AlertEngine:
    def __init__(self, rules: Iterable[Rule]):
        self.rules: tuple[Rule, ...] = ()
        self._states: dict[str, _State] = {}
        self._peak = False
        self.set_rules(rules)

    def set_rules(self, rules: Iterable[Rule]) -> None:
        """Replace the rules, keeping the state of those that stay enabled."""
        self.rules = tuple(rules)
        self._states = {r.key: self._states.get(r.key, _State()) for r in self.rules if r.enabled}

    @property
    def active(self) -> tuple[str, ...]:
        return tuple(r.label for r in self.rules if r.enabled and self._states[r.key].active)

    @property
    def peak_alert(self) -> bool:
        return self._peak

    def update(self, values: Mapping[str, float | None], now: float,
               timestamp: float | None = None) -> list[AlertEvent]:
        """Feed one set of readings. ``now`` must be a monotonic time in seconds."""
        stamp = now if timestamp is None else timestamp
        events = []
        for rule in self.rules:
            if not rule.enabled:
                continue
            state = self._states[rule.key]
            value = values.get(rule.key)

            if value is None:
                # A sensor that disappears must not leave an alert stuck on.
                state.pending_since = None
                if state.active:
                    state.active = False
                    events.append(AlertEvent(stamp, rule.key, rule.label, False, None, rule.unit))
                continue

            crossing = value < rule.recover if state.active else value >= rule.trigger
            if not crossing:
                state.pending_since = None
                continue
            if state.pending_since is None:
                state.pending_since = now
            needed = rule.recover_seconds if state.active else rule.trigger_seconds
            if now - state.pending_since >= needed:
                state.active = not state.active
                state.pending_since = None
                events.append(AlertEvent(stamp, rule.key, rule.label, state.active, value, rule.unit))

        self._update_peak(values)
        return events

    def _update_peak(self, values: Mapping[str, float | None]) -> None:
        # Start throttling when any throttle rule fires; stop only once every
        # throttle metric is back under its recovery level.
        throttling = [r for r in self.rules if r.enabled and r.throttle]
        if any(self._states[r.key].active for r in throttling):
            self._peak = True
        elif self._peak:
            self._peak = any(
                values.get(r.key) is not None and values[r.key] >= r.recover for r in throttling
            )
