"""Queue and storage tests (merged from: test_core_queue_and_timers, test_core_persistence_and_stats, test_sqlite_storage, test_named_queues).

- Core: queue restore/shutdown, timers, group status, job files and small guards.
(Persistence, storage, diagnostics and subscriptions are in test_persistence_and_storage.py.)
- Named queues: each has its own parallel limit, pause switch and weekly time window.
"""

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


os.environ["MD_REDUCED_MOTION"] = "1"


from pathlib import Path

_HERE = Path(__file__).resolve().parent


for _p in (_HERE.parent / "src", _HERE):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))


import _testkit
from _testkit import FFMPEG, need_ffmpeg

_testkit.install_quiet_qt_handler()  # quiet Qt messages; imports also put src/ and src/ui on sys.path


import json
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from datetime import datetime
from unittest.mock import MagicMock, patch

from PySide6.QtWidgets import QApplication

from core import base
from core.base import SynchronousScheduler
from core.processing import media as fc
from ui.toolkit import kit as motion
from ui.toolkit import kit as theme
from ui.toolkit import kit as ui_kit
from ui.window.services import WindowServices

app = None


def _setup_core_queue_and_timers():
    global app
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(theme.build_stylesheet("light"))
    ui_kit.set_theme("light")
    motion.reset_cache()


class VerifyingRestoreTests(unittest.TestCase):
    def test_verifying_item_is_restored_as_queued(self):
        from core.base import SynchronousScheduler
        from core.downloads.queue_manager import QueueManager

        manager = QueueManager(scheduler=SynchronousScheduler())
        self.addCleanup(manager.shutdown, 200)
        state = {
            "version": 1,
            "timestamp": 0,
            "pending_ids": [],
            "skipped_private": 0,
            "items": {
                "1": {
                    "status": "Verifying",
                    "url": "https://example.com/v",
                    "title": "T",
                    "folder": tempfile.gettempdir(),
                    "options": {},
                    "website": "x",
                    "priority": 0,
                },
            },
        }
        restored, _ = manager.restore_state(state)
        self.assertEqual(restored, 1)  # before the fix this was 0
        # Re-queued like any interrupted download; the scheduler may already
        # have started it, so "Downloading" is fine too - but never "Verifying".
        self.assertIn(next(iter(manager.queue_items.values()))["status"], ("Queued", "Downloading"))


class SaveStateTests(unittest.TestCase):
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

    def test_save_state_reports_failure(self):
        from core.base import SynchronousScheduler
        from core.downloads.queue_manager import QueueManager

        m = QueueManager(scheduler=SynchronousScheduler())
        with patch("core.downloads.state_store.save_queue_state", return_value=False):
            self.assertFalse(m.save_state())
        with patch("core.downloads.state_store.save_queue_state", return_value=True):
            self.assertTrue(m.save_state())


class TimerAndJobTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_oneshot_fires_once(self):
        from core.base import OneShotTimer, SynchronousScheduler

        hits = []
        t = OneShotTimer(0.15, lambda: hits.append(1), SynchronousScheduler())
        t.start()
        t.start()
        time.sleep(0.4)
        self.assertEqual(hits, [1])
        hits.clear()
        t.start()
        t.stop()
        t.start()
        time.sleep(0.4)
        self.assertEqual(hits, [1])
        hits.clear()
        t.start()
        t.stop()
        time.sleep(0.4)
        self.assertEqual(hits, [])

    def test_timer_errors_are_logged(self):
        from core.base import OneShotTimer, SynchronousScheduler

        t = OneShotTimer(0.01, lambda: 1 / 0, SynchronousScheduler())
        with self.assertLogs("core.events", "ERROR"):
            t.start()
            time.sleep(0.2)

    def test_job_files(self):
        from core.downloads import job_files as jf

        path = str(self.dir / "j.json")
        ok, _ = jf.export_job_file(path, ["https://a/b"], {"panel": {"proxy": "x"}})
        self.assertTrue(ok and not os.path.exists(path + ".tmp"))
        ok, _, payload = jf.import_job_file(path)
        self.assertTrue(ok)
        with patch.object(jf, "MAX_JOB_FILE_BYTES", 10):
            ok, msg, _ = jf.import_job_file(path)
        self.assertFalse(ok)
        self.assertIn("too large", msg)

    def test_latent_guards(self):
        from core.downloads import queue_manager as gt

        self.assertFalse(fc._fits([], None, "not-a-container"))
        g = gt.GroupTracker({}, MagicMock(), MagicMock())
        g.add_child("g1", "a", "T")
        g.add_child("g1", "a", "T")
        self.assertEqual(g._groups["g1"]["child_ids"], ["a"])

    def test_stop_from_own_callback(self):
        from core.base import PeriodicTimer, SynchronousScheduler

        holder = {}
        done = threading.Event()

        def cb():
            holder["t"].stop()
            done.set()

        holder["t"] = PeriodicTimer(0.05, cb, SynchronousScheduler())
        with self.assertNoLogs(level="ERROR"):
            holder["t"].start()
            self.assertTrue(done.wait(2))
            time.sleep(0.2)

    def test_group_with_queued_children_is_not_failed(self):
        from core.downloads.queue_manager import GroupTracker

        items = {"a": {"status": "Failed"}, "b": {"status": "Queued"}}
        g = GroupTracker(items, MagicMock(), MagicMock())
        g.add_child("g", "a", "T")
        g.add_child("g", "b", "T")
        self.assertEqual(g.summary("g")["tag"], "queued")
        items["b"]["status"] = "Done"
        self.assertEqual(g.summary("g")["tag"], "failed")


class RetryWithTests(unittest.TestCase):
    def test_fix_actions_by_category(self):
        from core.utils import fix_actions_for

        self.assertEqual(fix_actions_for("login")[0][0], "login")
        self.assertEqual(fix_actions_for("age_restricted")[0][0], "login")
        self.assertEqual(fix_actions_for("extraction")[0][0], "as_file")
        self.assertEqual(fix_actions_for("disk")[0][0], "open_folder")
        self.assertEqual(fix_actions_for("drm"), [])
        self.assertEqual(fix_actions_for(None), [])

    def test_overrides(self):
        from core.utils import apply_overrides, retry_overrides

        opts = {"format": "best[height<=480]", "format_sort": ["res"], "proxy": "http://p:1", "cookiefile": "/old.txt"}
        out = apply_overrides(opts, retry_overrides("best_quality", opts))
        self.assertEqual(out["format"], "bestvideo*+bestaudio/best")
        self.assertNotIn("format_sort", out)
        self.assertEqual(apply_overrides(opts, retry_overrides("audio_only", opts))["format"], "bestaudio/best")
        self.assertEqual(apply_overrides(opts, retry_overrides("no_proxy", opts))["proxy"], "")
        self.assertIsNone(retry_overrides("no_proxy", {}))
        prof = {"source": "Browser", "browser": "firefox", "browser_profile": None}
        out = apply_overrides(opts, retry_overrides("cookies", opts, prof))
        self.assertNotIn("cookiefile", out)
        self.assertEqual(out["cookiesfrombrowser"], ("firefox", None))
        self.assertIsNone(retry_overrides("cookies", opts, {}))
        self.assertIsNone(retry_overrides("nonsense", opts))
        self.assertEqual(opts["format"], "best[height<=480]")  # input untouched

    def test_manager_retry_applies_overrides_and_keeps_the_rest(self):
        from core.base import SynchronousScheduler
        from core.downloads.queue_manager import QueueManager

        m = QueueManager(scheduler=SynchronousScheduler())
        m.set_queue_paused(True) if hasattr(m, "set_queue_paused") else None
        item_id = m.enqueue(
            "https://example.com/v", {"format": "worst", "proxy": "x"}, "T", "/tmp", priority="High", auto_start=False
        )
        m.queue_items[item_id]["status"] = "Failed"
        new_id = m.retry_item(item_id, option_overrides={"format": "bestaudio/best", "proxy": None})
        item = m.queue_items[new_id]
        self.assertEqual(item["options"]["format"], "bestaudio/best")
        self.assertFalse(item["options"].get("proxy"))
        self.assertEqual(item["priority"], "High")
        self.assertNotIn(item_id, m.queue_items)


class PostRulesQueueTests(unittest.TestCase):
    def test_rules_run_after_completion_and_relocate_the_file(self):
        import shutil
        import tempfile
        import threading

        from core.base import SynchronousScheduler
        from core.downloads.queue_manager import QueueManager

        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        src = os.path.join(tmp, "song.webm")
        try:
            failed = subprocess.run(
                [
                    FFMPEG,
                    "-y",
                    "-loglevel",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=frequency=440:duration=1",
                    "-c:a",
                    "libopus",
                    src,
                ]
            ).returncode
        except FileNotFoundError:
            need_ffmpeg(self)
            raise
        if failed:
            self.fail("ffmpeg can't build the test file")
        m = QueueManager(scheduler=SynchronousScheduler())
        done = threading.Event()
        moves = []
        m.file_relocated.connect(lambda old, new: (moves.append((old, new)), done.set()))
        logs = []
        m.log.connect(logs.append)
        m.set_post_download_rules_provider(
            lambda: [
                {"name": "mp3", "kind": "audio", "action": "convert_audio", "audio_format": "mp3", "bitrate_kbps": 128}
            ]
        )
        item = {"title": "Song", "website": "youtube.com", "file_path": src, "file_size_bytes": 1}
        m.queue_items["x"] = item
        m._run_post_download_actions("x", item)
        self.assertTrue(done.wait(30), logs)
        self.assertEqual(moves[0][0], src)
        self.assertTrue(moves[0][1].endswith(".mp3"))
        self.assertEqual(item["file_path"], moves[0][1])
        self.assertGreater(item["file_size_bytes"], 1)
        self.assertFalse(os.path.exists(src))

    def test_no_rules_runs_only_the_command(self):
        from core.base import SynchronousScheduler
        from core.downloads.queue_manager import QueueManager

        m = QueueManager(scheduler=SynchronousScheduler())
        calls = []
        m._completion._maybe_run_post_download_command = lambda item: calls.append(item["title"])
        m._run_post_download_actions("x", {"title": "T", "file_path": "/nope.mp3"})
        self.assertEqual(calls, ["T"])
        m.set_post_download_rules_provider(lambda: "garbage")  # a bad provider value is ignored
        m._run_post_download_actions("x", {"title": "U", "file_path": "/nope.mp3"})
        self.assertEqual(calls, ["T", "U"])


from PySide6.QtWidgets import QDialog, QMenu

from core.downloads.queue_manager import QueueManager, queue_window_open


def at(day_name_index, hhmm):
    """A datetime on a known week: 2026-11-16 is a Monday."""
    hour, minute = map(int, hhmm.split(":"))
    return datetime(2026, 11, 16 + day_name_index, hour, minute)


class QueueWindowTimeTests(unittest.TestCase):
    def test_no_window_is_always_open(self):
        self.assertTrue(queue_window_open({}, at(2, "03:00")))
        self.assertTrue(queue_window_open({"days": "mon"}, at(3, "03:00")))

    def test_same_day_window(self):
        spec = {"start": "09:00", "end": "17:00", "days": "weekdays"}
        self.assertTrue(queue_window_open(spec, at(0, "09:00")))
        self.assertFalse(queue_window_open(spec, at(0, "17:00")))
        self.assertFalse(queue_window_open(spec, at(5, "12:00")))  # Saturday

    def test_window_across_midnight_belongs_to_the_day_it_starts(self):
        spec = {"start": "22:00", "end": "06:00", "days": "fri"}
        self.assertTrue(queue_window_open(spec, at(4, "23:30")))  # Friday night
        self.assertTrue(queue_window_open(spec, at(5, "05:59")))  # Saturday early morning
        self.assertFalse(queue_window_open(spec, at(5, "06:00")))
        self.assertFalse(queue_window_open(spec, at(4, "05:00")))  # Friday early morning: Thursday's window
        self.assertFalse(queue_window_open(spec, at(2, "23:30")))

    def test_only_a_start_runs_to_the_end_of_the_day(self):
        spec = {"start": "20:00"}
        self.assertTrue(queue_window_open(spec, at(1, "23:59")))
        self.assertFalse(queue_window_open(spec, at(1, "19:59")))


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        patcher = patch.object(base, "HISTORY_PATH", self.tmp / "history.json")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_bad_input_is_cleaned(self):
        clean = base.normalize_queue_settings(
            {
                "  Night   downloads ": {
                    "max_concurrent": "3",
                    "paused": 1,
                    "days": "Mon, Wed",
                    "start": "22:00",
                    "end": "25:99",
                },
                "x": "not a dict",
                "Big": {"max_concurrent": 999, "days": "someday"},
            }
        )
        self.assertEqual(
            clean["Night downloads"],
            {"max_concurrent": 3, "paused": True, "days": "mon,wed", "start": "22:00", "end": ""},
        )
        self.assertNotIn("x", clean)
        self.assertEqual(clean["Big"]["days"], "daily")
        self.assertLessEqual(clean["Big"]["max_concurrent"], base.MAX_CONCURRENT_DOWNLOADS_CAP)

    def test_settings_round_trip_through_the_database(self):
        self.assertEqual(base.load_queue_settings(), {})
        self.assertTrue(base.save_queue_settings({"Slow": {"max_concurrent": 1}}))
        self.assertEqual(base.load_queue_settings()["Slow"]["max_concurrent"], 1)


class ManagerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        patcher = patch.object(base, "HISTORY_PATH", self.tmp / "history.json")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.m = QueueManager(scheduler=SynchronousScheduler())
        self.m.max_concurrent = 5
        self.m.max_concurrent_per_domain = 5
        self.started = []
        starter = patch.object(self.m, "_start_worker", lambda item_id: self.started.append(item_id))
        starter.start()
        self.addCleanup(starter.stop)

    def _add(self, n, queue=None):
        return self.m.enqueue(f"https://example.com/{n}", {}, f"t{n}", str(self.tmp), queue=queue)

    def test_paused_queue_holds_its_items_while_others_run(self):
        self.m.set_queue_settings({"Later": {"paused": True}})
        later, now = self._add(1, "Later"), self._add(2)
        self.assertEqual(self.started, [now])
        self.m.set_queue_settings({"Later": {"paused": False}})
        self.assertEqual(self.started, [now, later])

    def test_per_queue_limit(self):
        self.m.set_queue_settings({"Slow": {"max_concurrent": 1}})
        ids = [self._add(i, "Slow") for i in range(3)]
        other = self._add(9)
        self.assertEqual(self.started, [ids[0], other])
        self.assertEqual(self.m.queue_items[ids[1]]["status"], "Queued")

    def test_closed_window_holds_and_open_window_runs(self):
        with patch("core.downloads.queue_manager.queue_window_open", return_value=False):
            self.m.set_queue_settings({"Night": {"start": "22:00", "end": "06:00"}})
            item = self._add(1, "Night")
            self.assertEqual(self.started, [])
        with patch("core.downloads.queue_manager.queue_window_open", return_value=True):  # not the real clock
            self.m._try_start_next()
        self.assertEqual(self.started, [item])

    def test_move_an_item_to_another_queue_and_summary(self):
        self.m.set_queue_settings({"Later": {"paused": True}})
        item = self._add(1)
        self.assertEqual(self.started, [item])
        waiting = self._add(2, "Later")
        summary = {row["name"]: row for row in self.m.queue_summary()}
        self.assertEqual(summary["Later"]["queued"], 1)
        self.assertEqual(summary["Default"]["downloading"], 1)
        self.assertFalse(summary["Later"]["open"])
        self.assertTrue(self.m.set_item_queue(waiting, "Default"))
        self.assertEqual(self.started, [item, waiting])
        self.assertFalse(self.m.set_item_queue(item, "Later"))  # already downloading: stays put

    def test_queue_survives_save_and_restore(self):
        self.m.set_queue_settings({"Later": {"paused": True}})
        self._add(1, "Later")
        self.assertTrue(self.m.save_state())
        fresh = QueueManager(scheduler=SynchronousScheduler())
        with patch.object(fresh, "_start_worker", lambda item_id: None):
            fresh.restore_state(fresh.load_saved_state())
        self.assertEqual([i["queue"] for i in fresh.queue_items.values()], ["Later"])


class ApiTests(unittest.TestCase):
    def test_queues_can_be_read_and_replaced_and_downloads_carry_their_queue(self):
        from core.system import integration as integ

        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        with patch.object(base, "HISTORY_PATH", tmp / "history.json"):
            manager = QueueManager(scheduler=SynchronousScheduler())
            added = []

            class Backend(integ.ApiBackend):
                version = "t"

                def manager(self):
                    return manager

                def add_urls(self, urls, folder, sha256="", queue=""):
                    added.append(queue)
                    return [manager.enqueue(u, {}, u, str(tmp), queue=queue) for u in urls]

            service = integ.ApiService(Backend(), "t" * 32)
            headers = {"host": "127.0.0.1:8765", "authorization": "Bearer " + "t" * 32}

            def call(method, path, body=None):
                status, payload = service.handle(
                    method, path, headers, json.dumps(body).encode() if body is not None else b""
                )
                return status, payload

            with patch.object(manager, "_start_worker", lambda item_id: None):
                code, data = call("PUT", "/v1/queues", {"queues": {"Night": {"max_concurrent": 2, "days": "weekend"}}})
                self.assertEqual(code, 200)
                self.assertEqual({q["name"] for q in data["queues"]}, {"Default", "Night"})
                self.assertEqual(call("PUT", "/v1/queues", {"queues": "no"})[0], 400)
                code, data = call("POST", "/v1/downloads", {"url": "https://example.com/a", "queue": "Night"})
                self.assertEqual(code, 200)
                self.assertEqual(data["items"][0]["queue"], "Night")
                self.assertEqual(added, ["Night"])
                self.assertEqual(call("GET", "/v1/queues")[1]["queues"][1]["settings"]["max_concurrent"], 2)


class WindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_dialog_edits_and_returns_clean_settings(self):
        from ui.dialogs.dialogs import QueuesDialog

        dialog = QueuesDialog(
            {"Night": {"max_concurrent": 2, "paused": True, "days": "weekend", "start": "22:00", "end": "06:00"}}
        )
        self.assertEqual(dialog.table.rowCount(), 2)  # Default + Night
        self.assertEqual(dialog.table.item(0, 0).text(), "Default")
        dialog._add_row("Slow", {})
        dialog.table.item(2, 3).setText("garbage")  # bad days fall back to daily
        dialog.table.cellWidget(2, 1).setValue(1)
        got = dialog.settings()
        self.assertEqual(
            got["Night"], {"max_concurrent": 2, "paused": True, "days": "weekend", "start": "22:00", "end": "06:00"}
        )
        self.assertEqual(got["Slow"]["days"], "daily")
        self.assertEqual(got["Slow"]["max_concurrent"], 1)
        dialog.table.selectRow(1)
        dialog._remove_selected()
        self.assertNotIn("Night", dialog.settings())
        dialog.table.selectRow(0)
        dialog._remove_selected()
        self.assertEqual(dialog.table.item(0, 0).text(), "Default")  # the default queue cannot be removed

    def test_queues_button_saves_the_dialog_result(self):
        from ui.queue_view.lists import QueueWidget

        manager = QueueManager(scheduler=SynchronousScheduler())
        widget = QueueWidget(manager, lambda: False)
        with (
            patch("ui.dialogs.dialogs.QueuesDialog.exec", return_value=QDialog.Accepted),
            patch("ui.dialogs.dialogs.QueuesDialog.settings", return_value={"Later": {"paused": True}}),
            patch("core.downloads.queue_manager.save_queue_settings", return_value=True),
        ):
            widget.queues_btn.click()
        self.assertTrue(manager.queue_settings["Later"]["paused"])

    def test_retry_failed_by_reason_retries_only_that_group(self):
        from ui.queue_view.lists import QueueWidget

        manager = QueueManager(scheduler=SynchronousScheduler())
        ids = []
        for category in ("network", "network", "http", ""):
            item_id = manager.enqueue("https://example.com/" + str(len(ids)), {}, "T", "/tmp", auto_start=False)
            manager.queue_items[item_id].update(status="Failed", error_category=category)
            ids.append(item_id)
        self.assertEqual({k: len(v) for k, v in manager.failed_by_reason().items()}, {"network": 2, "http": 1, "": 1})
        widget = QueueWidget(manager, lambda: False)
        widget._fill_retry_reason_menu()
        self.assertEqual(
            [a.text() for a in widget.retry_reason_menu.actions()], ["Network (2)", "Http (1)", "Unknown reason (1)"]
        )
        with patch.object(manager, "retry_item") as retry:
            self.assertEqual(manager.retry_all_failed("network"), 2)
            self.assertEqual(sorted(call.args[0] for call in retry.call_args_list), sorted(ids[:2]))
            retry.reset_mock()
            self.assertEqual(manager.retry_all_failed(""), 1)
            self.assertEqual(manager.retry_all_failed(), 4)

    def test_move_to_queue_menu_lists_queues_and_moves_the_item(self):
        from ui.queue_view.lists import QueueWidget

        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        with patch.object(base, "HISTORY_PATH", tmp / "history.json"):
            manager = QueueManager(scheduler=SynchronousScheduler())
            manager.queue_settings = {"Later": {"paused": True}}
            with patch.object(manager, "_start_worker", lambda item_id: None):
                item_id = manager.enqueue("https://example.com/a", {}, "a", str(tmp), queue="Later")
                widget = QueueWidget(manager, lambda: False)
                menu = QMenu()
                widget._add_queue_menu(menu, item_id, manager.queue_items[item_id])
                submenu = menu.actions()[0].menu()
                labels = [a.text() for a in submenu.actions()]
                self.assertEqual(labels, ["Default", "\u2713 Later"])
                submenu.actions()[0].trigger()
                self.assertEqual(manager.queue_items[item_id]["queue"], "Default")


def setUpModule():
    _setup_core_queue_and_timers()


class GuardsAndSiteRulesTests(unittest.TestCase):
    """Duplicate detection, disk-space reserve and per-site rules for queue downloads (item 8, 9, 11, 13)."""

    def setUp(self):
        from core.downloads import guards, siterules

        self.guards, self.siterules = guards, siterules
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.m = QueueManager(scheduler=SynchronousScheduler())
        self.m.max_concurrent = 5
        self.m.max_concurrent_per_domain = 5
        self.started = []
        starter = patch.object(self.m, "_start_worker", lambda item_id: self.started.append(item_id))
        starter.start()
        self.addCleanup(starter.stop)
        self.m.min_free_bytes = 0

    def test_adding_many_links_reads_history_once_and_normalizes_once_per_address(self):
        reads = []
        self.m.duplicate_policy = "skip"
        self.m.history_provider = lambda: reads.append(1) or []
        self.guards.normalize_url.cache_clear()
        for i in range(60):
            self.m.enqueue(f"https://bulk.test/f{i}.bin", {}, f"f{i}", str(self.tmp))
        self.assertEqual(len(reads), 1)
        info = self.guards.normalize_url.cache_info()
        self.assertLess(info.misses, 130)  # about one per address, not one per address per add

    def test_history_cache_expires_and_a_new_provider_is_read_at_once(self):
        calls = []
        self.m.duplicate_policy = "skip"
        self.m.history_cache_seconds = 0
        self.m.history_provider = lambda: calls.append(1) or []
        self.m.enqueue("https://one.test/a.bin", {}, "a", str(self.tmp))
        self.m.enqueue("https://one.test/b.bin", {}, "b", str(self.tmp))
        self.assertEqual(len(calls), 2)

    def test_normalize_ignores_tracking_scheme_and_www(self):
        n = self.guards.normalize_url
        self.assertEqual(
            n("https://www.Example.com/a/b/?utm_source=x&id=3&fbclid=9#frag"), n("http://example.com/a/b?id=3")
        )
        self.assertNotEqual(n("https://example.com/a?id=3"), n("https://example.com/a?id=4"))
        self.assertEqual(n("magnet:?xt=urn:btih:ABCDEF&dn=x"), n("magnet:?dn=y&xt=urn:btih:abcdef"))

    def test_find_duplicate_queue_history_and_file(self):
        g = self.guards
        done = self.tmp / "a.zip"
        done.write_bytes(b"x")
        history = [
            {"status": "Completed", "url": "https://h.test/a.zip", "file_path": str(done)},
            {"status": "Completed", "url": "https://h.test/gone.zip", "file_path": str(self.tmp / "gone.zip")},
        ]
        self.assertEqual(g.find_duplicate("https://h.test/a.zip?utm_x=1", history=history), "Already downloaded")
        self.assertEqual(g.find_duplicate("https://h.test/gone.zip", history=history), "")  # deleted: fetch again
        queue = {
            "i1": {"url": "https://h.test/q", "status": "Downloading"},
            "i2": {"url": "https://h.test/f", "status": "Failed"},
        }
        self.assertIn("queue", g.find_duplicate("https://h.test/q", queue_items=queue))
        self.assertEqual(g.find_duplicate("https://h.test/f", queue_items=queue), "")
        self.assertIn("name", g.find_duplicate("https://h.test/z", str(self.tmp), "a.zip"))
        out = g.duplicates_in(
            ["https://h.test/n", "https://h.test/n", "https://h.test/a.zip"], str(self.tmp), {}, history
        )
        self.assertEqual(list(out.values()), ["Listed twice", "Already downloaded"])

    def test_skip_policy_refuses_repeats_and_allow_flag_overrides(self):
        self.m.duplicate_policy = "skip"
        seen = []
        self.m.duplicate_skipped.connect(lambda url, reason: seen.append((url, reason)))
        first = self.m.enqueue("https://h.test/a", {}, "a", str(self.tmp))
        self.assertTrue(first)
        self.assertEqual(self.m.enqueue("https://h.test/a?utm_medium=z", {}, "a", str(self.tmp)), "")
        self.assertEqual(len(seen), 1)
        self.assertTrue(self.m.enqueue("https://h.test/a", {"_allow_duplicate": True}, "a", str(self.tmp)))
        self.assertEqual(len(self.m.queue_items), 2)

    def test_allow_policy_keeps_the_old_behaviour(self):
        self.m.enqueue("https://h.test/a", {}, "a", str(self.tmp))
        self.assertTrue(self.m.enqueue("https://h.test/a", {}, "a", str(self.tmp)))

    def test_history_provider_marks_a_finished_download(self):
        self.m.duplicate_policy = "skip"
        f = self.tmp / "d.bin"
        f.write_bytes(b"1")
        self.m.history_provider = lambda: [{"status": "Completed", "url": "https://h.test/d.bin", "file_path": str(f)}]
        self.assertEqual(self.m.enqueue("https://h.test/d.bin", {}, "d", str(self.tmp)), "")

    def test_disk_reserve_and_expected_size_hold_an_item(self):
        free = self.guards.free_bytes(self.tmp)
        self.m.min_free_bytes = free + 1  # more than is free
        item = self.m.enqueue("https://h.test/big", {}, "big", str(self.tmp))
        self.assertEqual(self.started, [])
        self.assertEqual(self.m.queue_items[item]["waiting_for"], "disk space")
        self.m.min_free_bytes = 1
        self.m._try_start_next()
        self.assertEqual(self.started, [item])
        self.assertNotIn("waiting_for", self.m.queue_items[item])
        self.m.min_free_bytes = 1  # an item that needs more than can be used
        big = self.m.enqueue("https://h.test/huge", {}, "huge", str(self.tmp), estimated_size_bytes=free * 2)
        self.assertNotIn(big, self.started)
        self.m.min_free_bytes = 0  # check off
        self.m._try_start_next()
        self.assertIn(big, self.started)

    def test_space_problem_messages(self):
        g = self.guards
        free = g.free_bytes(self.tmp)
        self.assertEqual(g.space_problem(self.tmp, 1, 0), "")
        self.assertIn("free", g.space_problem(self.tmp, None, free + 10))
        self.assertIn("needs about", g.space_problem(self.tmp, free * 3, 1))
        self.assertEqual(g.reserve_bytes("abc"), g.DEFAULT_RESERVE_MB * g.MB)

    def test_site_rules_match_the_most_specific_host(self):
        rules = [
            {"host": "*.cdn.test", "queue": "Wide"},
            {"host": "files.cdn.test", "queue": "Exact"},
            {"host": "other.test"},
        ]
        r = self.siterules.rule_for
        self.assertEqual(r("https://files.cdn.test/x", rules)["queue"], "Exact")
        self.assertEqual(r("https://a.cdn.test/x", rules)["queue"], "Wide")
        self.assertIsNone(r("https://cdn.test/x", rules))
        self.assertIsNone(r("not a url", rules))

    def test_site_rules_save_load_and_clean(self):
        path = self.tmp / "rules.json"
        self.assertTrue(
            self.siterules.save_rules(
                [
                    {
                        "host": " Example.COM ",
                        "folder": "/x",
                        "priority": "High",
                        "limit_kbps": "300",
                        "scan": "always",
                        "queue": "Q",
                    },
                    {"host": "example.com", "queue": "dupe"},
                    {"host": ""},
                    {"priority": "High"},
                    "junk",
                    {"host": "b.test", "priority": "Nope", "limit_kbps": -5, "scan": "sometimes"},
                ],
                path,
            )
        )
        loaded = self.siterules.load_rules(path)
        self.assertEqual(
            loaded[0],
            {
                "host": "example.com",
                "folder": "/x",
                "queue": "Q",
                "priority": "High",
                "limit_kbps": 300,
                "scan": "always",
            },
        )
        self.assertEqual(loaded[1], {"host": "b.test"})
        self.assertEqual(len(loaded), 2)
        path.write_text("not json")
        self.assertEqual(self.siterules.load_rules(path), [])

    def test_enqueue_applies_queue_priority_limit_and_scan_from_a_rule(self):
        self.m.site_rules_provider = lambda: [
            {"host": "h.test", "queue": "Slow", "priority": "High", "limit_kbps": 100, "scan": "never"}
        ]
        item = self.m.queue_items[self.m.enqueue("https://h.test/a", {}, "a", str(self.tmp))]
        self.assertEqual((item["queue"], item["priority"]), ("Slow", "High"))
        self.assertEqual(item["options"]["ratelimit"], 100 * 1024)
        self.assertEqual(item["options"]["_scan"], "never")
        explicit = self.m.queue_items[
            self.m.enqueue("https://h.test/b", {"ratelimit": 5}, "b", str(self.tmp), queue="Mine")
        ]
        self.assertEqual(
            (explicit["queue"], explicit["options"]["ratelimit"]), ("Mine", 5)
        )  # what the caller chose wins
        plain = self.m.queue_items[self.m.enqueue("https://other.test/a", {}, "c", str(self.tmp))]
        self.assertEqual(plain["queue"], "Default")

    def test_rule_folder_applies_to_built_jobs_unless_a_folder_was_chosen(self):
        from core.downloads.queue_manager import site_folder

        with patch.object(
            self.siterules, "load_rules", return_value=[{"host": "h.test", "folder": str(self.tmp / "site")}]
        ):
            self.assertEqual(site_folder("https://h.test/a.zip", self.tmp), self.tmp / "site")
            self.assertEqual(site_folder("https://h.test/a.zip", self.tmp, use_rules=False), self.tmp)
            self.assertEqual(site_folder("https://z.test/a.zip", self.tmp), self.tmp)

    def test_scan_override_never_skips_the_scan_and_always_forces_it(self):
        from core.processing import scanner

        item = {"file_path": str(self.tmp / "a.mp3"), "options": {"_scan": "never"}}
        self.m.scan_rules = {"mode": "All files", "delete": False}
        self.assertFalse(self.m._start_virus_scan("x", dict(item), "", False, 0.0))
        item["options"] = {"_scan": "always"}
        self.m.scan_rules = {"mode": "Off", "delete": False}
        with patch.object(scanner, "find_scanner", return_value=None):
            started = dict(item)
            self.assertTrue(self.m._start_virus_scan("x", started, "", False, 0.0) in (True, False))
            self.assertEqual(started.get("scan_status"), "unavailable")


def tearDownModule():
    """Delete every window and collect garbage while Qt is still alive, so nothing is torn down in an
    unpredictable order when the interpreter exits (that used to crash about one run in three)."""
    import gc

    app = QApplication.instance()
    if app is not None:
        for widget in list(app.topLevelWidgets()):
            widget.close()
            widget.deleteLater()
        app.processEvents()
        app.sendPostedEvents(None, 0)
    gc.collect()


if __name__ == "__main__":
    unittest.main()
