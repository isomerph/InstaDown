"""E12: the update controller's gating and result handling, with a stub window and no network."""

import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from PySide6.QtWidgets import QMessageBox

import _testkit  # noqa: F401
from ui.window.controllers import update as U


def make(checked=True, settings=None):
    window = SimpleNamespace(
        settings=settings if settings is not None else {},
        _auto_app_update_action=SimpleNamespace(isChecked=lambda: checked),
        log=MagicMock(),
        _show_notification=MagicMock(),
        update_banner=MagicMock(),
    )
    ctl = U.UpdateController(window)
    ctl._check_app_update = MagicMock()
    ctl._offer_app_update = MagicMock()
    return ctl, window


class AutoCheckGateTests(unittest.TestCase):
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


class BannerStatesTests(unittest.TestCase):
    def test_banner_goes_from_offer_to_progress_to_restart_or_retry(self):
        from PySide6.QtWidgets import QApplication

        from ui.window.update_banner import UpdateBanner

        QApplication.instance() or QApplication([])
        b = UpdateBanner()
        self.addCleanup(b.deleteLater)
        b.offer("2.0", True)
        self.assertFalse(b.isHidden())
        self.assertFalse(b.install_btn.isHidden())
        b.show_progress()
        self.assertFalse(b.bar.isHidden())
        self.assertTrue(b.install_btn.isHidden())
        b.progressChanged.emit(40)
        self.assertEqual((b.bar.maximum(), b.bar.value()), (100, 40))
        b.show_installed()
        self.assertFalse(b.restart_btn.isHidden())
        self.assertTrue(b.bar.isHidden())
        b.show_failed("no network")
        self.assertIn("no network", b.label.text())
        self.assertFalse(b.install_btn.isHidden())
        b.offer("2.0", True)
        self.assertTrue(b.restart_btn.isHidden())


if __name__ == "__main__":
    unittest.main()
