"""E5: the main window takes its settings services as an argument, and falls back to the real ones."""

import unittest
from unittest.mock import patch

import _testkit  # noqa: F401
from ui.window.services import WindowServices


class ServicesTests(unittest.TestCase):
    def test_quiet_fakes_touch_nothing(self):
        s = WindowServices.quiet({"a": 1})
        self.assertEqual(s.load(), {"a": 1})
        self.assertTrue(s.save({"b": 2}))
        self.assertIsNone(s.backup())

    def test_given_functions_are_used(self):
        seen = []
        s = WindowServices(lambda: {"x": 1}, lambda d: seen.append(d) or True, lambda: seen.append("b"))
        self.assertEqual(s.load(), {"x": 1})
        s.save({"y": 2})
        s.backup()
        self.assertEqual(seen, [{"y": 2}, "b"])

    def test_a_failed_save_is_reported_as_false(self):
        self.assertFalse(WindowServices(None, lambda d: False, None).save({}))

    def test_without_arguments_the_real_functions_are_used_when_called(self):
        with patch("core.base.load_settings", return_value={"real": 1}) as load:
            self.assertEqual(WindowServices().load(), {"real": 1})
        load.assert_called_once()
        with patch("core.utils.free_disk_bytes", return_value=7):
            self.assertEqual(WindowServices().free_bytes("x"), 7)
        self.assertGreater(WindowServices().url_file_limit(), 1024)

    def test_other_fakes_are_called_with_the_arguments(self):
        calls = []
        s = WindowServices(
            confirm=lambda *a: calls.append(a) or True,
            free_disk_bytes=lambda f: 5,
            run_palette=lambda *a, **k: calls.append(("p", a)),
            advanced_dialog=lambda *a, **k: ("dlg", a),
            max_url_file_bytes=9,
        )
        self.assertTrue(s.ask("w", "t", "x"))
        self.assertEqual((s.free_bytes("f"), s.url_file_limit()), (5, 9))
        s.palette(1, 2)
        self.assertEqual(s.advanced_options_dialog(3), ("dlg", (3,)))
        self.assertEqual(calls, [("w", "t", "x"), ("p", (1, 2))])

    def test_a_window_built_with_fakes_loads_and_saves_through_them(self):
        from PySide6.QtWidgets import QApplication

        from ui import main

        QApplication.instance() or QApplication([])
        saved = []
        backups = []
        services = WindowServices(lambda: {}, lambda d: saved.append(d) or True, lambda: backups.append(1))
        with (
            patch("ui.queue_view.lists_history.save_history", return_value=True),
            patch("core.downloads.state_store.save_queue_state", return_value=True),
        ):
            win = main.DownloaderWindow(services=services)
            self.assertIs(win.services, services)
            win._save_settings_now()
            self.assertEqual(len(saved), 1)
            win._force_exit = True
            win.close()
        self.assertTrue(len(saved) >= 2 and backups)


if __name__ == "__main__":
    unittest.main()
