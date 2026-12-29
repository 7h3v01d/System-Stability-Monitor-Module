"""The Processes tab."""

from __future__ import annotations

import logging
import os

import psutil
from PySide6.QtCore import QAbstractItemModel, QFileInfo, QModelIndex, Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QFileIconProvider, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QMessageBox, QPushButton, QTreeView, QVBoxLayout, QWidget,
)

from ..collectors import terminate_process
from ..formatting import size
from ..grouping import build_tree

log = logging.getLogger(__name__)
_RIGHT = int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)


class ProcessModel(QAbstractItemModel):
    """Only the rows on screen are ever formatted or drawn."""

    HEADERS = ("Name", "PID", "CPU", "Memory")

    def __init__(self):
        super().__init__()
        self.roots: list = []
        self._all: tuple = ()
        self._needle, self._grouped = "", True
        self._column, self._reverse = 2, True
        self._icon_provider = QFileIconProvider()
        self._icons: dict = {}

    def _icon(self, path: str):
        if path not in self._icons:
            self._icons[path] = self._icon_provider.icon(QFileInfo(path))
        return self._icons[path]

    def update(self, processes, needle: str, grouped: bool) -> None:
        self._all, self._needle, self._grouped = processes, needle, grouped
        self._rebuild()

    def sort(self, column, order=Qt.SortOrder.AscendingOrder) -> None:
        self._column, self._reverse = column, order == Qt.SortOrder.DescendingOrder
        self._rebuild()

    def _rebuild(self) -> None:
        self.beginResetModel()
        self.roots = build_tree(self._all, self._needle, self._column, self._reverse,
                                self._grouped)
        self.endResetModel()

    def node(self, index):
        return index.internalPointer() if index.isValid() else None

    def index(self, row, column, parent=QModelIndex()):
        if not self.hasIndex(row, column, parent):
            return QModelIndex()
        owner = self.node(parent)
        return self.createIndex(row, column, (owner.children if owner else self.roots)[row])

    def parent(self, index):
        node = self.node(index)
        if node is None or node.parent is None:
            return QModelIndex()
        return self.createIndex(node.parent.row, 0, node.parent)

    def rowCount(self, parent=QModelIndex()) -> int:
        if parent.column() > 0:
            return 0
        node = self.node(parent)
        return len(node.children if node else self.roots)

    def columnCount(self, parent=QModelIndex()) -> int:
        return len(self.HEADERS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.HEADERS[section]
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        node, column = self.node(index), index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            return (node.label, "" if node.pid is None else str(node.pid),
                    f"{node.cpu:.1f}%", size(node.memory))[column]
        if role == Qt.ItemDataRole.TextAlignmentRole and column:
            return _RIGHT
        if column == 0 and not node.is_section:
            first = node.processes[0]
            if role == Qt.ItemDataRole.DecorationRole and first.exe:
                return self._icon(first.exe)
            if role == Qt.ItemDataRole.ToolTipRole:
                return "\n".join(filter(None, (first.name, first.exe)))
        return None


class ProcessPage(QWidget):
    def __init__(self):
        super().__init__()
        self._processes: tuple = ()
        self._open_groups: set = set()
        self._closed_sections: set = set()
        self._selected_key = None
        self._scroll = 0
        self._restoring = False

        layout = QVBoxLayout(self)
        bar = QHBoxLayout()
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter by name or PID")
        self.filter.textChanged.connect(lambda _: self._fill())
        self.grouped = QCheckBox("Group by app")
        self.grouped.setChecked(True)
        self.grouped.toggled.connect(lambda _: self._fill())
        self.end_button = QPushButton("End process")
        self.end_button.setEnabled(False)
        self.end_button.clicked.connect(self._end_selected)
        for widget in (self.filter, self.grouped, self.end_button):
            bar.addWidget(widget)
        layout.addLayout(bar)
        self.loading = QLabel("Loading processes...")
        layout.addWidget(self.loading)

        self.model = ProcessModel()
        self.tree = QTreeView()
        self.tree.setModel(self.model)
        self.tree.setUniformRowHeights(True)
        self.tree.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        header = self.tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.tree.setSortingEnabled(True)
        self.tree.sortByColumn(2, Qt.SortOrder.DescendingOrder)
        self.tree.selectionModel().selectionChanged.connect(lambda *_: self._update_button())
        self.tree.expanded.connect(lambda i: self._remember_open(i, True))
        self.tree.collapsed.connect(lambda i: self._remember_open(i, False))
        self.model.modelAboutToBeReset.connect(self._remember_view)
        self.model.modelReset.connect(self._restore_view)
        layout.addWidget(self.tree)

    def set_processes(self, processes) -> None:
        if processes is not self._processes:
            self._processes = processes
            self._fill()

    def _fill(self) -> None:
        self.loading.setVisible(not self._processes)
        self.model.update(self._processes, self.filter.text(), self.grouped.isChecked())

    # Keeping the user's place across refreshes ------------------------------

    def selected(self):
        rows = self.tree.selectionModel().selectedRows()
        return self.model.node(rows[0]) if rows else None

    def _remember_open(self, index, is_open: bool) -> None:
        if self._restoring:
            return
        node = self.model.node(index)
        if node.is_section:
            (self._closed_sections.discard if is_open else self._closed_sections.add)(node.key)
        else:
            (self._open_groups.add if is_open else self._open_groups.discard)(node.key)

    def _remember_view(self) -> None:
        node = self.selected()
        self._selected_key = node.key if node else None
        self._scroll = self.tree.verticalScrollBar().value()

    def _restore_view(self) -> None:
        self._restoring = True
        stack = [(node, self.model.index(node.row, 0)) for node in self.model.roots]
        found = None
        while stack:
            node, index = stack.pop()
            if node.key == self._selected_key:
                found = index
            if node.children:
                opened = (node.key not in self._closed_sections if node.is_section
                          else node.key in self._open_groups)
                self.tree.setExpanded(index, opened)
                stack.extend((c, self.model.index(c.row, 0, index)) for c in node.children)
        if found is not None:
            self.tree.setCurrentIndex(found)
        self.tree.verticalScrollBar().setValue(self._scroll)
        self._restoring = False
        self._update_button()

    # Ending processes -------------------------------------------------------

    def _update_button(self) -> None:
        node = self.selected()
        self.end_button.setEnabled(node is not None and not node.protected)
        many = node is not None and not node.is_section and len(node.processes) > 1
        self.end_button.setText(f"End all {len(node.processes)}" if many else "End process")

    def _end_selected(self) -> None:
        node = self.selected()  # captured now; the list keeps refreshing
        if node is None or node.protected:
            return
        targets = [p for p in node.processes if p.pid != os.getpid()]  # never ourselves
        if not targets:
            return
        what = (f"{targets[0].name} (PID {targets[0].pid})" if len(targets) == 1
                else f"all {len(targets)} {targets[0].name} processes")
        answer = QMessageBox.question(
            self, "End process", f"End {what}?\nUnsaved work will be lost.")
        if answer != QMessageBox.StandardButton.Yes:
            return
        failures = []
        for proc in targets:
            try:
                terminate_process(proc)
                log.info("Ended process %s (%s)", proc.name, proc.pid)
            except psutil.NoSuchProcess:
                pass  # already gone, often because its parent just closed
            except psutil.Error as exc:
                failures.append(f"PID {proc.pid}: {exc}")
        if failures:
            QMessageBox.warning(self, "Some processes could not be ended",
                                "\n".join(failures[:8]))
