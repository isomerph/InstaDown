"""A slim banner under the top bar that says a newer version is ready, with What's new and Update now.

It appears after a background check finds a release, stays until dismissed (for this run) and never opens a
window by itself."""

from PySide6.QtCore import QRectF, Signal
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QHBoxLayout, QLabel, QProgressBar, QPushButton, QWidget

from core.base import tr
from core.theme.design_tokens import RADIUS
from ui.toolkit.kit_base import color, pal, rounded, theme_signal


class UpdateBanner(QWidget):
    whatsNew = Signal()
    updateNow = Signal()
    restartNow = Signal()
    progressChanged = Signal(int)  # 0-100, or -1 while the size is unknown; safe to emit from a worker thread

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("updateBanner")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 8, 8, 8)
        lay.setSpacing(8)
        self.label = QLabel("")
        self.label.setObjectName("updateBannerText")
        lay.addWidget(self.label, 1)
        self.bar = QProgressBar()
        self.bar.setObjectName("updateBannerProgress")
        self.bar.setTextVisible(False)
        self.bar.setFixedSize(160, 8)
        self.bar.hide()
        lay.addWidget(self.bar)
        self.progressChanged.connect(self.set_progress)
        self.notes_btn = QPushButton(tr("What's new", "MainWindow"))
        self.notes_btn.setObjectName("updateBannerNotes")
        self.notes_btn.setProperty("variant", "text")
        self.notes_btn.clicked.connect(self.whatsNew)
        self.install_btn = QPushButton(tr("Update now", "MainWindow"))
        self.install_btn.setObjectName("updateBannerInstall")
        self.install_btn.setProperty("variant", "accent")
        self.install_btn.clicked.connect(self.updateNow)
        self.restart_btn = QPushButton(tr("Restart now", "MainWindow"))
        self.restart_btn.setObjectName("updateBannerRestart")
        self.restart_btn.setProperty("variant", "accent")
        self.restart_btn.clicked.connect(self.restartNow)
        self.restart_btn.hide()
        lay.addWidget(self.restart_btn)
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

    def _say(self, text: str) -> None:
        self.label.setText(text)
        self.setAccessibleName(text)

    def offer(self, version: str, can_install: bool) -> None:
        self._version = version
        self._say(tr("Version {version} is ready.", "MainWindow").format(version=version))
        self.bar.hide()
        self.restart_btn.hide()
        self.notes_btn.show()
        self.install_btn.setText(tr("Update now", "MainWindow"))
        self.install_btn.setVisible(can_install)
        self.close_btn.show()
        self.show()

    def show_progress(self) -> None:
        """Downloading and installing: a bar replaces the buttons, so the app stays usable meanwhile."""
        self._say(tr("Downloading the update...", "MainWindow"))
        self.install_btn.hide()
        self.notes_btn.hide()
        self.restart_btn.hide()
        self.close_btn.hide()
        self.bar.setRange(0, 0)  # busy until the first size arrives
        self.bar.show()
        self.show()

    def set_progress(self, percent: int) -> None:
        if percent < 0:
            self.bar.setRange(0, 0)
            return
        self.bar.setRange(0, 100)
        self.bar.setValue(min(100, percent))

    def show_installed(self) -> None:
        self._say(tr("The update is installed. Restart to finish.", "MainWindow"))
        self.bar.hide()
        self.restart_btn.show()
        self.close_btn.show()

    def show_failed(self, message: str) -> None:
        """The old version stays in place; offer a retry."""
        self._say(tr("The update failed: {message}", "MainWindow").format(message=message))
        self.bar.hide()
        self.install_btn.setText(tr("Try again", "MainWindow"))
        self.install_btn.show()
        self.close_btn.show()

    def paintEvent(self, _event) -> None:  # noqa: N802
        palette = pal()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        shape = rounded(QRectF(self.rect()).adjusted(8, 4, -8, -4), RADIUS["lg"])
        p.fillPath(shape, color(palette["primary_container"]))
        p.end()
