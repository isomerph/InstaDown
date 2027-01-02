"""Small playful controls from the design prototype: a stepper with a springy number, a star rating and a range
slider. They look the same with Lively motion off; the springs only move things when it is on."""

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QFontMetrics, QPainter, QPolygonF
from PySide6.QtWidgets import QSizePolicy, QWidget

from ui.toolkit import motion
from ui.toolkit.kit_base import STATE, color, pal, rounded, theme_signal


class Stepper(QWidget):
    """[ - 12 + ]: round minus and plus buttons around a number that bounces when it changes."""

    valueChanged = Signal(int)

    def __init__(self, minimum: int = 0, maximum: int = 99, value: int = 0, suffix: str = "", parent=None):
        super().__init__(parent)
        self._min, self._max, self._value, self._suffix = minimum, maximum, value, suffix
        self._hover = 0  # -1 minus, 1 plus
        self._pressed = 0
        self._bump = motion.Spring(self, 0.0, self.update, always=True)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        theme_signal().connect(self.update)

    def value(self) -> int:
        return self._value

    # The parts of the QSpinBox API the settings use, so a stepper can stand in for a spin box.
    def minimum(self) -> int:
        return self._min

    def maximum(self) -> int:
        return self._max

    def setMinimum(self, value: int) -> None:  # noqa: N802
        self.setRange(value, max(self._max, value))

    def setMaximum(self, value: int) -> None:  # noqa: N802
        self.setRange(min(self._min, value), value)

    def setRange(self, minimum: int, maximum: int) -> None:  # noqa: N802
        self._min, self._max = int(minimum), max(int(minimum), int(maximum))
        self.setValue(self._value)  # clamps, and tells listeners if the range moved it
        self.update()

    def setSuffix(self, suffix: str) -> None:  # noqa: N802
        self._suffix = suffix
        self.update()

    def wheelEvent(self, event) -> None:  # noqa: N802
        if self.hasFocus() and self.isEnabled():
            self.setValue(self._value + (1 if event.angleDelta().y() > 0 else -1))
            event.accept()
        else:
            event.ignore()  # a scroll over the page keeps scrolling the page

    def setValue(self, value: int) -> None:  # noqa: N802
        value = max(self._min, min(self._max, int(value)))
        if value == self._value:
            return
        direction = 1.0 if value > self._value else -1.0
        self._value = value
        self._bump.jump(direction)
        self._bump.to(0.0)
        self.valueChanged.emit(value)
        self.update()

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(136, 40)

    def _zone(self, x: float) -> int:
        return -1 if x < 40 else (1 if x > self.width() - 40 else 0)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        self._hover = self._zone(event.position().x())
        self.update()

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = 0
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self._pressed = self._zone(event.position().x()) if self.isEnabled() else 0
        if self._pressed:
            self.setValue(self._value + self._pressed)
        self.update()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._pressed = 0
        self.update()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if not self.isEnabled():
            return
        step = {Qt.Key.Key_Right: 1, Qt.Key.Key_Up: 1, Qt.Key.Key_Left: -1, Qt.Key.Key_Down: -1}.get(event.key())
        if step:
            self.setValue(self._value + step)
        else:
            super().keyPressEvent(event)

    def paintEvent(self, _event) -> None:  # noqa: N802
        palette = pal()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        lively = motion.lively()
        if not self.isEnabled():
            p.setOpacity(STATE["disabled_content"])
        p.fillPath(
            rounded(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), self.height() / 2),
            color(palette["secondary_container"], 0.6),
        )
        for sign, glyph in ((-1, "−"), (1, "+")):
            cx = 20 if sign < 0 else self.width() - 20
            ok = self._min < self._value if sign < 0 else self._value < self._max
            squeeze = lively and self._pressed == sign
            r = 14.0 * (0.8 if squeeze else 1.0)
            box = QRectF(cx - r, self.height() / 2 - r, 2 * r, 2 * r)
            radius = r * (0.35 if squeeze else 1.0)
            alpha = 1.0 if ok else STATE["disabled_content"]
            p.fillPath(
                rounded(box, radius),
                color(palette["accent"], alpha if self._hover == sign or squeeze else alpha * 0.85),
            )
            p.setPen(color(palette["accent_fg"], alpha))
            p.drawText(box, Qt.AlignmentFlag.AlignCenter, glyph)
        font = self.font()
        font.setBold(True)
        p.setFont(font)
        p.setPen(color(palette["fg"]))
        bump = self._bump.value if lively else 0.0
        text = f"{self._value}{self._suffix}"
        width = QFontMetrics(font).horizontalAdvance(text)
        mid = self.width() / 2
        p.save()
        p.translate(mid, self.height() / 2 - bump * 6)
        p.scale(1 + abs(bump) * 0.25, 1 + abs(bump) * 0.25)
        p.drawText(QRectF(-width / 2 - 4, -12, width + 8, 24), Qt.AlignmentFlag.AlignCenter, text)
        p.restore()
        p.end()


def _star(center: QPointF, outer: float) -> QPolygonF:
    import math

    points = []
    for i in range(10):
        radius = outer if i % 2 == 0 else outer * 0.45
        angle = -math.pi / 2 + i * math.pi / 5
        points.append(QPointF(center.x() + radius * math.cos(angle), center.y() + radius * math.sin(angle)))
    return QPolygonF(points)


class StarRating(QWidget):
    """Five stars; the chosen ones fill with a small pop, one after another, when Lively motion is on."""

    valueChanged = Signal(int)

    STARS = 5

    def __init__(self, value: int = 0, parent=None):
        super().__init__(parent)
        self._value = value
        self._hover = 0
        self._pops = [motion.Spring(self, 0.0, self.update) for _ in range(self.STARS)]
        for i in range(self.STARS):
            self._pops[i].jump(1.0 if i < value else 0.0)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        theme_signal().connect(self.update)

    def value(self) -> int:
        return self._value

    def setValue(self, value: int) -> None:  # noqa: N802
        value = max(0, min(self.STARS, int(value)))
        if value == self._value:
            return
        self._value = value
        for i, spring in enumerate(self._pops):
            spring.to(1.0 if i < value else 0.0)
        self.valueChanged.emit(value)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(self.STARS * 30, 32)

    def _at(self, x: float) -> int:
        return max(1, min(self.STARS, int(x // 30) + 1))

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        self._hover = self._at(event.position().x())
        self.update()

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = 0
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        n = self._at(event.position().x())
        self.setValue(0 if n == self._value else n)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        step = {Qt.Key.Key_Right: 1, Qt.Key.Key_Up: 1, Qt.Key.Key_Left: -1, Qt.Key.Key_Down: -1}.get(event.key())
        if step:
            self.setValue(self._value + step)
        else:
            super().keyPressEvent(event)

    def paintEvent(self, _event) -> None:  # noqa: N802
        palette = pal()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        for i in range(self.STARS):
            t = max(0.0, min(1.3, self._pops[i].value))
            lit = i < (self._hover or self._value)
            scale = (
                1.0
                + (0.25 * (t - 0.8) if motion.lively() and t > 0.8 else 0.0)
                + (0.1 if self._hover == i + 1 else 0.0)
            )
            shape = _star(QPointF(15 + i * 30, 16), 12 * scale)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(color(palette["accent"]) if lit else color(palette["fg"], 0.2))
            p.drawPolygon(shape)
        p.end()


class RangeSlider(QWidget):
    """Two handles on one track, for a from-to range (for example the hours of a schedule)."""

    rangeChanged = Signal(int, int)

    def __init__(self, minimum: int = 0, maximum: int = 100, low: int = 20, high: int = 80, parent=None):
        super().__init__(parent)
        self._min, self._max, self._low, self._high = minimum, maximum, low, high
        self._drag = 0
        self._grow = [motion.Spring(self, 0.0, self.update), motion.Spring(self, 0.0, self.update)]
        self.setMinimumSize(160, 32)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        theme_signal().connect(self.update)

    def range(self) -> tuple[int, int]:
        return self._low, self._high

    def setRange(self, low: int, high: int) -> None:  # noqa: N802
        low = max(self._min, min(low, self._max))
        high = max(low, min(high, self._max))
        if (low, high) != (self._low, self._high):
            self._low, self._high = low, high
            self.rangeChanged.emit(low, high)
            self.update()

    def _x(self, value: int) -> float:
        return 14 + (self.width() - 28) * (value - self._min) / max(1, self._max - self._min)

    def _value_at(self, x: float) -> int:
        return round(self._min + (x - 14) / max(1, self.width() - 28) * (self._max - self._min))

    def mousePressEvent(self, event) -> None:  # noqa: N802
        x = event.position().x()
        self._drag = 1 if abs(x - self._x(self._low)) <= abs(x - self._x(self._high)) else 2
        self._grow[self._drag - 1].to(1.0)
        self.mouseMoveEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if not self._drag:
            return
        value = self._value_at(event.position().x())
        if self._drag == 1:
            self.setRange(min(value, self._high), self._high)
        else:
            self.setRange(self._low, max(value, self._low))

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        for spring in self._grow:
            spring.to(0.0)
        self._drag = 0

    def keyPressEvent(self, event) -> None:  # noqa: N802
        step = {Qt.Key.Key_Right: 1, Qt.Key.Key_Left: -1}.get(event.key())
        if step:
            self.setRange(
                self._low, self._high + step
            ) if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else self.setRange(self._low + step, self._high)
        else:
            super().keyPressEvent(event)

    def paintEvent(self, _event) -> None:  # noqa: N802
        palette = pal()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        cy = self.height() / 2
        p.fillPath(rounded(QRectF(10, cy - 3, self.width() - 20, 6), 3), color(palette["secondary_container"]))
        a, b = self._x(self._low), self._x(self._high)
        p.fillPath(rounded(QRectF(a, cy - 3, max(6.0, b - a), 6), 3), color(palette["accent"]))
        p.setPen(Qt.PenStyle.NoPen)
        for x, spring in ((a, self._grow[0]), (b, self._grow[1])):
            grow = max(0.0, spring.value) if motion.lively() else 0.0
            p.setBrush(color(palette["accent"]))
            p.drawEllipse(QPointF(x, cy), 9 + grow * 4, 9 + grow * 4)
        p.end()
