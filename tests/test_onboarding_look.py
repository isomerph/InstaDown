import unittest

from PySide6.QtWidgets import QApplication

import _testkit  # noqa: F401

_app = QApplication.instance() or QApplication([])


class OnboardingLookTests(unittest.TestCase):
    def test_step_bar_follows_the_pages(self):
        from ui.dialogs.onboarding import FirstRunWizard

        w = FirstRunWizard()
        self.addCleanup(w.deleteLater)
        self.assertEqual(w.step_bar.step(), 0)
        w.accept_check.setChecked(True)
        w._go_next()
        self.assertEqual(w.step_bar.step(), 1)
        w._go_back()
        self.assertEqual(w.step_bar.step(), 0)

    def test_notes_split_into_items(self):
        from ui.dialogs.onboarding import WhatsNewDialog, parse_notes

        lead, items = parse_notes("What's new:\n  \u2022 One\n  \u2022 Two\n    wrapped\n- Three\n")
        self.assertEqual(lead, "What's new:")
        self.assertEqual(items, ["One", "Two wrapped", "Three"])
        d = WhatsNewDialog("0.2", "- A\n- B")
        self.addCleanup(d.deleteLater)
        self.assertEqual(d.note_count, 2)


if __name__ == "__main__":
    unittest.main()
