"""Persistence, storage and utilities (split out of test_queue_and_storage, E8).

- Persistence, stats analytics, diagnostics, update checker and small utility guards.
- History and queue state live in SQLite; old JSON files are imported once.
- Subscriptions and feeds.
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

_testkit.install_quiet_qt_handler()  # quiet Qt messages; imports also put src/ and src/ui on sys.path


import shutil
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, patch

from PySide6.QtWidgets import QApplication

from ui.toolkit import kit as motion
from ui.toolkit import kit as theme
from ui.toolkit import kit as ui_kit

app = None


def _setup_core_queue_and_timers():
    global app
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(theme.build_stylesheet("light"))
    ui_kit.set_theme("light")
    motion.reset_cache()


import json
import os
import sys
import zipfile
from datetime import UTC, datetime

from core import base as persistence
from core import base as timer
from core.base import SynchronousScheduler
from core.downloads.queue_manager import QueueManager
from core.processing import media as fc
from core.processing import media as ps


def _stored_queue_text(directory):
    """The queue state exactly as written to the database."""
    import contextlib
    import sqlite3

    with contextlib.closing(sqlite3.connect(str(Path(directory) / "mdu.sqlite3"))) as conn:
        return conn.execute("SELECT value FROM kv WHERE key='queue_state'").fetchone()[0]


class BatteryHoldTests(unittest.TestCase):
    def test_on_battery_reads_the_power_status(self):
        from core.utils import on_battery

        self.assertTrue(on_battery(lambda: 0))
        self.assertFalse(on_battery(lambda: 1))
        self.assertFalse(on_battery(lambda: 255))  # unknown is treated as plugged in
        self.assertFalse(on_battery(lambda: 1 / 0))  # a failing check never holds the queue

    def test_the_battery_hold_stops_the_queue_and_resume_all_overrides_it(self):
        m = QueueManager(scheduler=SynchronousScheduler())
        logs = []
        m.log.connect(logs.append)
        m.set_battery_hold(True)
        self.assertTrue(m.battery_hold)
        m.set_battery_hold(True)
        self.assertEqual(len(logs), 1)  # no repeat message
        m.resume_all()
        self.assertFalse(m.battery_hold)
        m.set_battery_hold(True)
        m.set_battery_hold(False)
        self.assertFalse(m.battery_hold)


class TmpPaths(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        for name, fname in (
            ("STATS_PATH", "stats.json"),
            ("DOWNLOAD_PROFILES_PATH", "dp.json"),
            ("QUEUE_STATE_PATH", "q.json"),
            ("HISTORY_PATH", "h.json"),
        ):
            p = patch.object(persistence, name, self.dir / fname)
            p.start()
            self.addCleanup(p.stop)


class UtilityGuardTests(unittest.TestCase):
    def test_nan_and_inf_durations_rejected(self):
        for bad in ("nan", "inf", "-inf"):
            for field in ("duration_min", "duration_max"):
                with self.assertRaises(ValueError):
                    ps.validate_filters(ps.PlaylistFilters(**{field: bad}), 5)

    def test_normal_durations_still_accepted(self):
        ps.validate_filters(ps.PlaylistFilters(duration_min="0", duration_max="3600.5"), 5)

    def test_non_numeric_height_does_not_crash(self):
        fmts = [
            {"format_id": "1", "height": "N/A", "ext": "mp4", "vcodec": "avc1", "acodec": "none"},
            {"format_id": "2", "height": 720, "ext": "mp4", "vcodec": "avc1", "acodec": "none"},
        ]
        self.assertEqual(fc.available_heights(fmts), [720])
        fc.container_choices(fmts, 720)  # must not raise

    def test_timers_accept_delete_later(self):
        for cls in (timer.PeriodicTimer, timer.OneShotTimer):
            t = cls(60, lambda: None, SynchronousScheduler())
            t.start()
            thread = t._thread
            t.deleteLater()
            thread.join(2)  # OneShotTimer.stop() does not join
            self.assertFalse(t.is_active())

    def test_analytics_limit_zero_is_empty_and_none_is_all(self):
        from core.downloads import services as sa

        entries = [
            {"website": "a", "success": True, "format": "mp4"},
            {"website": "b", "success": True, "format": "mkv"},
        ]
        for fn in (sa.by_website, sa.by_format):
            self.assertEqual(fn(entries, 0), [])
            self.assertEqual(len(fn(entries, None)), 2)
            self.assertEqual(len(fn(entries, 1)), 1)

    def test_gnome_animation_setting(self):
        from ui.toolkit.kit import _gnome_animations_disabled

        self.assertTrue(_gnome_animations_disabled("false\n"))
        self.assertFalse(_gnome_animations_disabled("true\n"))
        self.assertFalse(_gnome_animations_disabled(""))
        self.assertFalse(_gnome_animations_disabled("No such schema"))

    def test_stats_entry_cleaned(self):
        from core.base import _normalize_stats

        r = _normalize_stats({"history": [{"size": None, "duration": "x", "success": True}]})
        self.assertEqual(r["history"][0]["size"], 0)
        self.assertEqual(r["history"][0]["duration"], 0)
        from core.downloads.services import kpis, website_stats

        kpis(r["history"])
        website_stats(r["history"])


class DiagnosticsTests(unittest.TestCase):
    def test_redaction(self):
        from core.downloads.services import redact_log_text

        text = (
            "GET https://example.com/watch?v=abc&x=1 failed\n"
            r"saved C:\Users\haide\Videos\clip.mp4"
            "\n"
            "also /home/alice/Downloads/x.mp3 and /Users/bob/y"
        )
        out = redact_log_text(text)
        self.assertNotIn("example.com", out)
        self.assertNotIn("haide", out)
        self.assertNotIn("alice", out)
        self.assertNotIn("bob", out)
        self.assertIn("<url>", out)
        self.assertIn(r"C:\Users\<user>\Videos\clip.mp4", out)

    def test_bundle_contains_only_redacted_logs(self):
        from core.system import diagnostics_bundle as db

        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, True)
        log = d / "app.log"
        log.write_text("downloading https://secret.example/v/1 to /home/carol/Videos\n", encoding="utf-8")
        with patch.object(db, "_log_files", return_value=[log]):
            ok, _ = db.create_bundle(str(d / "bundle.zip"), {}, {})
        self.assertTrue(ok)
        with zipfile.ZipFile(d / "bundle.zip") as zf:
            text = zf.read("logs/app.log").decode()
        self.assertNotIn("secret.example", text)
        self.assertNotIn("carol", text)


class UpdateCheckerTests(unittest.TestCase):
    @staticmethod
    def _mixin(module):
        return module.UpdateCheckMixin

    def test_timezone_aware_timestamp_does_not_raise(self):
        from ui.window.controllers import update as update_checker

        stamp = datetime.now(UTC).isoformat()  # recent, with +00:00
        for name, key in (("_maybe_auto_check_app_update", "last_app_update_check"),):
            fake = MagicMock()
            fake.settings = {key: stamp}
            fake._auto_app_update_action.isChecked.return_value = True
            with patch.object(update_checker, "app_update_repo_configured", return_value=True, create=True):
                getattr(update_checker.UpdateController(fake), name)()  # must not raise TypeError


class PersistenceTests(TmpPaths):
    def test_total_time_survives_reload(self):
        persistence.update_stats(True, 100, 12.5, "a.com", "mp4")
        persistence.update_stats(True, 100, 7.25, "a.com", "mp4")
        self.assertAlmostEqual(persistence.load_stats()["total_time"], 19.75)
        self.assertEqual(persistence._normalize_stats({"total_time": True})["total_time"], 0)
        self.assertEqual(persistence._normalize_stats({"total_time": float("nan")})["total_time"], 0)

    def test_unserialisable_option_does_not_block_queue_save(self):
        items = {
            "1": {
                "id": "1",
                "url": "https://x/y",
                "title": "t",
                "status": "Queued",
                "options": {"match_filter": (lambda info: None), "format": "best"},
            }
        }
        self.assertTrue(persistence.save_queue_state(items, ["1"]))
        data = json.loads(_stored_queue_text(self.dir))
        saved = data["items"]["1"]
        self.assertNotIn("match_filter", json.dumps(saved))
        self.assertIn("best", json.dumps(saved))

    def test_export_scrub_and_ffmpeg_name(self):
        out = persistence.scrub_settings_for_export(
            {"raw_ydl_options": "--password x", "watch_folder_path": r"C:\Users\bob\w", "theme": "dark"}
        )
        self.assertEqual(out, {"theme": "dark"})
        from core.system import diagnostics_bundle as db

        src = Path(db.__file__).read_text(encoding="utf-8")
        self.assertIn("os.path.basename(_ff)", src)
        with patch("core.utils.find_ffmpeg", return_value=r"/home/bob/tools/ffmpeg"):
            text = db._versions_text() if hasattr(db, "_versions_text") else None
        if text is not None:
            self.assertNotIn("bob", text)

    def test_validate_settings_edges(self):
        base = persistence.validate_settings({"close_behavior": "tray_if_active"})
        self.assertEqual(base["close_behavior"], "tray_if_active")
        upd = persistence.validate_settings({"theme": "dark"}, base=base)
        self.assertEqual(upd["close_behavior"], "tray_if_active")
        explicit = persistence.validate_settings({"minimize_to_tray": False}, base=base)
        self.assertEqual(explicit["close_behavior"], "quit")
        inf = float("inf")
        v = persistence.validate_settings(
            {
                "per_site_speed_limits": {"a.com": inf},
                "per_site_request_delay_ms": {"a.com": inf},
                "bandwidth_schedules": [{"start": "01:00", "end": "02:00", "limit_kbps": inf}],
            }
        )
        self.assertEqual(v["per_site_speed_limits"], {})
        self.assertEqual(v["bandwidth_schedules"], [])
        from core.processing.media import duration_text

        self.assertTrue(duration_text(inf))
        keep = persistence.validate_settings({"accent_contrast": "bad"}, base={"accent_contrast": 0.4})
        self.assertAlmostEqual(keep["accent_contrast"], 0.4)

    def test_profiles_export_scrub_and_merge(self):
        from core.downloads import services as ce

        prof = {
            "id": "p1",
            "name": "One",
            "settings": {
                "proxy": "http://u:p@h:1",
                "post_download_command": "calc",
                "webhook_url": "https://hook/x",
                "raw_ydl_options": "--password x",
                "folder": r"C:\Users\bob",
                "media_type": "audio",
            },
        }
        persistence.save_download_profiles([prof])
        payload = ce.build_export_payload({"theme": "dark"})
        s = json.dumps(payload["download_profiles"])
        for secret in ("u:p@", "calc", "hook/x", "--password", "bob"):
            self.assertNotIn(secret, s)
        self.assertIn("audio", s)
        local = persistence.load_download_profiles()
        # empty / missing import keeps everything
        self.assertEqual(len(ce.merge_download_profiles(local, [])), 1)
        self.assertEqual(len(ce.merge_download_profiles(local, None)), 1)
        # same id replaces, new id is added, bad entries skipped, command stripped
        inc = [
            {"id": "p1", "name": "Renamed", "settings": {"media_type": "video", "post_download_command": "evil"}},
            {"id": "p2", "name": "Two", "settings": {"media_type": "audio"}},
            "junk",
            None,
        ]
        merged = ce.merge_download_profiles(local, inc)
        self.assertEqual([p["id"] for p in merged], ["p1", "p2"])
        self.assertEqual(merged[0]["name"], "Renamed")
        self.assertNotIn("post_download_command", merged[0]["settings"])

    def test_history_never_shows_empty_reason(self):
        from core.utils import translated_error_title

        for cat in (
            "timeout",
            "rate_limit",
            "http",
            "fragment",
            "drm",
            "age_restricted",
            "expired_url",
            "postprocessing",
            "network",
            "unknown",
        ):
            self.assertTrue(translated_error_title(cat), cat)

    def test_misc_guards(self):
        from core.processing.media import _csv_safe_cell

        self.assertTrue(_csv_safe_cell("\t=1+1").startswith("'"))
        self.assertTrue(_csv_safe_cell("\r=1").startswith("'"))
        (self.dir / "h.json").write_text(json.dumps([{"a": 1}, "x", None]), encoding="utf-8")
        self.assertEqual(persistence.load_history(), [{"a": 1}])
        from core.base import Event

        ev = Event()
        got = []
        ev.connect(lambda: 1 / 0)
        ev.connect(lambda: got.append(1))
        with self.assertLogs("core.events", "ERROR"):
            ev.emit()
        self.assertEqual(got, [1])
        from core.processing.media import _stream_bit_depth

        self.assertEqual(_stream_bit_depth({"pix_fmt": "yuvj420p"}), "8")
        from core.downloads.services import export_all

        bad = str(self.dir / "x.json")
        ok, _ = export_all({"theme": "dark"}, bad)
        self.assertTrue(ok and not os.path.exists(bad + ".tmp"))


class PersistenceFixTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_raw_option_secrets_not_persisted(self):
        from core import base as persistence
        from core.processing import media as raw_options

        opts = raw_options.parse(
            "--ap-username bob --ap-password hunter2 --geo-verification-proxy http://u:p@h:1 "
            "--extractor-args youtube:po_token=SECRET --extractor-args youtube:player_client=web"
        ).options
        with (
            patch.object(persistence, "QUEUE_STATE_PATH", self.dir / "q.json"),
            patch.object(persistence, "HISTORY_PATH", self.dir / "h.json"),
        ):
            items = {"1": {"id": "1", "url": "https://x/y", "title": "t", "status": "Queued", "options": opts}}
            self.assertTrue(persistence.save_queue_state(items, ["1"]))
        text = _stored_queue_text(self.dir)
        for secret in ("hunter2", "u:p@h", "SECRET", "bob"):
            self.assertNotIn(secret, text)
        self.assertIn("player_client", text)  # harmless extractor args survive

    def test_aware_timestamp_does_not_crash_range_filter(self):
        from core.downloads import services as sa

        e = [{"time": "2099-01-01T10:00:00+00:00", "success": True, "size": 1, "website": "a", "format": "mp4"}]
        self.assertEqual(len(sa.entries_in_range(e, 30)), 1)

    def test_flat_download_settings_are_scrubbed(self):
        from core import base as persistence

        out = persistence._scrub_download_settings({"proxy": "http://u:p@h", "cookie_file": "/c", "quality": "1080p"})
        self.assertEqual(out, {"quality": "1080p"})


class SubscriptionTests(unittest.TestCase):
    def _feed(self, *ids, **extra):
        return {
            "title": "Chan",
            "entries": [
                {"id": i, "url": f"https://v/{i}", "title": extra.get(i, f"Video {i}"), "duration": 600} for i in ids
            ],
        }

    def test_first_check_records_existing_without_announcing(self):
        from core.base import check_subscription, new_subscription

        sub = new_subscription("https://example.com/c/chan")
        sub, added = check_subscription(sub, fetch=lambda u, c: self._feed("c", "b", "a"), now=100)
        self.assertEqual(added, [])
        self.assertTrue(sub["initialized"])
        self.assertEqual(sorted(sub["seen"]), ["a", "b", "c"])
        self.assertEqual(sub["name"], "Chan")  # named from the feed on first success
        sub, added = check_subscription(sub, fetch=lambda u, c: self._feed("d", "c", "b", "a"), now=200)
        self.assertEqual([a["id"] for a in added], ["d"])
        self.assertEqual([p["id"] for p in sub["pending"]], ["d"])
        sub, added = check_subscription(sub, fetch=lambda u, c: self._feed("d", "c"), now=300)
        self.assertEqual(added, [])  # already seen / pending: not announced twice
        self.assertEqual(sub["found_total"], 1)

    def test_backfill_takes_most_recent_on_first_check(self):
        from core.base import check_subscription, new_subscription

        sub = new_subscription("https://example.com/c")
        sub["backfill"] = 2
        sub, added = check_subscription(sub, fetch=lambda u, c: self._feed("e", "d", "c", "b"), now=1)
        self.assertEqual([a["id"] for a in added], ["e", "d"])
        self.assertEqual(len(sub["seen"]), 4)

    def test_filters_and_filtered_ids_stay_seen(self):
        from core.base import check_subscription, new_subscription, passes_filters

        sub = new_subscription("https://example.com/c")
        sub["initialized"] = True
        sub["include"] = "tutorial, guide"
        sub["exclude"] = "trailer"
        sub["max_minutes"] = 20
        feed = {
            "entries": [
                {"id": "1", "url": "u1", "title": "Python Tutorial", "duration": 600},
                {"id": "2", "url": "u2", "title": "Vlog", "duration": 600},
                {"id": "3", "url": "u3", "title": "Tutorial trailer", "duration": 60},
                {"id": "4", "url": "u4", "title": "Long guide", "duration": 3600},
                {"id": "5", "url": "u5", "title": "Guide, no length known"},
            ]
        }
        sub, added = check_subscription(sub, fetch=lambda u, c: feed, now=5)
        self.assertEqual([a["id"] for a in added], ["1", "5"])
        self.assertEqual(sorted(sub["seen"]), ["1", "2", "3", "4", "5"])
        self.assertFalse(passes_filters({"min_minutes": 5}, {"title": "x", "duration": 60}))

    def test_errors_are_recorded_and_retried_sooner(self):
        from core.base import check_subscription, is_due, new_subscription

        sub = new_subscription("https://example.com/c")
        sub["interval_hours"] = 24

        def boom(u, c):
            raise RuntimeError("ERROR: Unable to download webpage\nmore detail")

        sub, added = check_subscription(sub, fetch=boom, now=1000)
        self.assertEqual((added, sub["last_error"]), ([], "Unable to download webpage"))
        self.assertFalse(is_due(sub, 1000 + 600))
        self.assertTrue(is_due(sub, 1000 + 3600))  # a failed check retries within the hour
        ok, _ = check_subscription(sub, fetch=lambda u, c: self._feed("a"), now=5000)
        self.assertEqual(ok["last_error"], "")
        self.assertFalse(is_due(ok, 5000 + 3600))
        self.assertTrue(is_due(ok, 5000 + 24 * 3600))

    def test_due_rules_and_disabled(self):
        from core.base import is_due, new_subscription

        sub = new_subscription("https://example.com/c")
        self.assertTrue(is_due(sub, 10))  # never checked
        sub["enabled"] = False
        self.assertFalse(is_due(sub, 10**9))

    def test_normalize_and_storage(self):
        import os
        import tempfile
        from unittest.mock import patch

        import core.base as subs

        self.assertIsNone(subs.normalize_subscription({"url": "ftp://x"}))
        self.assertIsNone(subs.normalize_subscription("x"))
        s = subs.normalize_subscription(
            {
                "url": "https://a/b",
                "interval_hours": 9999,
                "mode": "x",
                "seen": ["1", None, "2"],
                "pending": [{"id": 1}, {"id": 2, "url": "u"}],
            }
        )
        self.assertEqual((s["interval_hours"], s["mode"], s["seen"]), (168, "notify", ["1", "2"]))
        self.assertEqual([p["id"] for p in s["pending"]], ["2"])
        dup = [{"url": "https://a", "id": "x"}, {"url": "https://b", "id": "x"}]
        self.assertEqual(len(subs.normalize_subscriptions(dup)), 1)
        path = os.path.join(tempfile.mkdtemp(), "subs.json")
        with patch.object(subs, "SUBSCRIPTIONS_PATH", path):
            self.assertEqual(subs.load_subscriptions(), [])
            self.assertTrue(subs.save_subscriptions([subs.new_subscription("https://a/b", "A")]))
            self.assertEqual(subs.load_subscriptions()[0]["name"], "A")
            Path(path).write_text("{not json")
            self.assertEqual(subs.load_subscriptions(), [])

    def test_feed_flattening_skips_channel_tabs(self):
        from core.base import _flatten

        feed = [
            {"ie_key": "YoutubeTab", "id": "tab"},
            {"entries": [{"id": "v1"}, {"id": "v2", "ie_key": "Youtube"}]},
            "junk",
            {"id": "v3"},
        ]
        self.assertEqual([e["id"] for e in _flatten(feed)], ["v1", "v2", "v3"])


import gc
import warnings

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))


from core import base


class Storage(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        for name, file in (("HISTORY_PATH", "h.json"), ("QUEUE_STATE_PATH", "q.json")):
            p = patch.object(base, name, self.dir / file)
            p.start()
            self.addCleanup(p.stop)

    def test_round_trip_keeps_order_and_content(self):
        rows = [{"id": str(i), "title": f"t{i}", "url": f"https://x/{i}", "status": "Completed"} for i in range(5)]
        self.assertTrue(base.save_history(rows))
        self.assertEqual(base.load_history(), rows)

    def test_more_than_the_old_thousand_entry_cap_survives(self):
        rows = [{"id": str(i), "title": "t"} for i in range(2500)]
        base.save_history(rows)
        self.assertEqual(len(base.load_history()), 2500)

    def test_limit_keeps_newest(self):
        with patch.object(base, "HISTORY_LIMIT_ROWS", 3):
            base.save_history([{"id": str(i)} for i in range(10)])
            self.assertEqual([e["id"] for e in base.load_history()], ["7", "8", "9"])
            base.append_history({"id": "10"})
            self.assertEqual([e["id"] for e in base.load_history()], ["8", "9", "10"])

    def test_legacy_json_is_imported_once_and_kept_as_backup(self):
        legacy = [{"id": "a", "title": "old"}, "junk", {"id": "b"}]
        (self.dir / "h.json").write_text(json.dumps(legacy), encoding="utf-8")
        self.assertEqual([e["id"] for e in base.load_history()], ["a", "b"])
        self.assertTrue((self.dir / "h.json.migrated").exists())
        self.assertFalse((self.dir / "h.json").exists())
        base.save_history([{"id": "z"}])
        (self.dir / "h.json").write_text(json.dumps(legacy), encoding="utf-8")  # a stale copy must not come back
        self.assertEqual([e["id"] for e in base.load_history()], ["z"])

    def test_deleting_everything_stays_empty(self):
        base.save_history([{"id": "a"}])
        base.save_history([])
        self.assertEqual(base.load_history(), [])

    def test_concurrent_appends_lose_nothing(self):
        results = []

        def work(n):
            for i in range(20):
                results.append(base.append_history({"id": f"{n}-{i}"}))

        threads = [threading.Thread(target=work, args=(n,)) for n in range(4)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertTrue(all(results))
        self.assertEqual(len(base.load_history()), 80)

    def test_concurrent_saves_and_appends_never_fail(self):
        results = []

        def appender():
            for i in range(25):
                results.append(base.append_history({"id": f"a{i}"}))

        def saver():
            for i in range(10):
                results.append(base.save_history([{"id": f"s{i}"}]))

        threads = [threading.Thread(target=appender) for _ in range(3)] + [threading.Thread(target=saver)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertTrue(all(results))

    def test_setup_reporting_locked_is_retried_not_lost(self):
        import sqlite3

        real, calls = base._init_connection, []

        def flaky(conn, write):
            calls.append(1)
            if len(calls) <= 3:
                raise sqlite3.OperationalError("database is locked")
            return real(conn, write)

        with patch.object(base, "_init_connection", flaky):
            self.assertTrue(base.append_history({"id": "x"}))
        self.assertGreater(len(calls), 3)
        self.assertEqual([e["id"] for e in base.load_history()], ["x"])

    def test_no_connection_is_left_open(self):
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", ResourceWarning)
            base.save_history([{"id": "a"}])
            base.load_history()
            base.append_history({"id": "b"})
            base._store_queue_state({"schema_version": base.QUEUE_STATE_SCHEMA_VERSION, "items": {}, "pending": []})
            base.load_queue_state()
            (self.dir / "mdu.sqlite3").write_bytes(b"not a database" * 50)  # the open-then-fail path
            base.load_history()
            gc.collect()
        self.assertEqual([str(w.message) for w in caught if issubclass(w.category, ResourceWarning)], [])

    def test_queue_state_round_trip_and_clear(self):
        self.assertIsNone(base.load_queue_state())
        state = {
            "schema_version": base.QUEUE_STATE_SCHEMA_VERSION,
            "items": {"item1": {"url": "u", "options": {}}},
            "pending": [],
        }
        base._store_queue_state(state)
        loaded = base.load_queue_state()
        self.assertEqual(loaded["items"]["item1"]["url"], "u")
        base.clear_queue_state()
        self.assertIsNone(base.load_queue_state())

    def test_queue_state_legacy_json_import(self):
        state = {
            "schema_version": base.QUEUE_STATE_SCHEMA_VERSION,
            "items": {"item1": {"url": "u", "options": {}}},
            "pending": [],
        }
        (self.dir / "q.json").write_text(json.dumps(state), encoding="utf-8")
        self.assertEqual(base.load_queue_state()["items"]["item1"]["url"], "u")
        self.assertTrue((self.dir / "q.json.migrated").exists())

    def test_corrupt_database_does_not_crash(self):
        (self.dir / "mdu.sqlite3").write_bytes(b"not a database" * 50)
        self.assertEqual(base.load_history(), [])
        self.assertIsNone(base.load_queue_state())


class DatabaseRepairTests(unittest.TestCase):
    def setUp(self):
        import tempfile

        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(__import__("shutil").rmtree, self.tmp, True)
        patcher = patch.object(base, "HISTORY_PATH", self.tmp / "history.json")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_healthy_database_passes_and_missing_one_is_fine(self):
        self.assertTrue(base.check_database()["ok"])
        base.append_history({"id": "a", "date": "2026-01-01", "status": "done", "url": "u", "title": "t"})
        report = base.check_database()
        self.assertTrue(report["ok"])
        self.assertEqual(report["history_rows"], 1)

    def test_damaged_database_is_reported_and_rebuilt_keeping_readable_rows(self):
        for i in range(300):
            base.append_history(
                {"id": str(i), "date": "2026-01-01", "status": "done", "url": f"u{i}", "title": "t" * 200}
            )
        path = base._db_path()
        data = bytearray(path.read_bytes())
        data[len(data) // 2 : len(data) // 2 + 4096] = b"\x00" * 4096  # wreck the middle of the file
        path.write_bytes(bytes(data))
        for side in ("-wal", "-shm"):
            Path(str(path) + side).unlink(missing_ok=True)
        self.assertFalse(base.check_database()["ok"])
        result = base.rebuild_database()
        self.assertTrue(result["ok"])
        self.assertTrue(Path(result["backup"]).exists())
        self.assertTrue(base.check_database()["ok"])
        self.assertEqual(len(base.load_history()), result["kept_history"])
        self.assertGreater(result["kept_history"], 0)


class DatabaseCliTests(unittest.TestCase):
    def test_db_check_and_rebuild_switches(self):
        import io
        from contextlib import redirect_stdout

        from core.system.integration import cli_main

        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        with patch.object(base, "HISTORY_PATH", tmp / "history.json"):
            base.append_history({"id": "a", "date": "d", "status": "done", "url": "u", "title": "t"})
            for flag in ("--db-check", "--db-rebuild"):
                out = io.StringIO()
                with redirect_stdout(out):
                    self.assertEqual(cli_main([flag]), 0)
                self.assertTrue(out.getvalue().strip())
            self.assertEqual(len(base.load_history()), 1)


def setUpModule():
    _setup_core_queue_and_timers()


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
