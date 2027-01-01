"""Small flourishes for Lively motion: confetti, a drifting colour glow, a loading skeleton and a busy badge.

Every one of them does nothing (or shows a still picture) with Lively motion off, and none keeps a timer running
while it is hidden or idle."""

import math
import random

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPainterPath, QRadialGradient
from PySide6.QtWidgets import QHBoxLayout, QLabel, QWidget

from core.theme.design_tokens import RAINBOW
from ui.toolkit import motion
from ui.toolkit.kit_base import color, pal, rounded, theme_signal
from ui.toolkit.shape_spinner import ShapeSpinner


class ConfettiOverlay(QWidget):
    """Small turning shapes burst up and fall when a download finishes. Covers the window, never takes the mouse."""

    PIECES = 36
    SECONDS = 1.6

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self._pieces: list[list[float]] = []  # x, y, vx, vy, angle, spin, size, colour index, shape
        self._age = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)
        self.hide()

    def active(self) -> bool:
        return self._timer.isActive()

    def burst(self, origin: QPointF | None = None) -> None:
        if not motion.lively():
            return
        self.setGeometry(self.parentWidget().rect())
        origin = origin or QPointF(self.width() / 2, self.height() - 60)
        rnd = random.Random()  # noqa: S311 (decoration only)
        self._pieces = [
            [
                origin.x(),
                origin.y(),
                rnd.uniform(-260, 260),
                rnd.uniform(-620, -260),
                rnd.uniform(0, 6.28),
                rnd.uniform(-9, 9),
                rnd.uniform(5, 9),
                float(rnd.randrange(4)),
                float(rnd.randrange(3)),
            ]
            for _ in range(self.PIECES)
        ]
        self._age = 0.0
        self.show()
        self.raise_()
        self._timer.start()

    def _tick(self) -> None:
        dt = 0.016
        self._age += dt
        for p in self._pieces:
            p[3] += 900 * dt  # gravity
            p[0] += p[2] * dt
            p[1] += p[3] * dt
            p[4] += p[5] * dt
        if self._age >= self.SECONDS or not motion.lively():
            self._timer.stop()
            self._pieces = []
            self.hide()
            return
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        palette = pal()
        tints = [
            palette["accent"],
            palette.get("success", palette["accent"]),
            palette.get("warning", palette["accent"]),
            palette["fg"],
        ]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        fade = max(0.0, min(1.0, (self.SECONDS - self._age) / 0.5))
        p.setPen(Qt.PenStyle.NoPen)
        for x, y, _vx, _vy, angle, _spin, size, tint, shape in self._pieces:
            p.setBrush(color(tints[int(tint)], fade))
            p.save()
            p.translate(x, y)
            p.rotate(math.degrees(angle))
            if int(shape) == 0:
                p.drawEllipse(QPointF(0, 0), size / 2, size / 2)
            elif int(shape) == 1:
                p.drawRoundedRect(QRectF(-size / 2, -size / 2, size, size), 2, 2)
            else:
                path = QPainterPath()
                path.moveTo(0, -size / 2)
                path.lineTo(size / 2, size / 2)
                path.lineTo(-size / 2, size / 2)
                path.closeSubpath()
                p.drawPath(path)
            p.restore()
        p.end()


class DriftGlow:
    """A slow, soft pair of colour glows behind the window's content. `paint()` is called by the window's paint
    event; the timer only runs while lively, visible and not minimised."""

    def __init__(self, window: QWidget):
        self._window = window
        self._t = 0.0
        self._timer = QTimer(window)
        self._timer.setInterval(50)
        self._timer.timeout.connect(self._tick)
        motion.on_lively_changed(self.sync)

    def sync(self) -> None:
        want = motion.lively() and self._window.isVisible() and not self._window.isMinimized()
        if want and not self._timer.isActive():
            self._timer.start()
        elif not want and self._timer.isActive():
            self._timer.stop()
            self._window.update()

    def _tick(self) -> None:
        if not self._window.isVisible() or self._window.isMinimized():
            self._timer.stop()
            return
        self._t += 0.05
        self._window.update()

    def paint(self, painter: QPainter) -> None:
        if not motion.lively():
            return
        w, h = self._window.width(), self._window.height()
        accent = QColor(pal()["accent"])
        for k, (fx, fy) in enumerate(((0.8, 0.5), (0.6, 0.9))):
            cx = w * (0.5 + 0.35 * math.sin(self._t * 0.12 * fx + k * 2.1))
            cy = h * (0.5 + 0.35 * math.cos(self._t * 0.10 * fy + k * 1.3))
            radius = max(w, h) * 0.45
            grad = QRadialGradient(QPointF(cx, cy), radius)
            glow = QColor(accent)
            glow.setAlphaF(0.10)
            grad.setColorAt(0.0, glow)
            glow.setAlphaF(0.0)
            grad.setColorAt(1.0, glow)
            painter.fillRect(self._window.rect(), grad)


class SkeletonShimmer(QWidget):
    """Coloured placeholder bars (one rainbow colour each) with a light band sweeping across, and a row of rainbow
    bars that bounce, shown where a list is still loading. Still with motion off."""

    def __init__(self, rows: int = 3, parent: QWidget | None = None):
        super().__init__(parent)
        self._rows = rows
        self._x = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)
        self._t = 0.0
        self.setMinimumHeight(rows * 22 + 48)
        self.setAccessibleName("Loading")
        theme_signal().connect(self.update)

    def _sync(self) -> None:
        want = motion.lively() and self.isVisible()
        if want != self._timer.isActive():
            self._timer.start() if want else self._timer.stop()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._sync()

    def hideEvent(self, event) -> None:  # noqa: N802
        super().hideEvent(event)
        self._timer.stop()

    def _tick(self) -> None:
        self._x = (self._x + 0.02) % 1.4
        self._t += 0.033
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        palette = pal()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        band_x = (self._x - 0.2) * self.width()
        for i in range(self._rows):
            width = self.width() * (0.92 - 0.18 * (i % 3))
            bar = QRectF(0, 4 + i * 22, width, 12)
            path = rounded(bar, bar.height() / 2)
            p.fillPath(path, color(RAINBOW[i % len(RAINBOW)], 0.26))
            if motion.lively():
                p.save()
                p.setClipPath(path)
                p.fillRect(QRectF(band_x, bar.top(), self.width() * 0.2, bar.height()), color(palette["fg"], 0.10))
                p.restore()
        base_y = self._rows * 22 + 40
        for i, tint in enumerate(RAINBOW[:5]):
            lift = max(0.0, math.sin(self._t * 6.0 - i * 0.7)) if motion.lively() else 0.0
            height = 14 + 22 * lift
            column = QRectF(i * 20, base_y - height, 14, height)
            p.fillPath(rounded(column, column.width() / 2), color(tint))
        p.end()


class BusyBadge(QWidget):
    """A small pill in the window's top right corner: the shape-changing loader and a short text, while a check
    (for updates, say) is running."""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setObjectName("busyBadge")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 4, 16, 4)
        lay.setSpacing(8)
        self.spinner = ShapeSpinner(20)
        self.label = QLabel("")
        lay.addWidget(self.spinner)
        lay.addWidget(self.label)
        theme_signal().connect(self.update)
        self.hide()

    def show_busy(self, text: str) -> None:
        self.label.setText(text)
        self.setAccessibleName(text)
        self.adjustSize()
        self.place()
        self.show()
        self.raise_()

    def hide_busy(self) -> None:
        self.hide()

    def place(self) -> None:
        parent = self.parentWidget()
        if parent is not None:
            self.move(parent.width() - self.width() - 18, 14)

    def paintEvent(self, _event) -> None:  # noqa: N802
        palette = pal()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        shape = rounded(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), self.height() / 2)
        p.fillPath(shape, color(palette.get("surface_container_high", palette["secondary_container"])))
        p.setPen(color(palette["fg"], 0.12))
        p.drawPath(shape)
        p.end()
