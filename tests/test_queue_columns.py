"""U5: the queue table's column chooser keeps its layout and survives bad saved text."""

import unittest

from PySide6.QtWidgets import QApplication

import _testkit  # noqa: F401
from core import queue_columns as C
from core.base import SynchronousScheduler, validate_settings
from core.downloads.queue_manager import QueueManager
from ui.queue_view.lists_queue import QueueWidget

app = QApplication.instance() or QApplication([])


class StateTests(unittest.TestCase):
    def test_default_and_damaged_text_give_the_default(self):
        for text in ("", None, "not json", "[1]", "{}", "x" * 5000, '{"order": [0, 0, 1]}'):
            self.assertEqual(C.parse_state(text, 7), C.default_state(7))

    def test_the_title_column_cannot_be_hidden_and_junk_is_dropped(self):
        state = C.parse_state('{"hidden":[0,3,99,"x",true],"widths":{"0":320,"9":50,"1":5,"2":"x"}}', 7)
        self.assertEqual(state["hidden"], [3])
        self.assertEqual(state["widths"], {"0": 320})

    def test_round_trip_and_default_is_empty(self):
        state = {"hidden": [2], "order": [0, 1, 3, 2, 4, 5, 6], "widths": {"1": 100}}
        text = C.dump_state(state, 7)
        self.assertEqual(C.parse_state(text, 7), state)
        self.assertEqual(C.dump_state(C.default_state(7), 7), "")

    def test_setting_is_checked(self):
        self.assertEqual(validate_settings({})["queue_columns"], "")
        self.assertEqual(len(validate_settings({"queue_columns": "x" * 5000})["queue_columns"]), 1200)


class WidgetTests(unittest.TestCase):
    def make(self):
        widget = QueueWidget(QueueManager(scheduler=SynchronousScheduler()), lambda: False)
        self.addCleanup(widget.deleteLater)
        return widget

    def test_saved_layout_is_applied_and_read_back(self):
        widget = self.make()
        widget.apply_columns_state('{"hidden":[2,5],"order":[0,1,3,2,4,5,6],"widths":{"1":150}}')
        self.assertTrue(widget.tree.isColumnHidden(2) and widget.tree.isColumnHidden(5))
        self.assertFalse(widget.tree.isColumnHidden(0))
        state = widget.columns_state()
        self.assertEqual(state["hidden"], [2, 5])
        self.assertEqual(state["order"], [0, 1, 3, 2, 4, 5, 6])
        self.assertEqual(state["widths"]["1"], 150)

    def test_hiding_a_column_announces_the_new_text(self):
        widget = self.make()
        seen = []
        widget.columns_changed.connect(seen.append)
        widget._set_column_visible(4, False)
        self.assertEqual(len(seen), 1)
        self.assertEqual(C.parse_state(seen[0], 7)["hidden"], [4])

    def test_reset_brings_everything_back(self):
        widget = self.make()
        widget.apply_columns_state('{"hidden":[2,5],"order":[6,5,4,3,2,1,0]}')
        seen = []
        widget.columns_changed.connect(seen.append)
        widget.reset_columns()
        self.assertEqual(widget.columns_state()["hidden"], [])
        self.assertEqual(widget.columns_state()["order"], list(range(7)))
        self.assertEqual(seen[-1], "")

    def test_damaged_text_does_not_break_the_table(self):
        widget = self.make()
        widget.apply_columns_state("{broken")
        self.assertEqual(widget.columns_state()["hidden"], [])


if __name__ == "__main__":
    unittest.main()
