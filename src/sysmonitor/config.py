"""User settings, stored as JSON in the per-user application data folder."""

from __future__ import annotations

import json
import logging
import os
import sys
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from .alerts import Rule

log = logging.getLogger(__name__)

# key: (label, unit, throttle, trigger, recover, trigger_seconds)
RULE_DEFAULTS = {
    "cpu": ("CPU", "%", True, 95.0, 80.0, 2.0),
    "gpu": ("GPU", "%", True, 95.0, 80.0, 2.0),
    "memory": ("Memory", "%", False, 90.0, 80.0, 5.0),
    "gpu_temperature": ("GPU temperature", "\u00b0C", False, 85.0, 75.0, 5.0),
}


def data_dir() -> Path:
    if override := os.environ.get("SYSMONITOR_HOME"):
        return Path(override)
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA", Path.home())) / "SysMonitor"
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "sysmonitor"


@dataclass
class RuleSettings:
    trigger: float
    recover: float
    trigger_seconds: float = 2.0
    recover_seconds: float = 2.0
    enabled: bool = True


def _default_rules() -> dict[str, RuleSettings]:
    return {k: RuleSettings(d[3], d[4], d[5]) for k, d in RULE_DEFAULTS.items()}


@dataclass
class Config:
    interval: float = 1.0
    history_seconds: int = 120
    notifications: bool = True
    minimize_to_tray: bool = False
    record_csv: bool = False
    mini_position: list[int] | None = None
    rules: dict[str, RuleSettings] = field(default_factory=_default_rules)

    def __post_init__(self) -> None:
        self.interval = min(10.0, max(0.25, float(self.interval)))
        self.history_seconds = min(3600, max(30, int(self.history_seconds)))
        if self.mini_position is not None:
            x, y = self.mini_position  # ValueError or TypeError if damaged
            self.mini_position = [int(x), int(y)]

    def build_rules(self) -> list[Rule]:
        rules = []
        for key, (label, unit, throttle, *_) in RULE_DEFAULTS.items():
            s = self.rules[key]
            rules.append(Rule(key, label, s.trigger, s.recover, s.trigger_seconds,
                              s.recover_seconds, throttle, s.enabled, unit))
        return rules


def load_config(path: Path | None = None) -> Config:
    """Load settings. A missing or damaged file gives defaults, never a crash."""
    path = path or data_dir() / "config.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        rules = _default_rules()
        for key, values in raw.get("rules", {}).items():
            if key in rules:
                rules[key] = RuleSettings(**{**asdict(rules[key]), **values})
        known = {f.name for f in fields(Config)} - {"rules"}
        config = Config(rules=rules, **{k: v for k, v in raw.items() if k in known})
        config.build_rules()  # validates the thresholds
        return config
    except FileNotFoundError:
        return Config()
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        log.warning("Ignoring invalid config %s: %s", path, exc)
        return Config()


def save_config(config: Config, path: Path | None = None) -> None:
    path = path or data_dir() / "config.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(asdict(config), indent=2), encoding="utf-8")
    temp.replace(path)  # atomic: a crash cannot leave a half-written file
