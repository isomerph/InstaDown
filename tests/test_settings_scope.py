"""U11: every setting says where it takes effect, on its Settings page and in docs/SETTINGS_SCOPES.md."""

import sys
import unittest
from pathlib import Path
from unittest import mock

from PySide6.QtWidgets import QApplication, QLabel, QScrollArea, QVBoxLayout, QWidget

import _testkit  # noqa: F401
from core import settings_scope as S
from core.base import validate_settings
from ui.window.controllers.links import LinksController
from ui.window.settings_nav import CATEGORY_KEYS

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import make_settings_scopes  # noqa: E402

app = QApplication.instance() or QApplication([])


class ScopeTests(unittest.TestCase):
    def test_every_listed_setting_is_a_real_setting_with_a_scope(self):
        known = set(validate_settings({}))
        for category, keys in CATEGORY_KEYS.items():
            for key in keys:
                self.assertIn(key, known, f"{category}: {key} is not a setting")
                self.assertIn(S.scope_of(key, category), S.SCOPE_NAMES)

    def test_examples(self):
        self.assertEqual(S.scope_of("preferred_quality", "Downloads"), S.DOWNLOAD)
        self.assertEqual(S.scope_of("proxy", "Network"), S.DOWNLOAD)
        self.assertEqual(S.scope_of("max_concurrent_downloads", "Downloads"), S.QUEUE)
        self.assertEqual(S.scope_of("speed_limit", "Downloads"), S.QUEUE)
        self.assertEqual(S.scope_of("completion_action", "Automation"), S.QUEUE)
        self.assertEqual(S.scope_of("theme_preset", "Appearance"), S.APP)
        self.assertEqual(S.scope_of("api_port", "Automation"), S.APP)

    def test_category_scopes_keep_a_fixed_order(self):
        self.assertEqual(S.category_scopes(["speed_limit", "proxy"], "Downloads"), [S.DOWNLOAD, S.QUEUE])
        self.assertEqual(S.category_scopes(CATEGORY_KEYS["Appearance"], "Appearance"), [S.APP])

    def test_the_document_is_current(self):
        self.assertEqual(make_settings_scopes.main(["--check"]), 0)


class PageNoteTests(unittest.TestCase):
    def page(self):
        scroll = QScrollArea()
        inner = QWidget()
        QVBoxLayout(inner).addWidget(QLabel("content"))
        scroll.setWidget(inner)
        self.addCleanup(scroll.deleteLater)
        return scroll

    def test_a_page_gets_one_note_at_the_top_naming_its_scopes(self):
        page = self.page()
        LinksController(mock.MagicMock())._add_scope_note(page, "Downloads")
        first = page.widget().layout().itemAt(0).widget()
        self.assertEqual(first.objectName(), "settingsPageScope")
        self.assertIn("Per download", first.text())
        self.assertIn("Whole queue", first.text())
        self.assertNotIn("Whole app", first.text())
        self.assertIn("Copied into each download", first.toolTip())

    def test_appearance_is_app_wide_only(self):
        page = self.page()
        LinksController(mock.MagicMock())._add_scope_note(page, "Appearance")
        text = page.widget().layout().itemAt(0).widget().text()
        self.assertIn("Whole app", text)
        self.assertNotIn("Per download", text)

    def test_an_unknown_page_is_left_alone(self):
        page = self.page()
        LinksController(mock.MagicMock())._add_scope_note(page, "Nonsense")
        self.assertEqual(page.widget().layout().count(), 1)


if __name__ == "__main__":
    unittest.main()
