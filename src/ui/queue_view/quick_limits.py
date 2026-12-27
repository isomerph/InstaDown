"""Status-bar quick controls for the queue: parallel downloads and the speed limit, with a mark while a limit is on
(U16). They drive the same two controls as the Queue settings popover, so there is one source of truth."""

from __future__ import annotations

from PySide6.QtWidgets import QMenu, QToolButton

from core.base import MAX_CONCURRENT_DOWNLOADS_CAP, SPEED_LIMIT_OPTIONS, tr
from core.quick_limits import quick_limits_text


class QuickLimitsButton(QToolButton):
    def __init__(self, queue_widget, parent=None):
        super().__init__(parent)
        self._queue = queue_widget
        self.setAutoRaise(True)
        self.setPopupMode(QToolButton.InstantPopup)
        self.setAccessibleName(tr("Quick queue limits", "MainWindow"))
        self._menu = QMenu(self)
        self.setMenu(self._menu)
        self._menu.aboutToShow.connect(self._fill_menu)
        queue_widget.concurrency_spin.valueChanged.connect(self.refresh)
        queue_widget.speed_limit_combo.currentTextChanged.connect(self.refresh)
        queue_widget.custom_speed_edit.textChanged.connect(self.refresh)
        self.refresh()

    def refresh(self, *_args) -> None:
        q = self._queue
        text, limited = quick_limits_text(
            q.concurrency_spin.value(), q.speed_limit_combo.currentText(), q.custom_speed_edit.text()
        )
        self.setText(("\u23f1 " if limited else "") + text)
        self.setProperty("limitActive", limited)
        self.style().unpolish(self)
        self.style().polish(self)
        self.setToolTip(
            tr("Click to change how many downloads run at once and the speed limit.", "MainWindow")
            + ("\n" + tr("A speed limit is on.", "MainWindow") if limited else "")
        )

    def _fill_menu(self) -> None:
        q = self._queue
        menu = self._menu
        menu.clear()
        parallel = menu.addMenu(tr("Parallel downloads", "MainWindow"))
        for n in range(1, min(8, MAX_CONCURRENT_DOWNLOADS_CAP) + 1):
            act = parallel.addAction(str(n))
            act.setCheckable(True)
            act.setChecked(n == q.concurrency_spin.value())
            act.triggered.connect(lambda _c=False, v=n: q.concurrency_spin.setValue(v))
        speed = menu.addMenu(tr("Speed limit", "MainWindow"))
        for option in SPEED_LIMIT_OPTIONS:
            if option == "Custom":
                continue
            act = speed.addAction(option)
            act.setCheckable(True)
            act.setChecked(option == q.speed_limit_combo.currentText())
            act.triggered.connect(lambda _c=False, o=option: q.speed_limit_combo.setCurrentText(o))
        menu.addSeparator()
        menu.addAction(tr("More queue settings...", "MainWindow"), q._show_settings_popover)
