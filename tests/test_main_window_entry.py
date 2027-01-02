"""Window entry points, second launch, settings import and palette (split out of test_main_window, E8)."""

import dataclasses
import os
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["MD_REDUCED_MOTION"] = "1"

from pathlib import Path

_HERE = Path(__file__).resolve().parent
for _p in (_HERE.parent / "src", _HERE):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import _testkit

_testkit.install_quiet_qt_handler()  # quiet Qt messages; imports also put src/ and src/ui on sys.path

import shutil
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from PySide6.QtWidgets import QApplication

from core.processing import media as ro
from ui.toolkit import kit as motion
from ui.toolkit import kit as theme
from ui.toolkit import kit as ui_kit
from ui.window.services import WindowServices

app = None


def setUpModule():
    global app
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(theme.build_stylesheet("light"))
    ui_kit.set_theme("light")
    motion.reset_cache()


def services_with(win, **changes):
    """``patch`` that swaps some of the window's services for fakes while the ``with`` block runs."""
    return patch.object(win, "services", dataclasses.replace(win.services, **changes))


class FakeRegistry:
    """Stands in for HKEY_CURRENT_USER: a dict of key path -> {value name: text}."""

    def __init__(self, preset=None):
        self.keys = {k: dict(v) for k, v in (preset or {}).items()}

    def set(self, path, name, value):
        self.keys.setdefault(path, {})[name] = value

    def get(self, path, name):
        return self.keys.get(path, {}).get(name)

    def delete_tree(self, path):
        for key in [k for k in self.keys if k == path or k.startswith(path + "\\")]:
            del self.keys[key]

    def delete_value(self, path, name):
        self.keys.get(path, {}).pop(name, None)


class LinkAndFileHandlerTests(unittest.TestCase):
    CMD = '"C:\\Apps\\MediaDownloaderUltra.exe" "%1"'

    def test_register_claims_every_free_type_and_lists_the_app_in_default_apps(self):
        from core.system import associations as a

        reg = FakeRegistry()
        result = a.register(reg, self.CMD)
        self.assertEqual(result, {"magnet": True, "mdu": True, "torrent": True})
        self.assertEqual(reg.get(r"Software\Classes\magnet\shell\open\command", ""), self.CMD)
        self.assertEqual(reg.get(r"Software\Classes\magnet", "URL Protocol"), "")
        self.assertEqual(reg.get(r"Software\Classes\.torrent", ""), a.PROG_TORRENT)
        self.assertEqual(reg.get(a.CAPABILITIES + r"\UrlAssociations", "magnet"), a.PROG_URL)
        self.assertEqual(reg.get(a.CAPABILITIES + r"\FileAssociations", ".torrent"), a.PROG_TORRENT)
        self.assertEqual(reg.get(a.REGISTERED_APPS, a.APP_KEY), a.CAPABILITIES)

    def test_another_programs_choice_is_not_overwritten(self):
        from core.system import associations as a

        reg = FakeRegistry(
            {
                r"Software\Classes\magnet\shell\open\command": {"": '"C:\\Other\\client.exe" "%1"'},
                r"Software\Classes\.torrent": {"": "OtherClient.torrent"},
            }
        )
        result = a.register(reg, self.CMD)
        self.assertEqual(result, {"magnet": False, "mdu": True, "torrent": False})
        self.assertEqual(reg.get(r"Software\Classes\.torrent", ""), "OtherClient.torrent")
        self.assertIn("client.exe", reg.get(r"Software\Classes\magnet\shell\open\command", ""))
        # ...but the app is still offered in Default apps so the person can pick it
        self.assertEqual(reg.get(a.CAPABILITIES + r"\UrlAssociations", "magnet"), a.PROG_URL)

    def test_register_is_repeatable_and_unregister_removes_only_what_it_added(self):
        from core.system import associations as a

        reg = FakeRegistry({r"Software\Classes\magnet\shell\open\command": {"": '"C:\\Other\\client.exe" "%1"'}})
        a.register(reg, self.CMD)
        a.register(reg, self.CMD)
        a.unregister(reg)
        self.assertEqual(a.status(reg), {"magnet": False, "mdu": False, "torrent": False})
        self.assertIn("client.exe", reg.get(r"Software\Classes\magnet\shell\open\command", ""))
        self.assertIsNone(reg.get(a.REGISTERED_APPS, a.APP_KEY))
        self.assertFalse([k for k in reg.keys if a.APP_KEY in k], reg.keys)

    def test_the_command_quotes_paths_with_spaces(self):
        from core.system import associations as a

        command = a.open_command(Path("C:/My Apps/media downloader/src/ui/main.py"))
        self.assertTrue(command.endswith('main.py" "%1"'), command)
        self.assertEqual(command.count('"'), 6)  # interpreter, script, %1

    def test_default_apps_link_names_the_app(self):
        from core.system import associations as a

        self.assertIn("registeredAppUser=" + a.APP_KEY, a.default_apps_uri())


class SecondLaunchTests(unittest.TestCase):
    def test_a_second_launch_hands_its_arguments_to_the_running_copy(self):
        """A real second process, as when a magnet link is clicked while the app is open."""
        import subprocess
        import time

        from ui.system import instance

        name = instance.socket_name(tempfile.mkdtemp())
        server = instance.InstanceServer(name)
        self.addCleanup(server.close)
        self.assertTrue(server.listening)
        got = []
        server.received.connect(got.append)
        src = Path(__file__).resolve().parents[1] / "src"
        code = (
            "import sys; sys.path[:0] = [sys.argv[1]]\n"
            "from PySide6.QtCore import QCoreApplication\n"
            "app = QCoreApplication([])\n"
            "from ui.system import instance\n"
            "print(instance.send_to_running(sys.argv[2], ['magnet:?xt=urn:btih:abc']))\n"
        )
        proc = subprocess.Popen([sys.executable, "-c", code, str(src), name], stdout=subprocess.PIPE, text=True)
        end = time.monotonic() + 30
        while proc.poll() is None and time.monotonic() < end:
            app.processEvents()
            time.sleep(0.01)
        out, _ = proc.communicate(timeout=5)
        self.assertEqual(out.strip(), "True")
        self.assertEqual(got, [["magnet:?xt=urn:btih:abc"]])

    def test_a_launch_during_startup_waits_for_the_listener(self):
        """The lock is taken before the listener exists: the second launch must retry, not give up and lose the link."""
        import subprocess
        import time

        from ui.system import instance

        name = instance.socket_name(tempfile.mkdtemp())
        src = Path(__file__).resolve().parents[1] / "src"
        code = (
            "import sys; sys.path[:0] = [sys.argv[1]]\n"
            "from PySide6.QtCore import QCoreApplication\n"
            "app = QCoreApplication([])\n"
            "from ui.system import instance\n"
            "print(instance.send_to_running(sys.argv[2], ['magnet:?xt=urn:btih:late'], timeout_ms=300, attempts=40, pause_ms=100))\n"
        )
        proc = subprocess.Popen([sys.executable, "-c", code, str(src), name], stdout=subprocess.PIPE, text=True)
        start, server, got = time.monotonic(), None, []
        end = start + 40
        while proc.poll() is None and time.monotonic() < end:
            if server is None and time.monotonic() - start > 1.0:  # the listener appears late
                server = instance.InstanceServer(name)
                self.addCleanup(server.close)
                server.received.connect(got.append)
            app.processEvents()
            time.sleep(0.01)
        out, _ = proc.communicate(timeout=5)
        self.assertEqual(out.strip(), "True")
        self.assertEqual(got, [["magnet:?xt=urn:btih:late"]])

    def test_a_connection_that_goes_quiet_is_closed_and_split_messages_still_work(self):
        import time

        from PySide6.QtNetwork import QLocalSocket

        from ui.system import instance

        name = instance.socket_name(tempfile.mkdtemp())
        server = instance.InstanceServer(name, idle_ms=1000)
        self.addCleanup(server.close)
        got = []
        server.received.connect(got.append)
        quiet = QLocalSocket()
        quiet.connectToServer(name)
        self.assertTrue(quiet.waitForConnected(2000))
        split = QLocalSocket()
        split.connectToServer(name)
        self.assertTrue(split.waitForConnected(2000))
        split.write(b'["magnet:?xt=urn:btih:s')
        split.flush()
        end = time.monotonic() + 0.1
        while time.monotonic() < end:
            app.processEvents()
        split.write(b'plit"]')
        split.flush()
        end = time.monotonic() + 8
        while time.monotonic() < end and (quiet.state() != QLocalSocket.UnconnectedState or not got):
            app.processEvents()
            time.sleep(0.01)
        self.assertEqual(quiet.state(), QLocalSocket.UnconnectedState)
        self.assertEqual(got, [["magnet:?xt=urn:btih:split"]])

    def test_nothing_is_listening_means_the_launch_carries_on(self):
        from ui.system import instance

        self.assertFalse(instance.send_to_running(instance.socket_name(tempfile.mkdtemp()), ["x"], timeout_ms=200))

    def test_different_data_folders_use_different_sockets(self):
        from ui.system import instance

        self.assertNotEqual(instance.socket_name("a"), instance.socket_name("b"))


class ApiHonoursUrlRulesTests(unittest.TestCase):
    """Addresses sent through the local API / MCP obey the same allow and block rules as pasted ones."""

    def make_backend(self, allowed):
        from unittest.mock import MagicMock

        from ui.system.tools import WindowBackend

        window = MagicMock()
        window._url_allowed.side_effect = lambda url: url in allowed
        window.options_panel.current_settings_dict.return_value = {}
        window.settings = {}
        return WindowBackend(window), window

    def test_a_blocked_address_is_refused(self):
        from core.system.integration import ApiError

        backend, _window = self.make_backend(allowed=set())
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ApiError) as caught:
                backend.add_urls(["https://blocked.test/a.mp4"], tmp)
        self.assertEqual(caught.exception.status, 403)

    def test_only_the_allowed_addresses_are_queued(self):
        backend, window = self.make_backend(allowed={"https://ok.test/a.mp4"})
        queued = []
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch(
                "core.downloads.queue_manager.build_download_job",
                side_effect=lambda panel, target, base, retry, url, src: (
                    queued.append(url) or unittest.mock.MagicMock(enqueue_with=lambda m, auto_start: "id-" + url)
                ),
            ),
            patch("core.downloads.queue_manager.apply_api_extras"),
        ):
            ids = backend.add_urls(["https://ok.test/a.mp4", "https://blocked.test/b.mp4"], tmp)
        self.assertEqual(queued, ["https://ok.test/a.mp4"])
        self.assertEqual(ids, ["id-https://ok.test/a.mp4"])


class TorrentActivityTests(unittest.TestCase):
    def _window(self):
        from ui import main

        for p in (patch("ui.queue_view.lists_history.save_history", return_value=True),):
            p.start()
            self.addCleanup(p.stop)
        win = main.DownloaderWindow(services=WindowServices.quiet())
        self.addCleanup(win.deleteLater)
        return win

    def test_running_torrents_count_in_the_status_bar_and_keep_the_app_in_the_tray(self):
        win = self._window()
        busy = {"active": 1, "queued": 2, "paused": 0, "seeding": 0}
        win._tray_icon = object()
        win._force_exit = False
        win.settings["close_behavior"] = "tray_if_active"
        with patch.object(win, "_torrent_activity", return_value=busy):
            win._update_queue_status_label()
            self.assertIn("1 active", win._queue_status_label.text())
            self.assertIn("2 queued", win._queue_status_label.text())
            self.assertTrue(win._should_hide_to_tray())
        idle = {"active": 0, "queued": 0, "paused": 0, "seeding": 3}  # seeding alone does not hold the window open
        with patch.object(win, "_torrent_activity", return_value=idle):
            win._update_queue_status_label()
            self.assertEqual(win._queue_status_label.text(), "")
            self.assertFalse(win._should_hide_to_tray())
        win._tray_icon = None


class ShutdownMarkerTests(unittest.TestCase):
    def _close(self, saved):
        from PySide6.QtGui import QCloseEvent
        from PySide6.QtWidgets import QMessageBox

        from ui import main

        patchers = [
            patch("ui.queue_view.lists_history.save_history", return_value=True),
            patch("core.downloads.state_store.save_queue_state", return_value=saved),
            patch.object(QMessageBox, "question", return_value=QMessageBox.Yes),
        ]
        for p in patchers:
            p.start()
            self.addCleanup(p.stop)
        win = main.DownloaderWindow(services=WindowServices.quiet())
        win._force_exit = True
        with (
            patch.object(win, "_should_hide_to_tray", return_value=False),
            patch("core.base.mark_session_clean") as mark,
        ):
            win.closeEvent(QCloseEvent())
        return mark

    def test_clean_marker_written_only_after_a_good_save(self):
        self._close(saved=True).assert_called_once()

    def test_clean_marker_skipped_after_a_failed_save(self):
        self._close(saved=False).assert_not_called()


class SettingsImportWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QMessageBox

        from ui.toolkit import kit as surfaces
        from ui.toolkit.kit import ButtonEffects

        ButtonEffects.install(app)
        surfaces.install_menu_style(app)
        from ui import main

        cls.patchers = [
            patch("ui.queue_view.lists_history.save_history", return_value=True),
            patch("core.downloads.state_store.save_queue_state", return_value=True),
            patch.object(QMessageBox, "question", return_value=QMessageBox.Yes),
        ]
        for p in cls.patchers:
            p.start()
        cls.win = main.DownloaderWindow(services=WindowServices.quiet())

    @classmethod
    def tearDownClass(cls):
        cls.win._force_exit = True
        for p in cls.patchers:
            p.stop()
        cls.win.close()

    def _payload(self):
        return {
            "settings": {},
            "download_profiles": [],
            "cookie_profiles": [],
            "url_rules": [],
            "site_profiles": {},
            "ignored_urls": [],
        }

    def _apply(self, **overrides):
        values = {
            "save_download_profiles": True,
            "save_cookie_profiles": True,
            "save_url_rules": True,
            "save_ignored_urls": True,
        }
        values.update(overrides)
        site = values.pop("save_site_profiles", True)
        stack = [patch(f"core.base.{name}", return_value=v) for name, v in values.items()]
        stack.append(patch("core.base.save_site_profiles", return_value=site))
        stack.append(
            patch("ui.window.controllers.exports.save_download_profiles", return_value=values["save_download_profiles"])
        )
        stack.append(patch.object(self.win, "_apply_window_level_settings"))
        for p in stack:
            p.start()
            self.addCleanup(p.stop)
        return self.win._apply_export_payload(self._payload())

    def test_import_reports_nothing_failed(self):
        self.assertEqual(self._apply(), [])

    def test_import_names_the_failed_sections(self):
        failed = self._apply(save_download_profiles=False, save_site_profiles=False)
        self.assertEqual(sorted(failed), ["download profiles", "site profiles"])

    def test_unreadable_watch_file_is_retried_not_skipped_forever(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        bad = folder / "links.txt"
        bad.mkdir()  # stat() works, open() raises OSError
        self.win.watch_folder_edit.setText(str(folder))
        self.win._watch_folder_seen.clear()
        self.win._poll_watch_folder()
        self.assertNotIn(str(bad), self.win._watch_folder_seen)
        bad.rmdir()
        bad.write_text("https://example.com/watch?v=1\n")
        self.win._poll_watch_folder()
        self.assertNotIn(str(bad), self.win._watch_folder_seen)  # written a moment ago: not settled yet
        old = time.time() - 60
        os.utime(bad, (old, old))
        self.win._poll_watch_folder()
        self.assertIn(str(bad), self.win._watch_folder_seen)
        self.win.watch_folder_edit.setText("")

    def test_tray_counts_verifying_as_active(self):
        from PySide6.QtGui import QIcon

        w = self.win
        fake_tray = MagicMock()
        saved = {
            name: getattr(w, name, None)
            for name in (
                "_tray_icon",
                "_tray_status_action",
                "_tray_pause_action",
                "_tray_resume_action",
                "_tray_base_icon",
            )
        }
        w._tray_icon, w._tray_status_action = fake_tray, MagicMock()
        w._tray_pause_action, w._tray_resume_action = MagicMock(), MagicMock()
        w._tray_base_icon = QIcon()
        self.addCleanup(lambda: [setattr(w, k, v) for k, v in saved.items()])
        w.queue_manager.queue_items.clear()
        w.queue_manager.queue_items["x"] = {"status": "Verifying", "percentage": 100}
        w._do_refresh_tray_state()
        self.assertIn("1 active", w._tray_status_action.setText.call_args[0][0])
        w._tray_pause_action.setEnabled.assert_called_with(True)
        w.queue_manager.queue_items.clear()


class PaletteAndRawOptionWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QMessageBox

        from ui.toolkit import kit as surfaces
        from ui.toolkit.kit import ButtonEffects

        ButtonEffects.install(app)
        surfaces.install_menu_style(app)
        from ui import main

        cls.saved = []
        cls.patchers = [
            patch("ui.queue_view.lists_history.save_history", return_value=True),
            patch("core.downloads.state_store.save_queue_state", return_value=True),
            patch.object(QMessageBox, "question", return_value=QMessageBox.Yes),
        ]
        for pt in cls.patchers:
            pt.start()
        cls.win = main.DownloaderWindow(
            services=WindowServices(lambda: {}, lambda s: cls.saved.append(s) or True, lambda: None)
        )
        cls.win.resize(1100, 760)
        cls.win.show()
        app.processEvents()

    @classmethod
    def tearDownClass(cls):
        cls.win._force_exit = True
        for pt in cls.patchers:
            pt.stop()
        ro.set_active("")
        cls.win.close()

    def test_commands_registered_and_unique(self):
        cmds = self.win._build_commands()
        ids = [c.id for c in cmds]
        self.assertEqual(len(ids), len(set(ids)))
        for needed in (
            "go.download",
            "go.queue",
            "go.history",
            "go.tools",
            "go.settings",
            "level.simple",
            "level.advanced",
            "ui.toolkit.kit.toggle",
            "raw.options",
            "shortcuts",
        ):
            self.assertIn(needed, ids)
        self.assertTrue(all(c.run for c in cmds))

    def test_go_commands_change_page(self):
        by_id = {c.id: c for c in self.win._build_commands()}
        by_id["go.history"].run()
        self.assertEqual(self.win.nav_list.currentRow(), self.win._nav_rows["history"])
        by_id["go.download"].run()
        self.assertEqual(self.win.nav_list.currentRow(), self.win._nav_rows["download"])

    def test_level_commands_enabled_state(self):
        by_id = {c.id: c for c in self.win._build_commands()}
        self.win.level_switch.setValue("simple")
        self.assertFalse(by_id["level.simple"].enabled())
        self.assertTrue(by_id["level.advanced"].enabled())
        by_id["level.advanced"].run()
        self.assertEqual(self.win.level_switch.value(), "advanced")
        self.win.level_switch.setValue("simple")

    def test_ctrl_k_opens_palette(self):
        run = MagicMock()
        with services_with(self.win, run_palette=run):
            self.win.activateWindow()
            self.win._open_command_palette()
            run.assert_called_once()

    def test_raw_options_saved_and_applied(self):
        from ui.pages.panels import RawOptionsDialog

        with patch.object(RawOptionsDialog, "exec", lambda self: (self.editor.setPlainText("--limit-rate 3M"), 1)[1]):
            self.win._open_raw_options()
        self.assertEqual(self.win.settings["raw_ydl_options"], "--limit-rate 3M")
        built = self.win.options_panel.build_media_options("Best")
        self.assertEqual(built["ratelimit"], 3 * 1024 * 1024)

    def test_raw_options_cancel_changes_nothing(self):
        from ui.pages.panels import RawOptionsDialog

        before = self.win.settings.get("raw_ydl_options", "")
        with patch.object(RawOptionsDialog, "exec", lambda self: (self.editor.setPlainText("--limit-rate 9M"), 0)[1]):
            self.win._open_raw_options()
        self.assertEqual(self.win.settings.get("raw_ydl_options", ""), before)

    def test_persistence_roundtrip(self):
        from core import base as persistence

        out = persistence.validate_settings({"raw_ydl_options": "--limit-rate 1M"})
        self.assertEqual(out["raw_ydl_options"], "--limit-rate 1M")
        self.assertEqual(persistence.validate_settings({})["raw_ydl_options"], "")
        self.assertEqual(persistence.validate_settings({"raw_ydl_options": 5})["raw_ydl_options"], "")


class SafetySettingsMirrorTests(unittest.TestCase):
    """The Settings page's disk and duplicate controls stay in step with the options panel."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QMessageBox

        from ui import main

        cls.patchers = [
            patch("ui.queue_view.lists_history.save_history", return_value=True),
            patch("core.downloads.state_store.save_queue_state", return_value=True),
            patch.object(QMessageBox, "question", return_value=QMessageBox.Yes),
        ]
        for p in cls.patchers:
            p.start()
        cls.win = main.DownloaderWindow(services=WindowServices.quiet())

    @classmethod
    def tearDownClass(cls):
        cls.win.close()
        for p in cls.patchers:
            p.stop()

    def test_disk_reserve_and_duplicate_action_mirror_in_both_directions(self):
        win = self.win
        win.settings_min_free_spin.setValue(1234)
        self.assertEqual(win.options_panel.current_settings_dict()["min_free_space_mb"], 1234)
        win.options_panel.min_free_space_spin.setValue(0)
        self.assertEqual(win.settings_min_free_spin.value(), 0)
        win.settings_duplicate_combo.setCurrentIndex(win.settings_duplicate_combo.findData("Allow"))
        self.assertEqual(win.options_panel.current_settings_dict()["duplicate_action"], "Allow")
        win.options_panel.duplicate_action_combo.setCurrentIndex(
            win.options_panel.duplicate_action_combo.findData("Skip")
        )
        self.assertEqual(win.settings_duplicate_combo.currentData(), "Skip")
        self.assertEqual(win._guard_settings(), {"min_free_space_mb": 0, "duplicate_action": "Skip"})


if __name__ == "__main__":
    unittest.main()
