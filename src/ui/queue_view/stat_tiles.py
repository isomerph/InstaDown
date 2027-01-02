"""Three big tiles at the top of the Downloads page: how many are active, the combined speed, how many are done.

The numbers count up and down with a spring when Lively motion is on, and jump otherwise."""

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import QSizePolicy, QWidget

from core.base import tr
from core.utils import format_speed
from ui.toolkit import motion
from ui.toolkit.kit_base import color, pal, rounded, theme_signal

RADIUS = 24.0
GAP = 12.0


class StatTiles(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("statTiles")
        self.setFixedHeight(68)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._values = [0.0, 0.0, 0.0]
        self._notes = ["", "", ""]  # a small line under each label, e.g. "2 queued"
        self._springs = [motion.Spring(self, 0.0, self.update) for _ in range(3)]
        self.setAccessibleName(tr("Download statistics", "QueueWidget"))
        theme_signal().connect(self.update)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(480, 68)

    def set_values(self, active: int, speed_bps: float, done: int, notes: tuple[str, str, str] = ("", "", "")) -> None:
        self._notes = list(notes)
        self._values = [float(active), float(speed_bps), float(done)]
        for spring, value in zip(self._springs, self._values, strict=True):
            spring.to(value)
        self.setAccessibleDescription(
            tr("{active} active, {speed}, {done} finished", "QueueWidget").format(
                active=active, speed=format_speed(speed_bps), done=done
            )
        )
        self.update()

    def _tiles(self) -> list[tuple[str, str, QColor, QColor]]:
        palette = pal()
        success = QColor(palette["success"])
        success.setAlphaF(0.22)
        return [
            (
                tr("Active", "QueueWidget"),
                "count",
                color(palette["primary_container"]),
                color(palette["on_primary_container"]),
            ),
            (
                tr("Speed", "QueueWidget"),
                "speed",
                color(palette["secondary_container"]),
                color(palette["on_secondary_container"]),
            ),
            (tr("Finished", "QueueWidget"), "count", success, color(palette["fg"])),
        ]

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        width = (self.width() - 2 * GAP) / 3
        label_font = QFont(self.font())
        label_font.setPointSizeF(max(8.0, label_font.pointSizeF() - 1))
        number_font = QFont(self.font())
        number_font.setPointSizeF(number_font.pointSizeF() + 8)
        number_font.setBold(True)
        for i, (label, kind, fill, ink) in enumerate(self._tiles()):
            box = QRectF(i * (width + GAP), 0, width, self.height())
            p.fillPath(rounded(box, RADIUS), fill)
            shown = max(0.0, self._springs[i].value if motion.lively() else self._values[i])
            text = format_speed(shown) if kind == "speed" else str(round(shown))
            inner = box.adjusted(16, 8, -12, -6)
            p.setPen(color(ink.name(), 0.85))
            p.setFont(label_font)
            p.drawText(
                inner,
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
                f"{label}  ·  {self._notes[i]}" if self._notes[i] else label,
            )
            p.setPen(ink)
            p.setFont(number_font)
            p.drawText(inner, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom, text)
        p.end()
