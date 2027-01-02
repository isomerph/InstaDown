"""The queue table's column chooser: show, hide, reorder and resize columns, remembered between runs (U5)."""

from __future__ import annotations

from PySide6.QtCore import QPoint, QTimer, Signal
from PySide6.QtWidgets import QMenu

from core.base import tr
from core.queue_columns import dump_state, parse_state


class QueueColumnsMixin:
    """Methods for QueueWidget; ``self.tree`` is the table and ``columns_changed`` carries the saved text."""

    columns_changed = Signal(str)

    def _setup_column_chooser(self) -> None:
        header = self.tree.header()
        header.setSectionsMovable(True)
        header.setContextMenuPolicy(header.contextMenuPolicy().CustomContextMenu)
        header.customContextMenuRequested.connect(self._show_column_menu)
        self._columns_ready = False
        self._columns_timer = QTimer(self)
        self._columns_timer.setSingleShot(True)
        self._columns_timer.setInterval(400)
        self._columns_timer.timeout.connect(self._emit_columns)
        header.sectionMoved.connect(lambda *_a: self._columns_changed_by_user())
        header.sectionResized.connect(lambda *_a: self._columns_changed_by_user())
        self._columns_ready = True

    def columns_state(self) -> dict:
        header = self.tree.header()
        count = self.tree.columnCount()
        return {
            "hidden": [c for c in range(count) if self.tree.isColumnHidden(c)],
            "order": [header.logicalIndex(v) for v in range(count)],
            "widths": {str(c): header.sectionSize(c) for c in range(count) if not self.tree.isColumnHidden(c)},
        }

    def apply_columns_state(self, text) -> None:
        """Show the layout saved as `text` (an empty or damaged text gives the default layout)."""
        header = self.tree.header()
        count = self.tree.columnCount()
        state = parse_state(text, count)
        self._columns_ready = False
        try:
            for visual, logical in enumerate(state["order"]):
                header.moveSection(header.visualIndex(logical), visual)
            for column in range(count):
                self.tree.setColumnHidden(column, column in state["hidden"])
            for key, width in state["widths"].items():
                self.tree.setColumnWidth(int(key), width)
        finally:
            self._columns_ready = True

    def _columns_changed_by_user(self) -> None:
        if getattr(self, "_columns_ready", False):
            self._columns_timer.start()

    def _emit_columns(self) -> None:
        self.columns_changed.emit(dump_state(self.columns_state(), self.tree.columnCount()))

    def _show_column_menu(self, pos: QPoint) -> None:
        menu = QMenu(self)
        for column in range(self.tree.columnCount()):
            label = self.tree.headerItem().text(column)
            action = menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(not self.tree.isColumnHidden(column))
            action.setEnabled(column != 0)  # the title always stays
            action.toggled.connect(lambda on, c=column: self._set_column_visible(c, on))  # noqa: B008
        menu.addSeparator()
        menu.addAction(tr("Reset columns", "QueueWidget"), self.reset_columns)
        menu.exec(self.tree.header().mapToGlobal(pos))

    def _set_column_visible(self, column: int, visible: bool) -> None:
        self.tree.setColumnHidden(column, not visible)
        self._emit_columns()

    def reset_columns(self) -> None:
        self.apply_columns_state("")
        self._columns_ready = False  # the widths below are not a user change
        self.tree.setColumnWidth(0, 320)
        self.tree.setColumnWidth(4, 130)
        self._columns_ready = True
        self._columns_timer.stop()
        self.columns_changed.emit("")  # the default layout is saved as nothing
