"""A busy indicator that keeps turning into the next shape (circle, soft square, flower, triangle).

With "Lively motion" off, or with reduced motion, it is a still rounded shape and no timer runs."""

import math

from PySide6.QtCore import QPointF, QSize, Qt, QTimer
from PySide6.QtGui import QPainter, QPainterPath
from PySide6.QtWidgets import QSizePolicy, QWidget

from ui.toolkit import motion
from ui.toolkit.kit_base import color, pal

# (lobes, depth): radius = 1 + depth * cos(lobes * angle). (0, 0) is a circle.
SHAPES = ((0, 0.0), (4, 0.14), (8, 0.08), (3, 0.16), (12, 0.06))
SECONDS_PER_SHAPE = 0.85


def blob_points(phase: float, count: int = 96) -> list[tuple[float, float]]:
    """Unit-radius outline at `phase` (shapes passed so far, fractional); turns slowly as it changes."""
    index = math.floor(phase)
    a = SHAPES[index % len(SHAPES)]
    b = SHAPES[(index + 1) % len(SHAPES)]
    t = phase - index
    mix = t * t * (3 - 2 * t)  # smoothstep: lingers on each shape, changes quickly between them
    points = []
    for i in range(count):
        angle = i / count * 2 * math.pi
        ra = 1 + a[1] * math.cos(a[0] * angle)
        rb = 1 + b[1] * math.cos(b[0] * angle)
        r = ra + (rb - ra) * mix
        turned = angle + phase * 0.8
        points.append((math.cos(turned) * r, math.sin(turned) * r))
    return points


class ShapeSpinner(QWidget):
    def __init__(self, size: int = 32, parent=None):
        super().__init__(parent)
        self._size = size
        self._phase = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._advance)
        self.setFixedSize(size, size)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setAccessibleName("Working")

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(self._size, self._size)

    def animating(self) -> bool:
        return self._timer.isActive()

    def _wanted(self) -> bool:
        return motion.lively() and self.isVisible()

    def _sync(self) -> None:
        if self._wanted() and not self._timer.isActive():
            self._timer.start()
        elif not self._wanted() and self._timer.isActive():
            self._timer.stop()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._sync()

    def hideEvent(self, event) -> None:  # noqa: N802
        super().hideEvent(event)
        self._timer.stop()

    def _advance(self) -> None:
        if not motion.lively():
            self._sync()
            return
        self._phase += 0.033 / SECONDS_PER_SHAPE
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        phase = self._phase if motion.lively() else 1.0  # still: the soft square
        radius = self._size * 0.40
        centre = QPointF(self.width() / 2, self.height() / 2)
        path = QPainterPath()
        for i, (x, y) in enumerate(blob_points(phase)):
            point = QPointF(centre.x() + x * radius, centre.y() + y * radius)
            if i == 0:
                path.moveTo(point)
            else:
                path.lineTo(point)
        path.closeSubpath()
        p.setPen(Qt.PenStyle.NoPen)
        p.fillPath(path, color(pal()["accent"]))
