"""Small painted pieces for the first-run wizard and the What's New dialog.

Everything reads the live palette, so the pieces follow the theme."""

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QLinearGradient, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from core.theme.design_tokens import QSS_PILL, RADIUS
from ui.toolkit.kit_base import color, pal, rounded


class StepBar(QWidget):
    """A row of thin segments that fill in as the steps advance."""

    def __init__(self, total: int, parent=None):
        super().__init__(parent)
        self._total = max(1, total)
        self._step = 0
        self.setFixedHeight(6)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAccessibleName("Setup progress")

    def set_step(self, index: int) -> None:
        self._step = max(0, min(self._total - 1, index))
        self.setAccessibleDescription(f"Step {self._step + 1} of {self._total}")
        self.update()

    def step(self) -> int:
        return self._step

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        palette = pal()
        gap = 6.0
        width = (self.width() - gap * (self._total - 1)) / self._total
        for i in range(self._total):
            rect = QRectF(i * (width + gap), 0, width, self.height())
            p.fillPath(
                rounded(rect, self.height() / 2), color(palette["accent"] if i <= self._step else palette["border"])
            )


class BrandTile(QWidget):
    """A rounded accent-gradient tile with a download arrow."""

    def __init__(self, size: int = 72, parent=None):
        super().__init__(parent)
        self.setFixedSize(size, size)
        self.setAccessibleName("Media Downloader Ultra logo")

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        palette = pal()
        s = float(self.width())
        # soft glow behind the tile
        for i, alpha in enumerate((0.05, 0.08, 0.12)):
            inset = 1.0 + i * 3.0
            p.fillPath(
                rounded(QRectF(inset, inset + 3, s - 2 * inset, s - 2 * inset), s * 0.3),
                color(palette["accent"], alpha),
            )
        body = QRectF(5, 5, s - 10, s - 10)
        grad = QLinearGradient(body.topLeft(), body.bottomRight())
        grad.setColorAt(0.0, color(palette["accent"]))
        grad.setColorAt(1.0, color(palette.get("tertiary", palette["accent"])))
        p.fillPath(rounded(body, s * 0.26), grad)
        pen = QPen(color(palette["accent_fg"]), s * 0.075)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        cx, top, bottom = s / 2, s * 0.28, s * 0.62
        p.drawLine(QPointF(cx, top), QPointF(cx, bottom))
        p.drawPolyline(
            QPolygonF(
                [
                    QPointF(cx - s * 0.14, bottom - s * 0.14),
                    QPointF(cx, bottom),
                    QPointF(cx + s * 0.14, bottom - s * 0.14),
                ]
            )
        )
        p.drawLine(QPointF(cx - s * 0.2, s * 0.74), QPointF(cx + s * 0.2, s * 0.74))


class CheckBadge(QWidget):
    """A round badge with a tick: success ring and glow."""

    def __init__(self, size: int = 64, parent=None):
        super().__init__(parent)
        self.setFixedSize(size, size)
        self.setAccessibleName("Done")

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        palette = pal()
        s = float(self.width())
        good = palette["success"]
        for i, alpha in enumerate((0.06, 0.1, 0.16)):
            inset = 1.0 + i * 4.0
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(color(good, alpha))
            p.drawEllipse(QRectF(inset, inset, s - 2 * inset, s - 2 * inset))
        p.setBrush(color(good))
        p.drawEllipse(QRectF(s * 0.2, s * 0.2, s * 0.6, s * 0.6))
        pen = QPen(color(palette["bg"]), s * 0.06)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.drawPolyline(
            QPolygonF([QPointF(s * 0.35, s * 0.51), QPointF(s * 0.46, s * 0.62), QPointF(s * 0.66, s * 0.4)])
        )


class Card(QFrame):
    """A rounded surface for grouping a few controls."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setProperty("onboardingCard", True)
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(16, 12, 16, 12)
        self.body.setSpacing(8)


class Chip(QLabel):
    """A small pill label: 'ok' (green), 'warn' (amber) or 'accent'."""

    def __init__(self, text: str, kind: str = "accent", parent=None):
        super().__init__(text, parent)
        self.setProperty("onboardingChip", kind)


def feature_row(title: str, detail: str, mark: str = "\u2713", icon_name: str = "") -> QWidget:
    """A tick or bullet badge (or an icon in its place), a bold line and a muted line under it."""
    row = QWidget()
    lay = QHBoxLayout(row)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(12)
    badge = QLabel(mark)
    badge.setProperty("onboardingBadge", True)
    badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
    badge.setFixedSize(26, 26)
    if icon_name:
        from ui.toolkit import icons
        from ui.toolkit.kit_base import pal

        badge.setText("")
        badge.setPixmap(icons.pixmap(icon_name, pal()["on_secondary_container"], 16, 2))
    lay.addWidget(badge, 0, Qt.AlignmentFlag.AlignTop)
    col = QVBoxLayout()
    col.setSpacing(1)
    head = QLabel(title)
    head.setProperty("role", "title")
    head.setWordWrap(True)
    col.addWidget(head)
    if detail:
        sub = QLabel(detail)
        sub.setProperty("role", "muted")
        sub.setWordWrap(True)
        col.addWidget(sub)
    lay.addLayout(col, 1)
    return row


def onboarding_qss(t: dict) -> str:
    """Style rules for the pieces above; appended to the dialog's own sheet."""
    return f"""
    QFrame[onboardingCard="true"] {{
        background: {t["surface"]};
        border: 1px solid {t["border"]};
        border-radius: {RADIUS["lg"]}px;
    }}
    QLabel[onboardingBadge="true"] {{
        background: {t["secondary_container"]};
        color: {t["on_secondary_container"]};
        border-radius: {QSS_PILL["badge"]}px;
        font-weight: 700;
    }}
    QLabel[onboardingChip="accent"] {{
        background: {t["secondary_container"]};
        color: {t["on_secondary_container"]};
        border-radius: {QSS_PILL["label"]}px;
        padding: 2px 10px;
        font-weight: 600;
    }}
    QLabel[onboardingChip="ok"] {{
        background: {t["surface"]};
        color: {t["success"]};
        border: 1px solid {t["success"]};
        border-radius: {QSS_PILL["label"]}px;
        padding: 2px 10px;
    }}
    QLabel[onboardingChip="warn"] {{
        background: {t["surface"]};
        color: {t["warning"]};
        border: 1px solid {t["warning"]};
        border-radius: {QSS_PILL["label"]}px;
        padding: 2px 10px;
    }}
    QLabel[role="hero"] {{
        font-size: 19pt;
        font-weight: 800;
    }}
    """
