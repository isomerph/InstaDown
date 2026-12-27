"""U16: the status bar's quick controls for parallel downloads and the speed limit."""

import unittest

from PySide6.QtWidgets import QApplication

import _testkit  # noqa: F401
from core.base import SynchronousScheduler
from core.downloads.queue_manager import QueueManager
from core.quick_limits import quick_limits_text
from ui.queue_view.lists_queue import QueueWidget
from ui.queue_view.quick_limits import QuickLimitsButton

app = QApplication.instance() or QApplication([])


class TextTests(unittest.TestCase):
    def test_text_and_limit_mark(self):
        self.assertEqual(quick_limits_text(2, "Unlimited"), ("2 at a time \u00b7 no speed limit", False))
        self.assertEqual(quick_limits_text(3, "2 MB/s"), ("3 at a time \u00b7 limit 2 MB/s", True))
        self.assertEqual(quick_limits_text(1, "Custom", "1.5M"), ("1 at a time \u00b7 limit 1.5M", True))
        self.assertEqual(quick_limits_text(1, "Custom", ""), ("1 at a time \u00b7 no speed limit", False))


class ButtonTests(unittest.TestCase):
    def make(self):
        queue = QueueWidget(QueueManager(scheduler=SynchronousScheduler()), lambda: False)
        button = QuickLimitsButton(queue)
        self.addCleanup(queue.deleteLater)
        self.addCleanup(button.deleteLater)
        return queue, button

    def test_follows_the_queue_controls_and_marks_an_active_limit(self):
        queue, button = self.make()
        queue.concurrency_spin.setValue(4)
        self.assertIn("4 at a time", button.text())
        self.assertFalse(button.property("limitActive"))
        queue.speed_limit_combo.setCurrentText("5 MB/s")
        self.assertIn("limit 5 MB/s", button.text())
        self.assertTrue(button.property("limitActive"))
        self.assertIn("A speed limit is on.", button.toolTip())

    def test_menu_changes_the_same_controls(self):
        queue, button = self.make()
        button._fill_menu()
        parallel = next(a for a in button._menu.actions() if a.menu() and a.text() == "Parallel downloads")
        next(a for a in parallel.menu().actions() if a.text() == "5").trigger()
        self.assertEqual(queue.concurrency_spin.value(), 5)
        self.assertEqual(queue.manager.max_concurrent, 5)
        speed = next(a for a in button._menu.actions() if a.menu() and a.text() == "Speed limit")
        self.assertNotIn("Custom", [a.text() for a in speed.menu().actions()])
        next(a for a in speed.menu().actions() if a.text() == "1 MB/s").trigger()
        self.assertEqual(queue.speed_limit_combo.currentText(), "1 MB/s")
        next(a for a in speed.menu().actions() if a.text() == "Unlimited").trigger()
        self.assertFalse(button.property("limitActive"))


if __name__ == "__main__":
    unittest.main()
