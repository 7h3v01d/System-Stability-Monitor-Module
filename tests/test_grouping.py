from sysmonitor import ProcessInfo
from sysmonitor.grouping import build_tree


def proc(pid, name, cpu=0.0, memory=1, window=False):
    return ProcessInfo(pid, name, cpu, memory, 0.0, window)


SAMPLE = [
    proc(1, "chrome.exe", 5, 100, True), proc(2, "chrome.exe", 10, 200),
    proc(3, "helper.exe", 1, 50), proc(4, "svchost.exe"), proc(5, "svchost.exe"),
]


def test_sections_and_totals():
    apps, background, windows = build_tree(SAMPLE)
    chrome = apps.children[0]
    assert (chrome.label, chrome.cpu, chrome.memory, chrome.pid) == ("chrome.exe (2)", 15, 300, None)
    assert [c.pid for c in chrome.children] == [2, 1]
    assert chrome.children[0].parent is chrome and chrome.parent is apps
    assert background.children[0].pid == 3 and not background.children[0].children
    assert windows.children[0].protected and apps.protected and not chrome.protected


def test_no_window_information_means_no_sections():
    rows = build_tree([proc(1, "a", memory=1), proc(2, "b", memory=9)], column=3)
    assert [r.label for r in rows] == ["b", "a"]


def test_filter_and_flat_view():
    assert [r.pid for r in build_tree(SAMPLE, grouped=False, column=1, reverse=False)] == [1, 2, 3, 4, 5]
    (only,) = build_tree(SAMPLE, needle="HELP", grouped=False)
    assert only.pid == 3


def test_friendly_names_label_and_filter():
    named = [ProcessInfo(i, "chrome.exe", 0, 1, 0.0, description="Google Chrome") for i in (1, 2)]
    (group,) = build_tree(named, needle="google")
    assert group.label == "Google Chrome (2)"
    assert group.children[0].label == "Google Chrome"
