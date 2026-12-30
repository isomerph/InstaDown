"""A morphing blob with a glyph in its centre: stands in for a thumbnail that does not exist (yet)."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPainterPath
from PySide6.QtWidgets import QWidget

from ui.toolkit import icons, motion
from ui.toolkit.kit_base import pal
from ui.toolkit.shape_spinner import SECONDS_PER_SHAPE, blob_points
from ui.toolkit.ui_kit import draw_kind_glyph


class KindBlob(QWidget):
    """Soft rounded shape in `tint` with the file kind's glyph (or a named icon) on top.

    It morphs and turns while `active` and lively motion is on; otherwise it stays a still soft square.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._tint = QColor(pal()["muted"])
        self._kind = ""
        self._icon = "download"
        self._active = False
        self._phase = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(40)
        self._timer.timeout.connect(self._advance)

    def set_look(self, tint: QColor, kind: str, icon: str, active: bool) -> None:
        self._tint, self._kind, self._icon, self._active = QColor(tint), kind, icon, active
        self._sync()
        self.update()

    def animating(self) -> bool:
        return self._timer.isActive()

    def _wanted(self) -> bool:
        return self._active and motion.lively() and self.isVisible()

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
        if not self._wanted():
            self._sync()
            return
        self._phase += 0.04 / SECONDS_PER_SHAPE
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            area = QRectF(self.rect())
            fill = QColor(self._tint)
            fill.setAlphaF(0.24)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(fill)
            if self._wanted():
                radius = min(area.width(), area.height()) * 0.40
                centre = area.center()
                path = QPainterPath()
                for i, (x, y) in enumerate(blob_points(self._phase)):
                    point = QPointF(centre.x() + x * radius, centre.y() + y * radius)
                    if i == 0:
                        path.moveTo(point)
                    else:
                        path.lineTo(point)
                path.closeSubpath()
                painter.drawPath(path)
            else:
                painter.drawRoundedRect(area, 16, 16)
            if self._kind:
                draw_kind_glyph(painter, self._kind, area, self._tint)
            else:
                side = 24
                glyph = icons.icon(self._icon, self._tint.name(), side).pixmap(side, side)
                painter.drawPixmap(int((area.width() - side) / 2), int((area.height() - side) / 2), glyph)
        finally:
            painter.end()
