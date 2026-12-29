"""Arranges processes the way Task Manager does. No Qt, so it is easy to test."""

from __future__ import annotations

from .models import ProcessInfo

SECTIONS = ("Apps", "Background processes", "Windows processes")

# Parts of Windows itself. Ending most of these crashes or logs out the machine.
WINDOWS_NAMES = frozenset({
    "system", "registry", "memory compression", "secure system", "smss.exe", "csrss.exe",
    "wininit.exe", "winlogon.exe", "services.exe", "lsass.exe", "lsaiso.exe",
    "svchost.exe", "fontdrvhost.exe", "dwm.exe",
})


class Node:
    """A section heading, a group of same-named processes, or one process."""

    def __init__(self, key, label, processes, children=(), pid=None, section=False):
        self.key, self.label, self.pid, self.is_section = key, label, pid, section
        self.processes = tuple(processes)  # everything this row covers
        self.cpu = min(100.0, sum(p.cpu for p in self.processes))
        self.memory = sum(p.memory for p in self.processes)
        self.children = list(children)
        self.parent: Node | None = None
        self.row = 0
        _adopt(self, self.children)

    @property
    def protected(self) -> bool:
        return self.is_section or any(p.name.lower() in WINDOWS_NAMES for p in self.processes)


def _adopt(parent, children):
    for row, child in enumerate(children):
        child.parent, child.row = parent, row


_SORT_KEYS = (
    lambda n: n.processes[0].title.lower(),
    lambda n: min(p.pid for p in n.processes),
    lambda n: n.cpu,
    lambda n: n.memory,
)


def _leaf(process: ProcessInfo) -> Node:
    return Node(("process", process.pid, process.create_time), process.title, [process],
                pid=process.pid)


def build_tree(processes, needle="", column=2, reverse=True, grouped=True) -> list[Node]:
    """Return the top-level rows. A lone process is not wrapped in a group."""
    needle = needle.strip().lower()
    by_name: dict[str, list[ProcessInfo]] = {}
    for p in processes:
        if any(needle in text for text in (p.name.lower(), p.description.lower(), str(p.pid))):
            by_name.setdefault(p.name.lower(), []).append(p)

    def ordered(nodes):
        return sorted(nodes, key=_SORT_KEYS[column], reverse=reverse)

    if not grouped:
        nodes = ordered(_leaf(p) for members in by_name.values() for p in members)
        _adopt(None, nodes)
        return nodes

    groups = []
    for name, members in by_name.items():
        if len(members) == 1:
            groups.append(_leaf(members[0]))
        else:
            title = next((p.title for p in members if p.description), members[0].name)
            groups.append(Node(("group", name), f"{title} ({len(members)})", members,
                               ordered(_leaf(p) for p in members)))

    # Sections need to know which processes own windows (Windows only).
    if not any(p.has_window for p in processes):
        nodes = ordered(groups)
        _adopt(None, nodes)
        return nodes

    buckets = {title: [] for title in SECTIONS}
    for node in groups:
        if any(p.has_window for p in node.processes):
            buckets["Apps"].append(node)
        elif node.processes[0].name.lower() in WINDOWS_NAMES:
            buckets["Windows processes"].append(node)
        else:
            buckets["Background processes"].append(node)
    sections = [
        Node(("section", title), f"{title} ({len(nodes)})",
             [p for n in nodes for p in n.processes], ordered(nodes), section=True)
        for title, nodes in buckets.items() if nodes
    ]
    _adopt(None, sections)
    return sections
