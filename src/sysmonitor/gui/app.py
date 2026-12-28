"""The desktop dashboard. Polls the Monitor from the Qt thread."""

from __future__ import annotations

import copy
import logging
import sys
from datetime import datetime
from pathlib import Path

import psutil
from PySide6.QtCore import QAbstractTableModel, QModelIndex, QTimer, QUrl, Qt
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QDoubleSpinBox, QFormLayout, QGridLayout,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget, QMainWindow, QMenu, QMessageBox,
    QProgressBar, QPushButton, QScrollArea, QSystemTrayIcon, QTableView, QTabWidget, QVBoxLayout, QWidget,
)

from ..collectors import terminate_process
from ..config import RULE_DEFAULTS, Config, data_dir, save_config
from ..engine import Monitor
from ..formatting import duration, percent, size, speed
from . import theme
from .watchdog import StallWatchdog
from .widgets import Card, CoreBars, GraphCard

log = logging.getLogger(__name__)


def make_icon(color: str) -> QIcon:
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(color))
    painter.drawEllipse(6, 6, 52, 52)
    painter.end()
    return QIcon(pixmap)


class ProcessModel(QAbstractTableModel):
    """Only the rows on screen are ever formatted or drawn."""

    HEADERS = ("Name", "PID", "CPU", "Memory")
    KEYS = (lambda p: p.name.lower(), lambda p: p.pid, lambda p: p.cpu, lambda p: p.memory)

    def __init__(self):
        super().__init__()
        self.rows: list = []
        self._all = ()
        self._needle = ""
        self._column, self._reverse = 2, True

    def update(self, processes, needle: str) -> None:
        self._all, self._needle = processes, needle.strip().lower()
        self._rebuild()

    def sort(self, column, order=Qt.SortOrder.AscendingOrder) -> None:
        self._column, self._reverse = column, order == Qt.SortOrder.DescendingOrder
        self._rebuild()

    def _rebuild(self) -> None:
        self.beginResetModel()
        self.rows = sorted(
            (p for p in self._all
             if self._needle in p.name.lower() or self._needle in str(p.pid)),
            key=self.KEYS[self._column], reverse=self._reverse)
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.HEADERS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.HEADERS[section]
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        column = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            p = self.rows[index.row()]
            return (p.name, str(p.pid), f"{p.cpu:.1f}%", size(p.memory))[column]
        if role == Qt.ItemDataRole.TextAlignmentRole and column:
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return None


class MainWindow(QMainWindow):
    def __init__(self, monitor: Monitor, config_path: Path | None = None):
        super().__init__()
        self.monitor = monitor
        self.config_path = config_path
        self._event_count = 0
        self._last_timestamp = 0.0
        self._process_rows = ()
        self._shown_status = None
        self._quitting = False

        self.setWindowTitle("SysMonitor")
        self.resize(1040, 760)
        self.icon_ok, self.icon_bad = make_icon(theme.OK), make_icon(theme.BAD)
        self.setWindowIcon(self.icon_ok)

        root = QWidget()
        layout = QVBoxLayout(root)
        header = QHBoxLayout()
        self.summary = QLabel("Starting...")
        self.status = QLabel()
        self.status.setObjectName("status")
        header.addWidget(self.summary)
        header.addStretch()
        header.addWidget(self.status)
        layout.addLayout(header)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_overview(), "Overview")
        self.tabs.addTab(self._build_processes(), "Processes")
        self.tabs.addTab(self._build_events(), "Alerts")
        self.tabs.addTab(self._build_settings(), "Settings")
        self.tabs.currentChanged.connect(
            lambda i: self.monitor.set_process_sampling(i == 1))
        layout.addWidget(self.tabs)
        self.setCentralWidget(root)

        self.tray = None
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = QSystemTrayIcon(self.icon_ok, self)
            menu = QMenu()
            menu.addAction("Show", self._show_window)
            menu.addAction("Quit", self.quit)
            self.tray.setContextMenu(menu)
            self.tray.activated.connect(
                lambda reason: reason == QSystemTrayIcon.ActivationReason.Trigger
                and self._show_window())
            self.tray.show()

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(250)
        self._set_status(False, ())

    # Construction ----------------------------------------------------------

    def _build_overview(self) -> QWidget:
        page = QWidget()
        grid = QGridLayout(page)
        grid.setSpacing(10)
        self.cpu_card = GraphCard("CPU", [theme.CPU])
        self.memory_card = GraphCard("Memory", [theme.MEMORY])
        self.gpu_card = GraphCard("GPU", [theme.GPU])
        self.net_card = GraphCard("Network  (download / upload)", [theme.IN, theme.OUT], False)
        self.disk_card = GraphCard("Disk activity  (read / write)", [theme.IN, theme.OUT], False)

        cores = Card("Logical processors")
        self.core_bars = CoreBars()
        cores.body.addWidget(self.core_bars, 1)
        volumes = Card("Drives")
        holder = QWidget()
        holder.setStyleSheet(f"background: {theme.CARD};")
        self.volume_layout = QVBoxLayout(holder)
        self.volume_layout.setContentsMargins(0, 0, 0, 0)
        self.volume_layout.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setWidget(holder)
        volumes.body.addWidget(scroll)
        self._volume_widgets: dict[str, tuple[QLabel, QProgressBar]] = {}

        for i, card in enumerate((self.cpu_card, self.memory_card, self.gpu_card)):
            grid.addWidget(card, 0, i * 2, 1, 2)
        grid.addWidget(self.net_card, 1, 0, 1, 3)
        grid.addWidget(self.disk_card, 1, 3, 1, 3)
        grid.addWidget(cores, 2, 0, 1, 3)
        grid.addWidget(volumes, 2, 3, 1, 3)
        for column in range(6):
            grid.setColumnStretch(column, 1)
        grid.setRowStretch(0, 3)
        grid.setRowStretch(1, 3)
        grid.setRowStretch(2, 2)
        return page

    def _build_processes(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        bar = QHBoxLayout()
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter by name or PID")
        self.filter.textChanged.connect(lambda _: self._fill_processes())
        self.end_button = QPushButton("End process")
        self.end_button.setEnabled(False)
        self.end_button.clicked.connect(self._end_selected)
        bar.addWidget(self.filter)
        bar.addWidget(self.end_button)
        layout.addLayout(bar)

        self.model = ProcessModel()
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setShowGrid(False)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(2, Qt.SortOrder.DescendingOrder)
        self.table.selectionModel().selectionChanged.connect(
            lambda *_: self.end_button.setEnabled(self._selected_process() is not None))
        self.model.modelAboutToBeReset.connect(self._remember_selection)
        self.model.modelReset.connect(self._restore_selection)
        layout.addWidget(self.table)
        return page

    def _build_events(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        self.event_list = QListWidget()
        layout.addWidget(self.event_list)
        button = QPushButton("Open log and history folder")
        button.clicked.connect(self._open_data_folder)
        layout.addWidget(button, 0, Qt.AlignmentFlag.AlignLeft)
        return page

    def _build_settings(self) -> QWidget:
        config = self.monitor.config
        page = QWidget()
        layout = QVBoxLayout(page)

        grid = QGridLayout()
        for column, text in enumerate(("Alert", "Trigger at", "Recover below", "Trigger after")):
            heading = QLabel(text)
            heading.setStyleSheet(f"color: {theme.MUTED};")
            grid.addWidget(heading, 0, column)
        self.rule_inputs = {}
        for row, (key, (label, unit, *_)) in enumerate(RULE_DEFAULTS.items(), start=1):
            rule = config.rules[key]
            enabled = QCheckBox(label)
            enabled.setChecked(rule.enabled)
            spins = []
            for value, maximum, suffix in ((rule.trigger, 120, unit), (rule.recover, 120, unit),
                                           (rule.trigger_seconds, 600, " s")):
                spin = QDoubleSpinBox()
                spin.setRange(0, maximum)
                spin.setDecimals(0)
                spin.setSuffix(suffix)
                spin.setValue(value)
                spins.append(spin)
            for column, widget in enumerate((enabled, *spins)):
                grid.addWidget(widget, row, column)
            self.rule_inputs[key] = (enabled, *spins)
        layout.addLayout(grid)

        form = QFormLayout()
        self.interval = QDoubleSpinBox()
        self.interval.setRange(0.25, 10)
        self.interval.setSingleStep(0.25)
        self.interval.setSuffix(" s")
        self.interval.setValue(config.interval)
        form.addRow("Sample every", self.interval)
        self.notify = QCheckBox("Show a tray notification when an alert starts")
        self.notify.setChecked(config.notifications)
        self.to_tray = QCheckBox("Keep running in the tray when the window is closed")
        self.to_tray.setChecked(config.minimize_to_tray)
        self.record = QCheckBox("Record history to daily CSV files")
        self.record.setChecked(config.record_csv)
        for box in (self.notify, self.to_tray, self.record):
            form.addRow(box)
        layout.addLayout(form)

        save = QPushButton("Save settings")
        save.clicked.connect(self._save_settings)
        layout.addWidget(save, 0, Qt.AlignmentFlag.AlignLeft)
        self.settings_message = QLabel()
        layout.addWidget(self.settings_message)
        layout.addStretch()
        return page

    # Updating --------------------------------------------------------------

    def refresh(self) -> None:
        self._event_count, events = self.monitor.events_since(self._event_count)
        for event in events:
            when = datetime.fromtimestamp(event.timestamp).strftime("%H:%M:%S")
            self.event_list.insertItem(0, f"{when}   {event}")
            if event.active and self.tray and self.monitor.config.notifications:
                self.tray.showMessage("SysMonitor", str(event),
                                      QSystemTrayIcon.MessageIcon.Warning, 4000)
        while self.event_list.count() > 500:
            self.event_list.takeItem(500)

        if self.tabs.currentIndex() == 1:
            processes = self.monitor.processes()
            if processes is not self._process_rows:
                self._process_rows = processes
                self._fill_processes()

        snapshot = self.monitor.snapshot()
        if snapshot is None or snapshot.timestamp == self._last_timestamp:
            return
        self._last_timestamp = snapshot.timestamp
        self._set_status(snapshot.peak_alert, snapshot.active_alerts)
        self.summary.setText(f"Uptime {duration(snapshot.uptime_seconds)}")
        if self.isVisible() and not self.isMinimized() and self.tabs.currentIndex() == 0:
            self._update_overview(snapshot)

    def _update_overview(self, s) -> None:
        history = self.monitor.history()
        xs = [h.timestamp - s.timestamp for h in history]
        span = self.monitor.config.history_seconds

        self.cpu_card.value.setText(percent(s.cpu))
        details = [f"{len(s.per_core)} logical processors"]
        if s.cpu_freq_mhz:
            details.append(f"{s.cpu_freq_mhz / 1000:.2f} GHz")
        if s.cpu_temperature is not None:
            details.append(f"{s.cpu_temperature:.0f} \u00b0C")
        self.cpu_card.detail.setText("  \u00b7  ".join(details))
        self.cpu_card.set_series(xs, [[h.cpu for h in history]], span)

        self.memory_card.value.setText(percent(s.memory_percent))
        self.memory_card.detail.setText(
            f"{size(s.memory_used)} of {size(s.memory_total)}  \u00b7  swap {percent(s.swap_percent)}")
        self.memory_card.set_series(xs, [[h.memory_percent for h in history]], span)

        self.gpu_card.value.setText(percent(s.gpu))
        if s.gpus:
            gpu = max(s.gpus, key=lambda g: g.load or 0)
            self.gpu_card.title.setText(f"GPU  ({gpu.name})")
            self.gpu_card.title.setToolTip(gpu.name)
            details = []
            if gpu.temperature is not None:
                details.append(f"{gpu.temperature:.0f} \u00b0C")
            if gpu.memory_percent is not None:
                details.append(f"VRAM {percent(gpu.memory_percent)}")
            if gpu.power_watts is not None:
                details.append(f"{gpu.power_watts:.0f} W")
            self.gpu_card.detail.setText("  \u00b7  ".join(details))
        else:
            self.gpu_card.detail.setText("No supported GPU found")
        self.gpu_card.set_series(xs, [[h.gpu for h in history]], span)

        for card, first, second, arrows in (
                (self.net_card, "net_recv_bps", "net_sent_bps", ("\u2193", "\u2191")),
                (self.disk_card, "disk_read_bps", "disk_write_bps", ("R", "W"))):
            card.value.setText(f"{arrows[0]} {speed(getattr(s, first))}    "
                               f"{arrows[1]} {speed(getattr(s, second))}")
            card.set_series(xs, [[getattr(h, first) for h in history],
                                 [getattr(h, second) for h in history]], span)

        self.core_bars.set_values(s.per_core)
        self._update_volumes(s.volumes)

    def _update_volumes(self, volumes) -> None:
        for mount in set(self._volume_widgets) - {v.mount for v in volumes}:
            for widget in self._volume_widgets.pop(mount):
                widget.deleteLater()
        for volume in volumes:
            if volume.mount not in self._volume_widgets:
                label, bar = QLabel(), QProgressBar()
                bar.setTextVisible(False)
                bar.setFixedHeight(6)
                for widget in (label, bar):
                    self.volume_layout.insertWidget(self.volume_layout.count() - 1, widget)
                self._volume_widgets[volume.mount] = (label, bar)
            label, bar = self._volume_widgets[volume.mount]
            label.setText(f"{volume.mount}   {size(volume.used)} of {size(volume.total)} "
                          f"({volume.percent:.0f}%)")
            bar.setValue(round(volume.percent))
            if bar.property("full") == (volume.percent >= 90):
                continue
            bar.setProperty("full", volume.percent >= 90)
            color = theme.BAD if volume.percent >= 90 else theme.CPU
            bar.setStyleSheet(f"QProgressBar {{ background: {theme.BORDER}; border-radius: 3px; }}"
                              f"QProgressBar::chunk {{ background: {color}; border-radius: 3px; }}")

    def _set_status(self, peak: bool, alerts: tuple[str, ...]) -> None:
        if (peak, alerts) == self._shown_status:
            return  # restyling and tray updates are costly; only do them on change
        self._shown_status = (peak, alerts)
        bad = peak or bool(alerts)
        if peak:
            text = "PEAK ALERT \u00b7 throttling advised"
        elif alerts:
            text = "Alert: " + ", ".join(alerts)
        else:
            text = "Normal"
        color = theme.BAD if bad else theme.OK
        self.status.setText(text)
        self.status.setStyleSheet(f"background: {color}; color: {theme.BG};")
        icon = self.icon_bad if bad else self.icon_ok
        self.setWindowIcon(icon)
        if getattr(self, "tray", None):
            self.tray.setIcon(icon)
            self.tray.setToolTip(f"SysMonitor: {text}")

    # Processes -------------------------------------------------------------

    def _selected_process(self):
        rows = self.table.selectionModel().selectedRows()
        return self.model.rows[rows[0].row()] if rows else None

    def _remember_selection(self) -> None:
        selected = self._selected_process()
        self._keep = (selected.pid if selected else None,
                      self.table.verticalScrollBar().value())

    def _restore_selection(self) -> None:
        pid, scroll = self._keep
        for row, proc in enumerate(self.model.rows):
            if proc.pid == pid:
                self.table.selectRow(row)
                break
        self.table.verticalScrollBar().setValue(scroll)
        self.end_button.setEnabled(self._selected_process() is not None)

    def _fill_processes(self) -> None:
        self.model.update(self._process_rows, self.filter.text())

    def _end_selected(self) -> None:
        proc = self._selected_process()  # captured now; the table keeps refreshing
        if proc is None:
            return
        answer = QMessageBox.question(
            self, "End process",
            f"End {proc.name} (PID {proc.pid})?\nUnsaved work in it will be lost.")
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            terminate_process(proc)
            log.info("Ended process %s (%s)", proc.name, proc.pid)
        except psutil.Error as exc:
            QMessageBox.warning(self, "Could not end process", str(exc))

    # Actions ---------------------------------------------------------------

    def _save_settings(self) -> None:
        config: Config = copy.deepcopy(self.monitor.config)
        for key, (enabled, trigger, recover, hold) in self.rule_inputs.items():
            rule = config.rules[key]
            rule.enabled = enabled.isChecked()
            rule.trigger, rule.recover = trigger.value(), recover.value()
            rule.trigger_seconds = hold.value()
        config.interval = self.interval.value()
        config.notifications = self.notify.isChecked()
        config.minimize_to_tray = self.to_tray.isChecked()
        config.record_csv = self.record.isChecked()
        try:
            self.monitor.apply_config(config)
            save_config(config, self.config_path)
        except (ValueError, OSError) as exc:
            self.settings_message.setText(f"Not saved: {exc}")
            self.settings_message.setStyleSheet(f"color: {theme.BAD};")
            return
        self.settings_message.setText("Saved.")
        self.settings_message.setStyleSheet(f"color: {theme.OK};")

    def _open_data_folder(self) -> None:
        data_dir().mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(data_dir())))

    def _show_window(self) -> None:
        self.showNormal()
        self.activateWindow()
        self._last_timestamp = 0.0  # redraw immediately

    def quit(self) -> None:
        self._quitting = True
        self.close()
        QApplication.quit()

    def closeEvent(self, event) -> None:
        if self.tray and self.monitor.config.minimize_to_tray and not self._quitting:
            event.ignore()
            self.hide()
            return
        event.accept()
        QApplication.quit()


def run(config: Config, config_path: Path | None = None) -> int:
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName("SysMonitor")
    app.setStyle("Fusion")
    app.setPalette(theme.palette())
    app.setStyleSheet(theme.STYLE)
    app.setQuitOnLastWindowClosed(False)
    with Monitor(config) as monitor:
        window = MainWindow(monitor, config_path)
        window.show()
        watchdog = StallWatchdog(window)
        try:
            return app.exec()
        finally:
            watchdog.stop()
