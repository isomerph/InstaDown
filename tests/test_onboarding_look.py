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

    def test_every_release_note_has_an_icon_and_a_working_setting_link(self):
        from ui.dialogs.onboarding import (
            _WHATS_NEW_NOTES,
            DEFAULT_NOTE_ICON,
            WhatsNewDialog,
            note_icon,
            parse_notes,
            setting_category,
            split_setting_link,
        )
        from ui.toolkit import icons

        self.assertEqual(note_icon("RSS feeds can follow videos"), "rss")
        self.assertEqual(note_icon("Something unrelated"), DEFAULT_NOTE_ICON)
        self.assertEqual(
            split_setting_link("Cleanup [setting: auto_clean_stale_partials]"), ("Cleanup", "auto_clean_stale_partials")
        )
        self.assertEqual(split_setting_link("Plain note"), ("Plain note", ""))
        for version, notes in _WHATS_NEW_NOTES.items():
            _lead, items = parse_notes(notes)
            self.assertTrue(items, version)
            for raw in items:
                text, key = split_setting_link(raw)
                self.assertTrue(icons.has_symbol(note_icon(text)), (version, text))
                self.assertNotIn("[setting", text)
                if key:
                    self.assertTrue(setting_category(key), (version, key))
        d = WhatsNewDialog("0.2", "- Tidy up [setting: auto_clean_stale_partials]\n- Plain")
        self.addCleanup(d.deleteLater)
        seen = []
        d.setting_requested.connect(seen.append)
        d.findChild(
            type(d.findChildren(__import__("PySide6.QtWidgets", fromlist=["QPushButton"]).QPushButton)[0]),
            "whatsNewSettingLink",
        ).click()
        self.assertEqual(seen, ["auto_clean_stale_partials"])
        self.assertEqual(d.chosen_setting, "auto_clean_stale_partials")

    def test_link_info_header_is_a_file_card_with_fact_chips(self):
        from ui.dialogs.link_info_dialog import LinkInfoDialog

        result = {
            "info": {"title": "Demo", "duration": 754, "uploader": "Channel", "view_count": 1200},
            "website": "Example",
            "video_id": "abc",
            "formats": [{"format_id": "18", "ext": "mp4", "vcodec": "avc1", "acodec": "mp4a", "height": 360}],
        }
        d = LinkInfoDialog("https://example.com/v", result)
        self.addCleanup(d.deleteLater)
        texts = [c.text() for c in d.fact_chips]
        self.assertIn("12:34", texts)
        self.assertIn("Channel", texts)
        self.assertIn("1 format", texts)
        self.assertIsNotNone(d.findChild(type(d), "linkInfoCard") or d.findChild(object, "linkInfoCard"))
        empty = LinkInfoDialog("https://example.com/x", {})
        self.addCleanup(empty.deleteLater)
        self.assertEqual(empty.fact_chips, [])


if __name__ == "__main__":
    unittest.main()
