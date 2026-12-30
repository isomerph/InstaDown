"""E12: the update controller's gating and result handling, with a stub window and no network."""

import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from PySide6.QtWidgets import QMessageBox

import _testkit  # noqa: F401
from ui.window.controllers import update as U


def make(checked=True, settings=None):
    window = SimpleNamespace(
        settings=settings if settings is not None else {},
        _auto_update_action=SimpleNamespace(isChecked=lambda: checked),
        _auto_app_update_action=SimpleNamespace(isChecked=lambda: checked),
        log=MagicMock(),
        _show_notification=MagicMock(),
        update_banner=MagicMock(),
    )
    ctl = U.UpdateController(window)
    ctl._check_ytdlp_update = MagicMock()
    ctl._check_app_update = MagicMock()
    ctl._run_ytdlp_update = MagicMock()
    ctl._offer_app_update = MagicMock()
    return ctl, window


class AutoCheckGateTests(unittest.TestCase):
    def test_ytdlp_check_runs_when_never_checked_and_stamps_only_on_success(self):
        ctl, window = make()
        ctl._maybe_auto_check_ytdlp_update()
        ctl._check_ytdlp_update.assert_called_once()
        self.assertTrue(ctl._check_ytdlp_update.call_args.kwargs["silent"])
        self.assertNotIn("last_ytdlp_update_check", window.settings)  # a failed check must not count as done
        ctl._record_ytdlp_check_timestamp()
        self.assertTrue(datetime.fromisoformat(window.settings["last_ytdlp_update_check"]))

    def test_ytdlp_check_is_skipped_when_off_or_recent_and_runs_when_old_or_garbled(self):
        ctl, _ = make(checked=False)
        ctl._maybe_auto_check_ytdlp_update()
        ctl._check_ytdlp_update.assert_not_called()
        recent = (datetime.now() - timedelta(hours=1)).isoformat()
        ctl, _ = make(settings={"last_ytdlp_update_check": recent})
        ctl._maybe_auto_check_ytdlp_update()
        ctl._check_ytdlp_update.assert_not_called()
        for last in ((datetime.now() - timedelta(days=3)).isoformat(), "not a date"):
            ctl, _ = make(settings={"last_ytdlp_update_check": last})
            ctl._maybe_auto_check_ytdlp_update()
            ctl._check_ytdlp_update.assert_called_once()

    def test_a_stamp_with_an_offset_is_compared_in_local_time(self):
        stamp = datetime.now().astimezone().isoformat()  # has an offset
        ctl, _ = make(settings={"last_ytdlp_update_check": stamp})
        ctl._maybe_auto_check_ytdlp_update()
        ctl._check_ytdlp_update.assert_not_called()

    def test_app_check_needs_a_repo_the_switch_and_an_old_stamp(self):
        with patch.object(U, "app_update_repo_configured", return_value=False):
            ctl, _ = make()
            ctl._maybe_auto_check_app_update()
            ctl._check_app_update.assert_not_called()
        with patch.object(U, "app_update_repo_configured", return_value=True):
            ctl, _ = make(checked=False)
            ctl._maybe_auto_check_app_update()
            ctl._check_app_update.assert_not_called()
            ctl, _ = make(settings={"last_app_update_check": datetime.now().isoformat()})
            ctl._maybe_auto_check_app_update()
            ctl._check_app_update.assert_not_called()
            ctl, window = make()
            ctl._maybe_auto_check_app_update()
            ctl._check_app_update.assert_called_once()
            ctl._record_app_check_timestamp()
            self.assertIn("last_app_update_check", window.settings)


class YtdlpResultTests(unittest.TestCase):
    def test_no_version_up_to_date_and_padded_versions(self):
        ctl, window = make()
        with patch.object(QMessageBox, "information") as info:
            ctl._show_update_result("2026.8.19", None)
            ctl._show_update_result("2026.08.19", "2026.8.19")  # padded and unpadded are the same version
            self.assertEqual(info.call_count, 2)
            ctl._show_update_result("2026.8.19", None, silent=True)
            ctl._show_update_result("2026.08.19", "2026.8.19", silent=True)
            self.assertEqual(info.call_count, 2)
        window._show_notification.assert_not_called()

    def test_a_newer_version_notifies_when_silent_and_asks_when_not(self):
        ctl, window = make()
        ctl._show_update_result("2026.1.1", "2026.2.2", silent=True)
        window._show_notification.assert_called_once()
        with patch.object(QMessageBox, "question", return_value=QMessageBox.No):
            ctl._show_update_result("2026.1.1", "2026.2.2")
        ctl._run_ytdlp_update.assert_not_called()
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            ctl._show_update_result("2026.1.1", "2026.2.2")
        ctl._run_ytdlp_update.assert_called_once()


class AppResultTests(unittest.TestCase):
    def run_result(self, result, silent=False, current="1.0.0"):
        ctl, window = make()
        with (
            patch.object(QMessageBox, "information") as info,
            patch.object(QMessageBox, "critical") as crit,
        ):
            ctl._show_app_update_result(current, result, silent=silent)
        return ctl, window, info, crit

    def test_bad_results_are_logged_and_shown_unless_silent(self):
        for result in (None, "x", {"status": "weird"}, {"status": "error", "error": "boom"}, {"status": "error"}):
            _ctl, window, _info, crit = self.run_result(result)
            crit.assert_called_once()
            window.log.assert_called_once()
            _ctl, window, _info, crit = self.run_result(result, silent=True)
            crit.assert_not_called()
            window.log.assert_called_once()

    def test_up_to_date_and_an_older_release_say_so_only_when_asked(self):
        for result in ({"status": "up_to_date"}, {"status": "update_available", "release": {"version": "0.9"}}):
            _ctl, _w, info, _c = self.run_result(result)
            info.assert_called_once()
            _ctl, _w, info, _c = self.run_result(result, silent=True)
            info.assert_not_called()

    def test_a_newer_release_is_offered_or_announced(self):
        result = {"status": "update_available", "release": {"version": "2.0.0"}}
        ctl, window, _i, _c = self.run_result(result)
        ctl._offer_app_update.assert_called_once()
        ctl, window, _i, _c = self.run_result(result, silent=True)
        ctl._offer_app_update.assert_not_called()
        window._show_notification.assert_called_once()
        window.update_banner.offer.assert_called_once_with("2.0.0", False)


if __name__ == "__main__":
    unittest.main()
