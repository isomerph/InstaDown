"""A slim banner under the top bar that says a newer version is ready, with What's new and Update now.

It appears after a background check finds a release, stays until dismissed (for this run) and never opens a
window by itself."""

from PySide6.QtCore import QRectF, Signal
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget

from core.base import tr
from ui.toolkit.kit_base import color, pal, rounded, theme_signal


class UpdateBanner(QWidget):
    whatsNew = Signal()
    updateNow = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("updateBanner")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(18, 8, 10, 8)
        lay.setSpacing(10)
        self.label = QLabel("")
        self.label.setObjectName("updateBannerText")
        lay.addWidget(self.label, 1)
        self.notes_btn = QPushButton(tr("What's new", "MainWindow"))
        self.notes_btn.setObjectName("updateBannerNotes")
        self.notes_btn.setProperty("variant", "text")
        self.notes_btn.clicked.connect(self.whatsNew)
        self.install_btn = QPushButton(tr("Update now", "MainWindow"))
        self.install_btn.setObjectName("updateBannerInstall")
        self.install_btn.setProperty("variant", "accent")
        self.install_btn.clicked.connect(self.updateNow)
        self.close_btn = QPushButton("✕")
        self.close_btn.setObjectName("updateBannerClose")
        self.close_btn.setProperty("variant", "text")
        self.close_btn.setAccessibleName(tr("Dismiss", "MainWindow"))
        self.close_btn.setFixedWidth(34)
        self.close_btn.clicked.connect(self.hide)
        for button in (self.notes_btn, self.install_btn, self.close_btn):
            lay.addWidget(button)
        theme_signal().connect(self.update)
        self.hide()

    def offer(self, version: str, can_install: bool) -> None:
        text = tr("Version {version} is ready.", "MainWindow").format(version=version)
        self.label.setText(text)
        self.setAccessibleName(text)
        self.install_btn.setVisible(can_install)
        self.show()

    def paintEvent(self, _event) -> None:  # noqa: N802
        palette = pal()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        shape = rounded(QRectF(self.rect()).adjusted(10, 4, -10, -4), 18)
        p.fillPath(shape, color(palette["primary_container"]))
        p.end()
