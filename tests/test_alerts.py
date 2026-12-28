import pytest

from sysmonitor.alerts import AlertEngine, Rule


def engine(**kw):
    defaults = dict(trigger=95, recover=80, trigger_seconds=2, recover_seconds=2, throttle=True)
    defaults.update(kw)
    return AlertEngine([Rule("cpu", "CPU", **defaults), Rule("gpu", "GPU", **defaults)])


def feed(e, t, cpu, gpu=0):
    return e.update({"cpu": cpu, "gpu": gpu}, t)


def test_fires_only_after_sustained_load():
    e = engine()
    assert feed(e, 0, 99) == []
    assert feed(e, 1.9, 99) == []
    assert [x.active for x in feed(e, 2, 99)] == [True]
    assert e.peak_alert


def test_brief_spike_resets_the_timer():
    e = engine()
    feed(e, 0, 99)
    feed(e, 1, 50)
    assert feed(e, 2.5, 99) == []
    assert not e.peak_alert


def test_between_levels_keeps_alert_on():
    e = engine()
    feed(e, 0, 99)
    feed(e, 2, 99)
    for t in range(3, 20):
        feed(e, t, 85)
    assert e.peak_alert


def test_recovery_needs_to_hold():
    e = engine()
    feed(e, 0, 99)
    feed(e, 2, 99)
    feed(e, 3, 10)
    assert e.peak_alert
    feed(e, 4, 90)  # interrupts recovery
    feed(e, 5, 10)
    feed(e, 6, 10)
    assert e.peak_alert
    feed(e, 7, 10)
    assert not e.peak_alert


def test_peak_waits_for_every_throttle_metric():
    e = engine(recover_seconds=0)
    feed(e, 0, 99, 85)
    feed(e, 2, 99, 85)
    feed(e, 3, 10, 85)  # CPU recovered, GPU still above its recovery level
    assert e.peak_alert and e.active == ()
    feed(e, 4, 10, 10)
    assert not e.peak_alert


def test_lost_sensor_clears_alert():
    e = engine()
    feed(e, 0, 0, 99)
    feed(e, 2, 0, 99)
    events = feed(e, 3, 0, None)
    assert [x.active for x in events] == [False]
    assert not e.peak_alert


def test_disabling_a_rule_drops_its_state():
    e = engine()
    feed(e, 0, 99)
    feed(e, 2, 99)
    e.set_rules([Rule("cpu", "CPU", 95, 80, throttle=True, enabled=False)])
    feed(e, 3, 99)
    assert e.active == () and not e.peak_alert


def test_rejects_inverted_thresholds():
    with pytest.raises(ValueError):
        Rule("cpu", "CPU", trigger=50, recover=80)
