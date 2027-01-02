"""Pick a folder on a cloud remote: a list of the folders inside the current one, read with rclone."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
)

from core.base import tr
from core.system import rclone


class CloudFolderDialog(QDialog):
    """Starts at ``remote:folder``. Double-click a folder to go in, "Up" to go out, "Use this folder" to choose.

    ``lister(destination)`` returns the folder names (it may raise ``RcloneError``); ``runner`` runs it off the GUI
    thread and calls ``on_done(names)`` or ``on_error(text)`` (both are injectable so tests run it at once)."""

    def __init__(self, destination: str, lister: Callable | None = None, runner: Callable | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Choose a cloud folder", "MainWindow"))
        self.setMinimumSize(420, 420)
        self._lister = lister or rclone.list_folders
        if runner is None:
            from ui.system.tools import run_in_background

            runner = run_in_background
        self._runner = runner
        remote, _, folder = (destination or "").partition(":")
        self._remote = remote
        self._parts = [p for p in folder.replace("\\", "/").split("/") if p]
        self._generation = 0

        layout = QVBoxLayout(self)
        self.path_label = QLabel()
        self.path_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.path_label.setAccessibleName(tr("Current cloud folder", "MainWindow"))
        layout.addWidget(self.path_label)
        self.list = QListWidget()
        self.list.setAccessibleName(tr("Folders", "MainWindow"))
        self.list.itemActivated.connect(self._enter)
        layout.addWidget(self.list, 1)
        self.message = QLabel()
        self.message.setWordWrap(True)
        self.message.setProperty("role", "muted")
        layout.addWidget(self.message)
        row = QHBoxLayout()
        self.up_btn = QPushButton(tr("Up", "MainWindow"))
        self.up_btn.clicked.connect(self.go_up)
        row.addWidget(self.up_btn)
        row.addStretch(1)
        layout.addLayout(row)
        buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.use_btn = buttons.addButton(tr("Use this folder", "MainWindow"), QDialogButtonBox.AcceptRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._load()

    # -- state ------------------------------------------------------------------------------------------------

    def chosen(self) -> str:
        """The destination as ``remote:folder/sub`` (``remote:`` for the top)."""
        return f"{self._remote}:" + "/".join(self._parts)

    def go_up(self) -> None:
        if self._parts:
            self._parts.pop()
            self._load()

    def _enter(self, item: QListWidgetItem) -> None:
        name = item.data(Qt.UserRole)
        if name:
            self._parts.append(name)
            self._load()

    def _load(self) -> None:
        self._generation += 1
        generation = self._generation
        self.path_label.setText(self.chosen())
        self.up_btn.setEnabled(bool(self._parts))
        self.list.clear()
        self.message.setText(tr("Reading the folders...", "MainWindow"))
        where = self.chosen()

        def done(names: list) -> None:
            if generation != self._generation:
                return  # the user has already moved on
            self.list.clear()
            for name in names:
                item = QListWidgetItem(name)
                item.setData(Qt.UserRole, name)
                self.list.addItem(item)
            self.message.setText("" if names else tr("No folders in here.", "MainWindow"))

        def failed(text: str) -> None:
            if generation == self._generation:
                self.message.setText(text)

        self._runner(lambda: self._lister(where), on_done=done, on_error=failed)
