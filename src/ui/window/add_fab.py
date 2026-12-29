"""The floating Add button of "Lively motion": a round button that grows into a small "New download" panel.

It is a shortcut to the normal link box: Add puts the links into the Download page's URL box (the same path as
"Paste link"), so there is no second download route to keep in step. Hidden unless Lively motion is on."""

import math

from PySide6.QtCore import QEvent, QObject, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QGraphicsOpacityEffect, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

from core.base import tr
from ui.toolkit import icons, motion
from ui.toolkit.kit_base import color, pal, rounded

CLOSED = 64
PANEL_W, PANEL_H = 400, 196
MARGIN = 24


def fab_size(t: float) -> tuple[int, int]:
    """Size at openness `t` (0 closed, 1 open; a spring may overshoot a little)."""
    return round(CLOSED + t * (PANEL_W - CLOSED)), round(CLOSED + t * (PANEL_H - CLOSED))


class AddFab(QWidget):
    def __init__(self, window: QWidget):
        super().__init__(window)
        self._window = window
        self._open = False
        self._spring = motion.Spring(self, 0.0, self._moved)
        self.setAccessibleName(tr("Add a download", "MainWindow"))
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        self._panel = QWidget(self)
        self._panel.setGeometry(0, 0, PANEL_W, PANEL_H)
        self._fade = QGraphicsOpacityEffect(self._panel)
        self._panel.setGraphicsEffect(self._fade)
        lay = QVBoxLayout(self._panel)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(12)
        title = QLabel(tr("New download", "MainWindow"))
        title.setProperty("role", "title")
        lay.addWidget(title)
        self.edit = QLineEdit()
        self.edit.setPlaceholderText(tr("Paste a link", "MainWindow"))
        self.edit.setAccessibleName(tr("Link to download", "MainWindow"))
        self.edit.returnPressed.connect(self.submit)
        lay.addWidget(self.edit)
        row = QHBoxLayout()
        row.addStretch(1)
        self.close_btn = QPushButton(tr("Close", "MainWindow"))
        self.close_btn.setProperty("variant", "tonal")
        self.close_btn.clicked.connect(self.close_panel)
        self.add_btn = QPushButton(tr("Add", "MainWindow"))
        self.add_btn.setProperty("variant", "accent")
        self.add_btn.clicked.connect(self.submit)
        row.addWidget(self.close_btn)
        row.addWidget(self.add_btn)
        lay.addLayout(row)
        self._panel.hide()

        window.installEventFilter(self)
        self.sync()

    # -- state -----------------------------------------------------------------------------------------------

    def is_open(self) -> bool:
        return self._open

    def open_panel(self) -> None:
        self._open = True
        self.sync()
        self._spring.to(1.0)
        self.edit.setFocus()

    def close_panel(self) -> None:
        self._open = False
        self.edit.clear()
        self._spring.to(0.0)

    def toggle(self) -> None:
        self.close_panel() if self._open else self.open_panel()

    def sync(self) -> None:
        """Show only while Lively motion is on."""
        on = motion.lively()
        if not on and self._open:
            self._open = False
            self._spring.jump(0.0)
        self.setVisible(on)
        self._place()

    def submit(self) -> None:
        text = self.edit.text().strip()
        if not text:
            return
        window = self._window
        accepted = [u for u in window._extract_url_candidates(text) if window._url_allowed(u)]
        if not accepted:
            window._toast(tr("No links found.", "MainWindow"), "info")
            return
        for url in accepted:
            window._insert_url_line(url)
        window._show_page("download")
        self.close_panel()
        window._toast(tr("Added {count} link(s).", "MainWindow").format(count=len(accepted)), "success")

    # -- geometry and painting -------------------------------------------------------------------------------------

    def _t(self) -> float:
        return max(0.0, self._spring.value)

    def _moved(self) -> None:
        t = self._t()
        self._panel.setVisible(t > 0.5)
        self._fade.setOpacity(max(0.0, min(1.0, (t - 0.5) * 2)))
        self._place()
        self.update()

    def _place(self) -> None:
        w, h = fab_size(self._t())
        parent = self._window.rect()
        self.setGeometry(QRect(parent.right() - MARGIN - w + 1, parent.bottom() - MARGIN - h + 1 - 24, w, h))
        self._panel.move(self.width() - PANEL_W, self.height() - PANEL_H)
        self.raise_()

    def eventFilter(self, obj: QObject, event) -> bool:  # noqa: N802
        if obj is self._window and event.type() in (QEvent.Type.Resize, QEvent.Type.Show):
            self._place()
        return False

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if not self._open and event.button() == Qt.MouseButton.LeftButton:
            self.open_panel()
        else:
            super().mousePressEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape and self._open:
            self.close_panel()
        else:
            super().keyPressEvent(event)

    def paintEvent(self, _event) -> None:  # noqa: N802
        t = self._t()
        palette = pal()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(3, 3, -3, -3)
        radius = max(14.0, min(rect.height() / 2, 22 + min(t, 1.2) * 16))
        for grow, alpha in ((6, 0.05), (3, 0.08)):  # a soft shadow
            shadow = QColor(Qt.GlobalColor.black)
            shadow.setAlphaF(alpha)
            p.fillPath(rounded(rect.adjusted(-grow, -grow + 3, grow, grow + 3), radius + grow), shadow)
        closed = color(palette["accent"])
        opened = color(
            palette["surface_container_high"] if "surface_container_high" in palette else palette["container"]
        )
        mix = max(0.0, min(1.0, t * 1.4))
        fill = QColor(
            round(closed.red() + (opened.red() - closed.red()) * mix),
            round(closed.green() + (opened.green() - closed.green()) * mix),
            round(closed.blue() + (opened.blue() - closed.blue()) * mix),
        )
        p.fillPath(rounded(rect, radius), fill)
        if t < 0.5:  # the plus turns as the button grows
            pix = icons.pixmap("plus", palette["accent_fg"], 30, 2)
            p.translate(rect.center())
            p.rotate(math.degrees(t * math.pi))
            p.drawPixmap(-15, -15, pix)
        p.end()


__all__ = ["AddFab", "fab_size"]
