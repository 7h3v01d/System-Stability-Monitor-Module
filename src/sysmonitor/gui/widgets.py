from __future__ import annotations

import math

import pyqtgraph as pg
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QFrame, QLabel, QSizePolicy, QVBoxLayout, QWidget

from . import theme


class Card(QFrame):
    def __init__(self, title: str):
        super().__init__()
        self.setObjectName("card")
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(14, 12, 14, 12)
        self.body.setSpacing(4)
        self.title = self.label("title", title)

    def label(self, name: str, text: str = "") -> QLabel:
        label = QLabel(text)
        label.setObjectName(name)
        # Long text must not force the window wider.
        label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.body.addWidget(label)
        return label


class GraphCard(Card):
    """A headline value above a rolling graph of one or more series."""

    def __init__(self, title: str, colors: list[str], fixed_percent: bool = True):
        super().__init__(title)
        self.value = self.label("value", "--")
        self.detail = self.label("detail")
        self.plot = pg.PlotWidget(background=theme.CARD)
        self.plot.setMinimumHeight(90)
        self.plot.setMenuEnabled(False)
        self.plot.setMouseEnabled(False, False)
        self.plot.hideButtons()
        self.plot.hideAxis("bottom")
        self.plot.getAxis("left").setWidth(52)
        self.plot.getAxis("left").setTextPen(theme.MUTED)
        self.plot.showGrid(y=True, alpha=0.15)
        self.fixed_percent = fixed_percent
        self._top = 0
        if fixed_percent:
            self.plot.setYRange(0, 100, padding=0.02)
        else:
            self.plot.getAxis("left").tickStrings = self._rate_ticks
        self.curves = []
        for color in colors:
            fill = QColor(color)
            fill.setAlpha(40)
            self.curves.append(self.plot.plot(
                pen=pg.mkPen(color, width=1), fillLevel=0, brush=fill, connect="finite"))
        self.body.addWidget(self.plot, 1)

    @staticmethod
    def _rate_ticks(values, scale, spacing):
        def short(v):
            for unit in ("", "K", "M", "G"):
                if v < 1024:
                    return f"{v:.0f}{unit}"
                v /= 1024
            return f"{v:.0f}T"

        return [short(max(v, 0)) for v in values]

    def set_series(self, xs: list[float], series: list[list[float | None]], span: float) -> None:
        peak = 0.0
        for curve, ys in zip(self.curves, series):
            data = [math.nan if y is None else y for y in ys]
            curve.setData(xs, data)
            peak = max([peak, *(y for y in data if not math.isnan(y))])
        self.plot.setXRange(-span, 0, padding=0)
        if not self.fixed_percent:
            # Step in powers of two so the axis is not laid out again every tick.
            top = 2 ** math.ceil(math.log2(max(peak * 1.2, 16 * 1024)))
            if top != self._top:
                self._top = top
                self.plot.setYRange(0, top, padding=0)


class CoreBars(QWidget):
    """One vertical bar per logical processor."""

    def __init__(self):
        super().__init__()
        self.values: tuple[float, ...] = ()
        self.setMinimumHeight(60)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)

    def set_values(self, values: tuple[float, ...]) -> None:
        self.values = values
        self.setToolTip("\n".join(f"Core {i}: {v:.0f}%" for i, v in enumerate(values)))
        self.update()

    def paintEvent(self, _event) -> None:
        if not self.values:
            return
        painter = QPainter(self)
        painter.setPen(Qt.PenStyle.NoPen)
        slot = self.width() / len(self.values)
        gap = min(3.0, slot * 0.2)
        for i, value in enumerate(self.values):
            x = i * slot + gap / 2
            painter.setBrush(QColor(theme.BORDER))
            painter.drawRoundedRect(QRectF(x, 0, slot - gap, self.height()), 2, 2)
            height = self.height() * min(value, 100) / 100
            painter.setBrush(QColor(theme.BAD if value >= 95 else theme.CPU))
            painter.drawRoundedRect(QRectF(x, self.height() - height, slot - gap, height), 2, 2)
