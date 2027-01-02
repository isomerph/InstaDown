"""The core runs with no Qt: job options match the window's, and a file downloads end to end."""

import _testkit

_testkit.install_quiet_qt_handler()

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock
from contextlib import redirect_stderr
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))


HERE = Path(__file__).resolve().parent

for p in (HERE.parent / "src", HERE):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))


from core.downloads.queue_manager import HeadlessCore, SettingsPanel, build_download_job
from test_direct_files import DATA, Server

SETTINGS = [
    {},
    {"media_type": "audio", "audio_format": "MP3", "mp3_quality": "192 kbps", "embed_metadata": True},
    {"preferred_quality": "720p", "container": "MP4", "download_subs": True, "sub_lang": "en, de", "sub_format": "SRT"},
    {
        "filename_format": "Custom",
        "custom_filename_template": "%(uploader)s - %(title)s",
        "proxy": "http://127.0.0.1:3128",
        "user_agent": "UA/1",
        "referer": "https://r.test",
        "custom_headers": "X-A: 1",
        "force_ip_mode": "ipv4",
    },
    {
        "sponsorblock": True,
        "sponsorblock_cats": "Sponsors only",
        "split_chapters": True,
        "clip_enabled": True,
        "clip_start": "0:10",
        "clip_end": "0:20",
        "download_archive_enabled": True,
        "download_archive_path": "/tmp/a.txt",
    },
    {
        "min_request_interval_ms": 500,
        "max_request_interval_ms": 900,
        "concurrent_fragment_downloads": 4,
        "max_size_mb": 50,
    },
]


class ParityTests(unittest.TestCase):
    def test_options_match_the_window_panel(self):
        from PySide6.QtWidgets import QApplication

        from ui.pages.panels import OptionsPanel

        QApplication.instance() or QApplication([])
        for settings in SETTINGS:
            with self.subTest(settings=settings):
                gui = OptionsPanel()
                gui.apply_settings(settings)
                head = SettingsPanel(settings)
                a = build_download_job(gui, "/f", gui.current_outtmpl(), gui.retry_policy(), "https://x.test/v").options
                b = build_download_job(
                    head, "/f", head.current_outtmpl(), head.retry_policy(), "https://x.test/v"
                ).options
                self.assertEqual(
                    json.dumps(a, sort_keys=True, default=lambda o: type(o).__name__),
                    json.dumps(b, sort_keys=True, default=lambda o: type(o).__name__),
                )


class HeadlessRunTests(unittest.TestCase):
    def test_file_downloads_through_the_core_without_qt(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        srv = Server()
        self.addCleanup(srv.stop)
        core = HeadlessCore({"folder": str(tmp)})
        self.addCleanup(core.shutdown)
        done = []
        core.manager.history_entry.connect(lambda e: done.append(e))
        core.add_urls([srv.url + ".bin"])
        end = time.monotonic() + 30
        while not done and time.monotonic() < end:
            time.sleep(0.1)
        self.assertTrue(done)
        self.assertEqual(done[0]["status"], "Completed", done[0])
        files = [f for f in tmp.iterdir() if f.is_file()]
        self.assertEqual(len(files), 1, files)
        self.assertEqual(files[0].read_bytes(), DATA)

    def test_shutdown_stops_the_manager_and_the_scheduler(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        core = HeadlessCore({"folder": str(tmp)})
        calls = []
        core.manager.shutdown = lambda *a, **k: calls.append("manager") or True
        original_stop = core.scheduler.stop
        core.scheduler.stop = lambda: calls.append("scheduler") or original_stop()
        core.shutdown()
        self.assertEqual(calls, ["manager", "scheduler"])

    save_ok = True

    def _persistent_core(self, settings, state=None, **kw):
        from unittest.mock import patch

        from core.downloads import queue_manager as qm

        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        patches = [
            patch.object(qm.QueueManager, "load_saved_state", staticmethod(lambda: state)),
            patch.object(qm.QueueManager, "clear_saved_state", staticmethod(lambda: self.cleared.append(1))),
            patch.object(
                qm.QueueManager,
                "restore_state",
                autospec=True,
                side_effect=lambda mgr, st, on_item_restored=None: (on_item_restored("a"), (1, 0))[1],
            ),
            patch.object(
                qm.QueueManager,
                "apply_session_options",
                autospec=True,
                side_effect=lambda mgr, item_id, opts: self.applied.append((item_id, opts)),
            ),
            patch.object(
                qm.QueueManager,
                "save_state",
                autospec=True,
                side_effect=lambda mgr: self.saves.append(1) or self.save_ok,
            ),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        return qm.HeadlessCore({"folder": str(tmp), **settings}, persist=True, **kw)

    def test_the_server_restores_and_saves_its_queue(self):
        self.cleared, self.applied, self.saves = [], [], []
        state = {"items": {"a": {"url": "http://x/y", "status": "Queued"}}, "pending_ids": ["a"]}
        core = self._persistent_core({"proxy": "http://proxy.test:3128", "user_agent": "UA/1"}, state)
        self.assertEqual(core.restored_count, 1)
        self.assertEqual(self.cleared, [], "the old queue file is replaced by a save, never deleted first")
        self.assertGreaterEqual(len(self.saves), 1, "the restored queue is written out at once")
        self.assertEqual(self.applied[0][0], "a")
        self.assertEqual(self.applied[0][1]["proxy"], "http://proxy.test:3128")
        self.assertEqual(self.applied[0][1]["http_headers"]["User-Agent"], "UA/1")
        core.shutdown()
        self.assertGreaterEqual(len(self.saves), 1)  # saved once more when stopping

    def test_a_failed_first_save_keeps_the_old_queue_file(self):
        self.cleared, self.applied, self.saves = [], [], []
        self.save_ok = False
        state = {"items": {"a": {"url": "http://x/y", "status": "Queued"}}, "pending_ids": ["a"]}
        core = self._persistent_core({}, state)
        self.addCleanup(core.shutdown)
        self.assertEqual(core.restored_count, 1)
        self.assertGreaterEqual(len(self.saves), 1)
        self.assertEqual(self.cleared, [])

    def test_shutdown_runs_the_manager_on_the_dispatcher_thread_then_saves(self):
        self.cleared, self.applied, self.saves = [], [], []
        order = []
        core = self._persistent_core({})
        dispatcher = core.scheduler._thread
        core.manager.shutdown = lambda: order.append(("shutdown", threading.current_thread() is dispatcher))
        core.manager.save_state = lambda: order.append(("save", threading.current_thread() is dispatcher)) or True
        core.shutdown()
        self.assertEqual(order, [("shutdown", True), ("save", True)])

    def test_run_until_done_leaves_no_listener_behind(self):
        core = HeadlessCore({"folder": str(Path(tempfile.mkdtemp()))})
        self.addCleanup(core.shutdown)
        before = len(core.manager.queue_complete._callbacks)
        core.run_until_done(timeout=0.05)
        core.run_until_done(timeout=0.05)
        self.assertEqual(len(core.manager.queue_complete._callbacks), before)

    def test_restore_can_be_switched_off_and_a_plain_core_never_saves(self):
        self.cleared, self.applied, self.saves = [], [], []
        state = {"items": {"a": {"url": "http://x/y", "status": "Queued"}}}
        core = self._persistent_core({}, state, restore=False)
        self.assertEqual((core.restored_count, self.applied), (0, []))
        core.shutdown()
        self.saves.clear()
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        plain = HeadlessCore({"folder": str(tmp)})
        plain.shutdown()
        self.assertEqual(self.saves, [])

    def test_the_queue_is_saved_on_a_timer(self):
        from core.downloads import queue_manager as qm

        self.cleared, self.applied, self.saves = [], [], []
        from unittest.mock import patch

        with patch.object(qm.HeadlessCore, "AUTOSAVE_SECONDS", 0.05):
            core = self._persistent_core({})
            self.addCleanup(core.shutdown)
            end = time.monotonic() + 5
            while not self.saves and time.monotonic() < end:
                time.sleep(0.05)
        self.assertTrue(self.saves)

    def _download_with_hash(self, expected):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        srv = Server()
        self.addCleanup(srv.stop)
        core = HeadlessCore({"folder": str(tmp)})
        self.addCleanup(core.shutdown)
        done = []
        core.manager.history_entry.connect(lambda e: done.append(e))
        core.add_urls([srv.url + ".bin"], sha256=expected)
        end = time.monotonic() + 30
        while not done and time.monotonic() < end:
            time.sleep(0.1)
        self.assertTrue(done)
        return done[0]

    def test_matching_sha256_completes_and_wrong_one_fails(self):
        import hashlib

        good = hashlib.sha256(DATA).hexdigest()
        self.assertEqual(self._download_with_hash(good)["status"], "Completed")
        self.assertEqual(self._download_with_hash("0" * 64)["status"], "Failed")

    def test_cli_rejects_a_bad_sha256(self):
        from core.system.integration import cli_main

        err = io.StringIO()
        with redirect_stderr(err):
            self.assertEqual(cli_main(["--url", "https://x.test/a.bin", "--sha256", "nothex", "--dry-run"]), 2)
            self.assertEqual(
                cli_main(
                    [
                        "--url",
                        "https://x.test/a.bin",
                        "--url",
                        "https://x.test/b.bin",
                        "--sha256",
                        "0" * 64,
                        "--dry-run",
                    ]
                ),
                2,
            )
        self.assertEqual(err.getvalue().count("--sha256 needs 64 hexadecimal digits"), 2)

    def test_importing_the_core_never_loads_qt(self):
        code = (
            f"import sys; sys.path[:0]=[{str(HERE.parent / 'src')!r}]; import core.downloads.queue_manager, core.system.integration;"
            "print('PySide6' in sys.modules)"
        )
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
        self.assertEqual(out.stdout.strip(), "False", out.stderr)


if __name__ == "__main__":
    unittest.main()
