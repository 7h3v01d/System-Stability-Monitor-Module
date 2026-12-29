"""A small always-on-top readout."""

from __future__ import annotations

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QFrame, QGridLayout, QLabel, QMenu, QPushButton, QVBoxLayout, QWidget

from ..formatting import percent, speed
from . import theme


class MiniWindow(QWidget):
    expand_requested = Signal()
    quit_requested = Signal()

    def __init__(self):
        super().__init__(None, Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint)
        self.setWindowTitle("SysMonitor mini")
        self._drag: QPoint | None = None
        self._bad = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.frame = QFrame()
        self.frame.setObjectName("card")
        outer.addWidget(self.frame)
        grid = QGridLayout(self.frame)
        grid.setContentsMargins(12, 8, 8, 10)
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(2)

        self.status = QLabel("Starting...")
        grid.addWidget(self.status, 0, 0, 1, 2)
        expand = QPushButton("Expand")
        expand.setStyleSheet("padding: 1px 8px;")
        expand.clicked.connect(self.expand_requested)
        grid.addWidget(expand, 0, 2, Qt.AlignmentFlag.AlignRight)

        self.values = {}
        for column, (key, title) in enumerate((("cpu", "CPU"), ("memory", "RAM"), ("gpu", "GPU"))):
            heading, value = QLabel(title), QLabel("--")
            heading.setObjectName("title")
            value.setObjectName("value")
            value.setMinimumWidth(72)
            grid.addWidget(heading, 1, column)
            grid.addWidget(value, 2, column)
            self.values[key] = value
        self.network = QLabel()
        self.network.setObjectName("detail")
        grid.addWidget(self.network, 3, 0, 1, 3)
        self.set_status(False, "Starting...")

    def set_status(self, bad: bool, text: str) -> None:
        self.status.setText(text)
        self.status.setToolTip(text)
        if bad != self._bad:
            self._bad = bad
            color = theme.BAD if bad else theme.OK
            self.status.setStyleSheet(f"color: {color}; font-weight: 600;")
            self.frame.setStyleSheet(
                f"QFrame#card {{ border: 2px solid {color if bad else theme.BORDER}; }}")

    def update_sample(self, s) -> None:
        self.values["cpu"].setText(percent(s.cpu))
        self.values["memory"].setText(percent(s.memory_percent))
        self.values["gpu"].setText(percent(s.gpu))
        self.network.setText(f"\u2193 {speed(s.net_recv_bps)}    \u2191 {speed(s.net_sent_bps)}")

    def place(self, saved) -> None:
        """Go to the saved spot, unless that screen is no longer there."""
        self.adjustSize()
        if saved and QGuiApplication.screenAt(QPoint(*saved) + QPoint(20, 20)):
            self.move(*saved)
            return
        area = QGuiApplication.primaryScreen().availableGeometry()
        self.move(area.right() - self.width() - 16, area.top() + 16)

    # Dragging: there is no title bar to do it with.
    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag = event.globalPosition().toPoint() - self.pos()

    def mouseMoveEvent(self, event) -> None:
        if self._drag is not None:
            self.move(event.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, _event) -> None:
        self._drag = None

    def mouseDoubleClickEvent(self, _event) -> None:
        self.expand_requested.emit()

    def contextMenuEvent(self, event) -> None:
        menu = QMenu(self)
        menu.addAction("Open full dashboard", self.expand_requested.emit)
        menu.addAction("Quit SysMonitor", self.quit_requested.emit)
        menu.exec(event.globalPos())

    def closeEvent(self, event) -> None:
        event.ignore()  # Alt+F4 returns to the dashboard rather than vanishing
        self.expand_requested.emit()
