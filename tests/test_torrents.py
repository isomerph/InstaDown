"""BitTorrent engine tests: settings, block lists, torrent creation, a real loopback transfer, controls and fast-resume.

The local API and CLI are in test_torrents_api.py, the page and dialogs in test_torrents_ui.py."""

import hashlib
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))


from core.downloads import torrent as T  # noqa: E402
from torrent_support import ATOM_SAMPLE, LOCAL, RSS_SAMPLE, read_when_flushed, wait_for  # noqa: E402


class SettingsTests(unittest.TestCase):
    def test_defaults_and_clamping(self):
        s = T.normalize_settings(
            {
                "listen_port": 99999,
                "download_limit": -5,
                "encryption": "nonsense",
                "ratio_limit": "abc",
                "dht": "off",
                "alt_speed_start": "25:99",
                "unknown": 1,
            }
        )
        self.assertEqual(s["listen_port"], 65535)
        self.assertEqual(s["download_limit"], 0)
        self.assertEqual(s["encryption"], "prefer")
        self.assertEqual(s["ratio_limit"], 2.0)
        self.assertIs(s["dht"], False)
        self.assertEqual(s["alt_speed_start"], "")
        self.assertNotIn("unknown", s)
        self.assertEqual(T.normalize_settings(None), T.DEFAULTS)
        self.assertEqual(T.normalize_settings(s), s)  # idempotent

    def test_mapping_to_libtorrent_units(self):
        pack = T.to_libtorrent(
            {
                "download_limit": 100,
                "upload_limit": 20,
                "encryption": "require",
                "proxy_type": "socks5",
                "listen_port": 7000,
                "use_ipv6": False,
                "max_connections": 0,
                "network_interface": "",
            }
        )
        self.assertEqual(pack["download_rate_limit"], 100 * 1024)
        self.assertEqual(pack["upload_rate_limit"], 20 * 1024)
        self.assertEqual(pack["out_enc_policy"], 0)  # forced
        self.assertEqual(pack["proxy_type"], 2)
        self.assertEqual(pack["listen_interfaces"], "0.0.0.0:7000")
        self.assertGreater(pack["connections_limit"], 1000)  # 0 means unlimited

    def test_alternative_speed_uses_the_alt_limits_and_the_schedule(self):
        pack = T.to_libtorrent({"download_limit": 100, "alt_download_limit": 7, "alt_speed_enabled": True})
        self.assertEqual(pack["download_rate_limit"], 7 * 1024)
        sched = {
            "alt_speed_schedule": True,
            "alt_speed_days": "weekdays",
            "alt_speed_start": "08:00",
            "alt_speed_end": "17:00",
        }
        self.assertTrue(T.effective_alt_speed(sched, datetime(2026, 11, 18, 9, 0)))  # a Wednesday
        self.assertFalse(T.effective_alt_speed(sched, datetime(2026, 11, 18, 18, 0)))
        self.assertFalse(T.effective_alt_speed(sched, datetime(2026, 11, 21, 9, 0)))  # a Saturday


class OldDefaultsTests(unittest.TestCase):
    def test_saved_old_defaults_move_to_the_new_ones_but_chosen_values_stay(self):
        got = T.upgrade_old_defaults(
            {"max_connections": 200, "max_uploads": 8, "file_pool_size": 40, "upload_limit": 5}
        )
        self.assertEqual((got["max_connections"], got["max_uploads"], got["file_pool_size"]), (500, 20, 100))
        self.assertEqual(got["upload_limit"], 5)
        kept = T.upgrade_old_defaults({"max_connections": 150, "max_uploads": 6})
        self.assertEqual((kept["max_connections"], kept["max_uploads"]), (150, 6))


class IpFilterTests(unittest.TestCase):
    def test_formats(self):
        text = "# comment\n1.2.3.4-1.2.3.9\n001.002.003.000 - 001.002.003.255 , 000 , Name\nSome Name:5.5.5.0-5.5.5.255\n10.0.0.0/24\n9.9.9.9\nnot an address\n"
        self.assertEqual(
            T.parse_ip_filter(text),
            [
                ("1.2.3.4", "1.2.3.9"),
                ("1.2.3.0", "1.2.3.255"),
                ("5.5.5.0", "5.5.5.255"),
                ("10.0.0.0", "10.0.0.255"),
                ("9.9.9.9", "9.9.9.9"),
            ],
        )

    def test_reversed_range_is_dropped(self):
        self.assertEqual(T.parse_ip_filter("9.9.9.9-1.1.1.1"), [])


class PatternTests(unittest.TestCase):
    def test_skip_matches_names_and_paths_case_insensitively(self):
        self.assertTrue(T.skip_matches("*.EXE", "Game/setup.exe"))
        self.assertTrue(T.skip_matches("*russian*", "Game/Data/Russian.pak"))
        self.assertTrue(T.skip_matches("# x\n\ngame/data/*", "Game/Data/a.pak") is True)
        self.assertFalse(T.skip_matches("*.exe", "Game/readme.txt"))
        self.assertFalse(T.skip_matches("", "a.bin"))

    def test_label_folder_lookup(self):
        mapping = 'Games = D:/Games\n  movies="E:/Films"\nbroken'
        self.assertEqual(T.label_folder(mapping, "games"), "D:/Games")
        self.assertEqual(T.label_folder(mapping, " Movies "), "E:/Films")
        self.assertEqual(T.label_folder(mapping, "broken"), "")
        self.assertEqual(T.label_folder(mapping, ""), "")


class ProxyIsHonouredTests(unittest.TestCase):
    """RSS polling and .torrent fetching use the proxy chosen in the options panel instead of connecting directly."""

    def setUp(self):
        from core.net import netpolicy

        self.netpolicy = netpolicy
        self.addCleanup(netpolicy.set_default_proxy, "")

    def opener_used(self, call):
        import urllib.request

        seen = {}

        def fake_open(opener, request, *args, **kwargs):
            seen["proxies"] = [h.proxies for h in opener.handlers if isinstance(h, urllib.request.ProxyHandler)]
            raise OSError("stop here")

        with unittest.mock.patch.object(urllib.request.OpenerDirector, "open", fake_open):
            try:
                call()
            except Exception:  # noqa: BLE001
                pass
        return seen.get("proxies")

    def test_feed_requests_go_through_the_proxy(self):
        from core.net import rss

        self.netpolicy.set_default_proxy("http://127.0.0.1:9")
        self.assertEqual(
            self.opener_used(lambda: rss.fetch_feed("https://feeds.example/rss")),
            [{"http": "http://127.0.0.1:9", "https": "http://127.0.0.1:9"}],
        )

    def test_torrent_file_requests_go_through_the_proxy(self):
        self.netpolicy.set_default_proxy("http://127.0.0.1:9")
        engine = T.TorrentEngine.__new__(T.TorrentEngine)
        self.assertEqual(
            self.opener_used(lambda: engine._fetch_torrent("https://t.example/a.torrent")),
            [{"http": "http://127.0.0.1:9", "https": "http://127.0.0.1:9"}],
        )

    def test_no_proxy_means_no_proxy_handler(self):
        from core.net import rss

        self.netpolicy.set_default_proxy("")
        used = self.opener_used(lambda: rss.fetch_feed("https://feeds.example/rss"))
        self.assertNotIn({"http": "http://127.0.0.1:9", "https": "http://127.0.0.1:9"}, used)  # only the system's own


class RssCoreTests(unittest.TestCase):
    def setUp(self):
        from core.net import rss

        self.rss = rss
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def feed(self, **extra):
        return self.rss.clean_feed({"url": "https://f.example/rss", "name": "f", **extra})

    def test_parse_rss_and_atom_and_refuse_entities(self):
        items = self.rss.parse_feed(RSS_SAMPLE)
        self.assertEqual([i["title"] for i in items], ["Show S01E01 1080p", "Show S01E02 720p"])
        self.assertEqual(items[0]["link"], "https://x.example/a.torrent")
        self.assertTrue(items[1]["link"].startswith("magnet:?xt=urn:btih:"))
        self.assertEqual(self.rss.parse_feed(ATOM_SAMPLE)[0]["link"], "https://y.example/one.torrent")
        with self.assertRaises(self.rss.FeedError):
            self.rss.parse_feed(b'<!DOCTYPE x [<!ENTITY a "aaaa">]><rss><channel/></rss>')
        with self.assertRaises(self.rss.FeedError):
            self.rss.parse_feed(b"not xml")

    def test_patterns(self):
        feed = self.feed(include="1080p\nS02*", exclude="*cam*")
        self.assertTrue(self.rss.matches(feed, "Show S01E01 1080p"))
        self.assertTrue(self.rss.matches(feed, "S02 pack"))
        self.assertFalse(self.rss.matches(feed, "Show 720p"))
        self.assertFalse(self.rss.matches(feed, "Show 1080p CAM release"))
        self.assertTrue(self.rss.matches(self.feed(), "anything"))

    def test_first_check_only_marks_items_seen_then_new_ones_are_added(self):
        feed = self.feed(include="1080p")
        self.assertEqual(self.rss.check_feed(feed, lambda url: RSS_SAMPLE), [])  # back catalogue is not added
        self.assertEqual(len(feed["seen"]), 2)
        newer = RSS_SAMPLE.replace(
            b"</channel>",
            b"<item><title>Show S01E03 1080p</title><guid>g4</guid>"
            b'<enclosure url="https://x.example/c.torrent"/></item></channel>',
        )
        fresh = self.rss.check_feed(feed, lambda url: newer)
        self.assertEqual([i["title"] for i in fresh], ["Show S01E03 1080p"])
        self.assertEqual(self.rss.check_feed(feed, lambda url: newer), [])  # not added twice
        every = self.feed(add_existing=True)
        self.assertEqual(len(self.rss.check_feed(every, lambda url: RSS_SAMPLE)), 2)

    def test_errors_are_recorded_and_due_follows_the_interval(self):
        feed = self.feed(interval_min=10)

        def boom(url):
            raise self.rss.FeedError("down")

        self.assertEqual(self.rss.check_feed(feed, boom, now=1000.0), [])
        self.assertEqual(feed["last_error"], "down")
        self.assertFalse(self.rss.due(feed, now=1000.0 + 599))
        self.assertTrue(self.rss.due(feed, now=1000.0 + 600))
        self.assertFalse(self.rss.due({**feed, "enabled": False}, now=99999.0))
        self.assertIsNone(self.rss.clean_feed({"url": "ftp://x"}))
        self.assertEqual(self.feed(interval_min=1)["interval_min"], self.rss.MIN_INTERVAL)

    def test_saved_state_does_not_undo_edits_made_while_checking(self):
        path = self.tmp / "rss.json"
        feed = self.feed(id="one")
        self.rss.save_feeds([feed], path)
        checked = self.rss.load_feeds(path)
        self.rss.save_feeds([{**feed, "name": "renamed"}], path)  # edited during the check
        checked[0]["seen"], checked[0]["last_checked"] = ["x"], 5.0
        self.rss.save_state(checked, path)
        latest = self.rss.load_feeds(path)[0]
        self.assertEqual((latest["name"], latest["seen"], latest["last_checked"]), ("renamed", ["x"], 5.0))


class MagnetTests(unittest.TestCase):
    def test_info_hash_extraction(self):
        h = "ab" * 20
        self.assertEqual(T.magnet_info_hash(f"magnet:?xt=urn:btih:{h.upper()}&dn=x"), h)
        self.assertEqual(T.magnet_info_hash("magnet:?dn=x"), "")
        self.assertTrue(T.is_magnet(" MAGNET:?xt=urn:btih:" + h))
        self.assertFalse(T.is_magnet("https://example.com/a.torrent"))


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.engines = []
        self.src = self.tmp / "share"
        self.src.mkdir()
        self.payload = os.urandom(2 * 1024 * 1024)
        (self.src / "a.bin").write_bytes(self.payload)
        (self.src / "b.bin").write_bytes(os.urandom(512 * 1024))
        self.torrent = self.tmp / "share.torrent"
        self.info = T.create_torrent(
            str(self.src), str(self.torrent), comment="test", trackers=["http://127.0.0.1:9/announce"]
        )

    def engine(self, name, **extra):
        e = T.TorrentEngine(self.tmp / name, {**LOCAL, **extra})
        self.engines.append(e)
        self.addCleanup(e.shutdown, 3.0)
        return e

    def seeder(self):
        seed = self.engine("seed")
        sid = seed.add(str(self.torrent), str(self.tmp))
        wait_for([seed], sid, {"Seeding", "Completed"})
        return seed, sid

    def test_tracker_labels_set_the_label_and_its_folder(self):
        self.assertEqual(T.tracker_label("127.0.0.1 = Local\nother.org = X", ["http://127.0.0.1:9/announce"]), "Local")
        self.assertEqual(T.tracker_label("nope.org = X", ["http://127.0.0.1:9/announce"]), "")
        self.assertEqual(T.tracker_label("", ["http://a"]), "")
        e = self.engine("tl", tracker_labels="127.0.0.1:9 = Tracked", label_folders=f"Tracked = {self.tmp / 'tracked'}")
        ident = e.add(str(self.torrent))
        row = next(t for t in e.torrents() if t["id"] == ident)
        self.assertEqual(row["label"], "Tracked")
        self.assertEqual(Path(row["save_path"]), self.tmp / "tracked")
        chosen = self.engine("tl2", tracker_labels="127.0.0.1:9 = Tracked").add(
            str(self.torrent), str(self.tmp / "z"), label="Mine"
        )
        self.assertEqual(
            next(t for t in self.engines[-1].torrents() if t["id"] == chosen)["label"], "Mine"
        )  # a given label wins

    # -- creating --------------------------------------------------------------

    def test_created_torrent_has_the_requested_details(self):
        self.assertEqual(self.info["size"], 2 * 1024 * 1024 + 512 * 1024)
        self.assertTrue(self.info["magnet"].startswith("magnet:?xt=urn:btih:"))
        with self.assertRaises(T.TorrentError):
            T.create_torrent(str(self.src), str(self.tmp / "x.torrent"), piece_size_kib=100)
        with self.assertRaises(T.TorrentError):
            T.create_torrent(str(self.tmp / "missing"), str(self.tmp / "x.torrent"))

    def test_private_flag(self):
        out = self.tmp / "p.torrent"
        T.create_torrent(str(self.src), str(out), private=True)
        seed = self.engine("p")
        ident = seed.add(str(out), str(self.tmp))
        self.assertTrue(next(t for t in seed.torrents() if t["id"] == ident)["private"])

    def test_hybrid_torrent_hides_padding_files_and_maps_priorities_to_real_files(self):
        out = self.tmp / "hybrid.torrent"
        (self.src / "c.bin").write_bytes(os.urandom(70_001))  # sizes that do not fill a piece force padding
        T.create_torrent(str(self.src), str(out), version="hybrid")
        e = self.engine("h")
        ident = e.add(str(out), str(self.tmp / "dl"), paused=True, file_priorities=[4, 0, 7])
        files = e.detail(ident)["files"]
        self.assertEqual([f["path"].split("/")[-1].split("\\")[-1] for f in files], ["a.bin", "b.bin", "c.bin"])
        self.assertEqual([f["priority_name"] for f in files], ["normal", "skip", "max"])
        with self.assertRaises(T.TorrentError):
            T.create_torrent(str(self.src), str(self.tmp / "x.torrent"), version="v3")

    def test_files_in_a_new_torrent_are_in_name_order(self):
        folder = self.tmp / "ordered"
        folder.mkdir()
        for name in ("z.bin", "a.bin", "m.bin"):  # written out of order on purpose
            (folder / name).write_bytes(os.urandom(2048))
        (folder / "sub").mkdir()
        (folder / "sub" / "b.bin").write_bytes(os.urandom(2048))
        out = self.tmp / "ordered.torrent"
        T.create_torrent(str(folder), str(out), version="v1")
        ident = self.engine("order").add(str(out), str(self.tmp / "dl"), paused=True)
        names = [f["path"].replace("\\", "/") for f in self.engines[-1].detail(ident)["files"]]
        self.assertEqual(names, ["ordered/a.bin", "ordered/m.bin", "ordered/sub/b.bin", "ordered/z.bin"])
        single = self.tmp / "one.bin"
        single.write_bytes(os.urandom(4096))
        T.create_torrent(str(single), str(self.tmp / "one.torrent"))
        ident = self.engine("single").add(str(self.tmp / "one.torrent"), str(self.tmp / "dl"), paused=True)
        self.assertEqual([f["path"] for f in self.engines[-1].detail(ident)["files"]], ["one.bin"])

    def test_v1_torrents_have_no_padding(self):
        e = self.engine("v1")
        ident = e.add(str(self.torrent), str(self.tmp / "dl"), paused=True)
        self.assertEqual(len(e.detail(ident)["files"]), 2)

    # -- a real transfer ------------------------------------------------------------

    def test_download_from_a_seeder_over_loopback(self):
        seed, _sid = self.seeder()
        leech = self.engine("leech")
        ident = leech.add(str(self.torrent), str(self.tmp / "dl"))
        leech.add_peer(ident, "127.0.0.1", seed.global_status()["listen_port"])
        row = wait_for([leech, seed], ident, {"Seeding", "Completed"}, engine=leech)
        self.assertEqual(row["progress"], 100.0)
        got = read_when_flushed(self.tmp / "dl" / "share" / "a.bin", self.payload)
        self.assertEqual(hashlib.sha256(got).hexdigest(), hashlib.sha256(self.payload).hexdigest())
        self.assertTrue(any(e["type"] == "finished" for e in leech.events()))

    def test_files_the_user_skipped_are_not_scanned_or_counted_for_disk_space(self):
        leech = self.engine("leech")
        ident = leech.add(str(self.torrent), str(self.tmp / "dl"), file_priorities=[4, 0], paused=True)
        handle = leech._handles[ident]
        paths = [Path(p).name for p in leech._file_paths(handle)]
        self.assertEqual(paths, ["a.bin"])
        sizes = {Path(f["path"]).name: f["size"] for f in leech.detail(ident)["files"]}
        seen = {}
        from core.downloads import guards

        original = guards.space_problem

        def spy(folder, needed, reserve):
            seen["needed"] = needed
            return original(folder, needed, reserve)

        with unittest.mock.patch.object(guards, "space_problem", spy):
            other = self.engine("other")
            other.add(str(self.torrent), str(self.tmp / "dl2"), file_priorities=[0, 4], paused=True)
        self.assertEqual(seen["needed"], sizes["b.bin"])

    def test_skipped_file_is_not_downloaded(self):
        seed, _ = self.seeder()
        leech = self.engine("leech")
        ident = leech.add(str(self.torrent), str(self.tmp / "dl"), file_priorities=[4, 0])
        leech.add_peer(ident, "127.0.0.1", seed.global_status()["listen_port"])
        wait_for([leech, seed], ident, {"Seeding", "Completed"}, engine=leech)
        files = {f["path"].replace("\\", "/"): f for f in leech.detail(ident)["files"]}
        self.assertEqual(files["share/b.bin"]["priority_name"], "skip")
        self.assertEqual(files["share/b.bin"]["done"], 0)
        self.assertEqual(files["share/a.bin"]["done"], files["share/a.bin"]["size"])
        leech.set_file_priorities(ident, {1: "high"})
        self.assertEqual(leech.detail(ident)["files"][1]["priority_name"], "high")
        with self.assertRaises(T.TorrentError):
            leech.set_file_priorities(ident, {9: "high"})
        with self.assertRaises(T.TorrentError):
            leech.set_file_priorities(ident, {0: "urgent"})

    # -- controls ------------------------------------------------------------

    def test_pause_resume_force_label_sequential_limits(self):
        e = self.engine("c")
        ident = e.add(str(self.torrent), str(self.tmp / "dl"), paused=True, label="linux isos")
        row = lambda: next(t for t in e.torrents() if t["id"] == ident)  # noqa: E731
        self.assertEqual(row()["label"], "linux isos")
        self.assertTrue(row()["paused"])
        e.resume(ident)
        self.assertFalse(row()["paused"])
        e.pause(ident)
        self.assertTrue(row()["paused"])
        e.force_start(ident)
        self.assertTrue(row()["force_start"])
        e.set_sequential(ident, True)
        self.assertTrue(row()["sequential"])
        e.set_limits(ident, download_kib=50, upload_kib=10, max_connections=20)
        self.assertEqual((row()["download_limit"], row()["upload_limit"]), (50 * 1024, 10 * 1024))
        e.set_limits(ident, download_kib=0)
        self.assertLessEqual(row()["download_limit"], 0)
        e.set_label(ident, "other")
        self.assertEqual(row()["label"], "other")
        e.set_seeding_rules(ident, ratio=1.5, minutes=30)
        self.assertEqual((row()["ratio_limit"], row()["seed_time_limit"]), (1.5, 30))
        e.recheck(ident)
        e.reannounce(ident)
        self.assertEqual(e.add(str(self.torrent), str(self.tmp / "dl")), ident)  # duplicate: same id, no second copy
        self.assertEqual(len(e.torrents()), 1)

    def test_tracker_editing_and_peer_validation(self):
        e = self.engine("t")
        ident = e.add(str(self.torrent), str(self.tmp / "dl"), paused=True)
        e.add_trackers(ident, ["udp://127.0.0.1:9/announce", "http://127.0.0.1:9/announce"])
        urls = [t["url"] for t in e.detail(ident)["trackers"]]
        self.assertIn("udp://127.0.0.1:9/announce", urls)
        self.assertEqual(urls.count("http://127.0.0.1:9/announce"), 1)  # already there: not added twice
        e.remove_trackers(ident, ["udp://127.0.0.1:9/announce"])
        self.assertNotIn("udp://127.0.0.1:9/announce", [t["url"] for t in e.detail(ident)["trackers"]])
        with self.assertRaises(T.TorrentError):
            e.add_trackers(ident, ["ftp://nope"])
        with self.assertRaises(T.TorrentError):
            e.add_peer(ident, "not-an-ip", 6881)
        with self.assertRaises(T.TorrentError):
            e.add_peer(ident, "127.0.0.1", 0)
        with self.assertRaises(T.TorrentError):
            e.add_web_seed(ident, "ftp://x")
        e.ban_peer("10.1.2.3")
        self.assertIn("10.1.2.3", e.settings["banned_ips"])

    def test_bad_sources_give_clear_errors(self):
        e = self.engine("bad")
        for source in ("", "magnet:?dn=nothing", str(self.tmp / "missing.torrent"), b"not bencoded"):
            with self.assertRaises(T.TorrentError, msg=repr(source)):
                e.add(source, str(self.tmp / "dl"))
        junk = self.tmp / "junk.torrent"
        junk.write_bytes(b"d4:spam4:eggse")
        with self.assertRaises(T.TorrentError):
            e.add(str(junk), str(self.tmp / "dl"))

    def test_magnet_link_is_added_and_waits_for_metadata(self):
        e = self.engine("m")
        ident = e.add(self.info["magnet"], str(self.tmp / "dl"))
        self.assertEqual(ident, self.info["info_hash"])
        self.assertIn(
            next(t for t in e.torrents() if t["id"] == ident)["state"],
            ("Getting info", "Stalled", "Queued", "Checking"),
        )
        self.assertFalse(next(t for t in e.torrents() if t["id"] == ident)["has_metadata"])
        self.assertIn(ident, e.magnet_uri(ident))
        with self.assertRaises(T.TorrentError):
            e.export_torrent(ident, str(self.tmp / "out.torrent"))

    def test_magnet_gets_metadata_from_a_peer_and_can_be_exported(self):
        seed, _ = self.seeder()
        leech = self.engine("leech")
        ident = leech.add(self.info["magnet"], str(self.tmp / "dl"))
        leech.add_peer(ident, "127.0.0.1", seed.global_status()["listen_port"])
        wait_for([leech, seed], ident, {"Seeding", "Completed"}, engine=leech)
        out = leech.export_torrent(ident, str(self.tmp / "exported.torrent"))
        self.assertTrue(Path(out).stat().st_size > 100)
        self.assertTrue(any(e["type"] == "metadata" for e in leech.events()))

    def test_magnet_waits_for_a_file_choice_then_downloads_only_the_chosen_files(self):
        seed, _ = self.seeder()
        leech = self.engine("choose")
        ident = leech.add(self.info["magnet"], str(self.tmp / "dl"), choose_files=True)
        leech.add_peer(ident, "127.0.0.1", seed.global_status()["listen_port"])
        deadline = time.time() + 30
        row = {}
        while time.time() < deadline:
            for e in (leech, seed):
                e.tick()
            row = next(t for t in leech.torrents() if t["id"] == ident)
            if row["awaiting_files"]:
                break
            time.sleep(0.1)
        self.assertTrue(row["awaiting_files"], row)
        time.sleep(1.0)
        row = next(t for t in leech.torrents() if t["id"] == ident)
        self.assertTrue(row["paused"], row)  # nothing is downloaded before the choice
        self.assertEqual(row["downloaded"], 0)
        files = leech.detail(ident)["files"]
        skip = next(f["index"] for f in files if f["path"].endswith("b.bin"))
        with self.assertRaises(T.TorrentError):
            leech.finish_file_choice(ident, {f["index"]: 0 for f in files})
        leech.finish_file_choice(ident, {skip: 0})
        row = wait_for([leech, seed], ident, {"Seeding", "Completed"}, engine=leech)
        self.assertFalse(row["awaiting_files"])
        self.assertEqual(read_when_flushed(next((self.tmp / "dl").rglob("a.bin")), self.payload), self.payload)
        after = {f["index"]: f for f in leech.detail(ident)["files"]}
        self.assertEqual(after[skip]["priority_name"], "skip")  # the other file stays unwanted

    def test_skip_patterns_leave_out_matching_files_but_never_all(self):
        e = self.engine("skip", skip_patterns="B.*\n*.nope")
        ident = e.add(str(self.torrent), str(self.tmp / "dl"), paused=True)
        files = {f["path"].replace("\\", "/").split("/")[-1]: f for f in e.detail(ident)["files"]}
        self.assertEqual((files["a.bin"]["priority_name"], files["b.bin"]["priority_name"]), ("normal", "skip"))
        every = self.engine("skipall", skip_patterns="*.bin")
        ident = every.add(str(self.torrent), str(self.tmp / "dl2"), paused=True)
        self.assertTrue(all(f["priority"] > 0 for f in every.detail(ident)["files"]))

    def test_label_with_a_folder_decides_the_save_folder(self):
        target = self.tmp / "games"
        e = self.engine("labels", label_folders=f"Games = {target}\nOther=x")
        ident = e.add(str(self.torrent), "", paused=True, label="games")
        self.assertEqual(next(t for t in e.torrents() if t["id"] == ident)["save_path"], str(target))

    def test_activity_counts_and_finished_means_every_wanted_file_is_done(self):
        from types import SimpleNamespace as N

        self.assertTrue(T.all_wanted_done(N(is_finished=False, total_wanted=10, total_wanted_done=10)))
        self.assertTrue(T.all_wanted_done(N(is_finished=True, total_wanted=0, total_wanted_done=0)))
        self.assertFalse(T.all_wanted_done(N(is_finished=False, total_wanted=10, total_wanted_done=9)))
        self.assertFalse(T.all_wanted_done(N(is_finished=False, total_wanted=0, total_wanted_done=0)))
        seed, sid = self.seeder()
        self.assertEqual(seed.activity(), {"active": 0, "queued": 0, "paused": 0, "seeding": 1})
        seed.stop_seeding(sid)  # a stopped finished torrent is not "paused work"
        self.assertEqual(seed.activity(), {"active": 0, "queued": 0, "paused": 0, "seeding": 0})
        row = next(t for t in seed.torrents() if t["id"] == sid)
        self.assertEqual(row["progress"], 100.0)
        waiting = self.engine("wait")
        waiting.add(self.info["magnet"], str(self.tmp / "w"))  # no peers: still getting its details
        self.assertEqual(waiting.activity()["active"], 1)

    def test_seeding_limit_pauses_a_finished_torrent(self):
        e = self.engine("lim", ratio_limit_enabled=True, ratio_limit=0.0)
        ident = e.add(str(self.torrent), str(self.src.parent))
        row = wait_for([e], ident, {"Completed"}, timeout=30.0, engine=e)
        self.assertEqual(row["state"], "Completed")
        self.assertTrue(any(ev["type"] == "limit_pause" for ev in e.events()))

    def test_stop_when_complete_stops_downloads_but_not_pure_seeds(self):
        seed, _ = self.seeder()
        leech = self.engine("leech", stop_when_complete=True)
        ident = leech.add(str(self.torrent), str(self.tmp / "dl"))
        leech.add_peer(ident, "127.0.0.1", seed.global_status()["listen_port"])
        row = wait_for([leech, seed], ident, {"Completed"}, timeout=40.0, engine=leech)
        self.assertEqual(row["progress"], 100.0)
        self.assertTrue(any(ev["type"] == "limit_pause" and "Finished" in str(ev) for ev in leech.events()))
        # a torrent that was only ever seeded is left alone
        solo = self.engine("solo", stop_when_complete=True)
        sid = solo.add(str(self.torrent), str(self.src.parent))
        wait_for([solo], sid, {"Seeding", "Completed"}, engine=solo)
        time.sleep(2.5)
        self.assertNotIn(next(t for t in solo.torrents() if t["id"] == sid)["state"], "Paused")

    def test_stop_seeding_pauses_a_finished_torrent_and_refuses_a_downloading_one(self):
        e = self.engine("seedstop")
        ident = e.add(str(self.torrent), str(self.src.parent))
        wait_for([e], ident, {"Seeding", "Completed"}, engine=e)
        T.apply_action(e, ident, "stop-seeding")
        state = lambda: next(t for t in e.torrents() if t["id"] == ident)["state"]
        self.assertEqual(state(), "Completed")  # stopped on purpose: finished, not "Paused"
        e.resume(ident)
        self.assertNotEqual(state(), "Paused")
        e.pause(ident)
        self.assertEqual(state(), "Paused")  # an ordinary pause still says Paused
        incomplete = self.engine("incomplete")
        other = incomplete.add(str(self.torrent), str(self.tmp / "empty"))
        with self.assertRaises(T.TorrentError):
            incomplete.stop_seeding(other)

    def test_adding_the_same_torrent_twice_is_flagged(self):
        e = self.engine("dup")
        first = e.add(str(self.torrent), str(self.tmp / "dl"))
        self.assertFalse(e.last_add_was_duplicate)
        self.assertEqual(e.add(str(self.torrent), str(self.tmp / "dl")), first)
        self.assertTrue(e.last_add_was_duplicate)

    def test_a_torrent_that_cannot_fit_is_refused_and_a_full_drive_pauses_then_resumes(self):
        e = self.engine("space", min_free_space_mb=1)
        with patch(
            "core.downloads.guards.free_bytes", return_value=2 * 1024 * 1024
        ):  # 2 MB free, reserve 1 MB, torrent 2.5 MB
            with self.assertRaises(T.TorrentError) as ctx:
                e.add(str(self.torrent), str(self.tmp / "dl"))
        self.assertIn("needs about", str(ctx.exception))
        ident = e.add(str(self.torrent), str(self.tmp / "dl2"))
        e._last_disk_check = 0.0
        with patch("core.downloads.guards.free_bytes", return_value=1024):
            e.tick()
        row = next(t for t in e.torrents() if t["id"] == ident)
        self.assertTrue(row["paused"] and row["waiting_for_disk"])
        self.assertTrue(any(ev["type"] == "low_disk" for ev in e.events()))
        e._last_disk_check = 0.0
        with patch("core.downloads.guards.free_bytes", return_value=10 * 1024**3):
            e.tick()
        row = next(t for t in e.torrents() if t["id"] == ident)
        self.assertFalse(row["paused"] or row["waiting_for_disk"])

    def test_disk_check_can_be_turned_off(self):
        e = self.engine("nospace", min_free_space_mb=0)
        ident = e.add(str(self.torrent), str(self.tmp / "dl"))
        e._last_disk_check = 0.0
        with patch("core.downloads.guards.free_bytes", return_value=1):
            e.tick()
        self.assertFalse(next(t for t in e.torrents() if t["id"] == ident)["paused"])

    def _leech_with_scan(self, verdict, **rules):
        seed, _ = self.seeder()
        leech = self.engine("scanleech")
        leech.scan_rules_provider = lambda: {"mode": "All files", **rules}
        fake = SimpleNamespace(kind="clamav", path="x", label="FakeScan")
        ident = leech.add(str(self.torrent), str(self.tmp / "dl"))
        with (
            patch("core.processing.scanner.find_scanner", return_value=fake),
            patch("core.processing.scanner.scan_file", return_value=verdict),
        ):
            leech.add_peer(ident, "127.0.0.1", seed.global_status()["listen_port"])
            wait_for([leech, seed], ident, {"Seeding", "Completed", "Paused"}, timeout=40.0, engine=leech)
            deadline = time.time() + 10
            row = {}
            while time.time() < deadline:
                leech.tick()
                row = next(t for t in leech.torrents() if t["id"] == ident)
                if row["scan_status"] not in ("", "running"):
                    break
                time.sleep(0.1)
        return leech, ident, row

    def test_finished_torrent_is_scanned_and_marked_clean(self):
        _leech, _ident, row = self._leech_with_scan({"status": "clean", "detail": ""})
        self.assertEqual(row["scan_status"], "clean")
        self.assertIn("FakeScan", row["scan_detail"])
        self.assertFalse(row["paused"])

    def test_infected_torrent_is_paused_and_reported(self):
        leech, _ident, row = self._leech_with_scan({"status": "infected", "detail": "Eicar"})
        self.assertEqual(row["scan_status"], "infected")
        self.assertTrue(row["paused"])
        self.assertTrue(any(ev["type"] == "virus" for ev in leech.events()))

    def test_shutdown_during_a_scan_saves_it_as_interrupted_and_stops_the_scanner(self):
        e = self.engine("scanstop")
        started, stopped = threading.Event(), threading.Event()

        def slow_scan(_path, abort_event=None, **_kw):
            started.set()
            if abort_event is not None and abort_event.wait(20):
                stopped.set()
            return {"status": "error", "detail": "aborted"}

        fake = SimpleNamespace(kind="clamav", path="x", label="FakeScan")
        e._meta["abc"] = {"scan_status": "running"}
        with (
            patch("core.processing.scanner.find_scanner", return_value=fake),
            patch("core.processing.scanner.scan_file", side_effect=slow_scan),
        ):
            th = threading.Thread(target=e._scan_files, args=("abc", ["a", "b"], False))
            th.start()
            self.assertTrue(started.wait(10))
            e.shutdown(timeout=1.0)
            th.join(10)
        self.assertTrue(stopped.is_set())
        self.assertFalse(th.is_alive())
        self.assertEqual(e._meta["abc"]["scan_status"], "interrupted")
        saved = json.loads(e._meta_path().read_text(encoding="utf-8"))
        self.assertEqual(saved["abc"]["scan_status"], "interrupted")

    def test_a_scan_left_running_by_a_crash_loads_as_interrupted(self):
        e = self.engine("scancrash")
        e._meta_path().write_text(json.dumps({"abc": {"scan_status": "running"}}), encoding="utf-8")
        e._load_meta()
        self.assertEqual(e._meta["abc"]["scan_status"], "interrupted")

    def test_scan_off_means_no_scan(self):
        seed, _ = self.seeder()
        leech = self.engine("noscan")
        leech.scan_rules_provider = lambda: {"mode": "Off"}
        ident = leech.add(str(self.torrent), str(self.tmp / "dl"))
        leech.add_peer(ident, "127.0.0.1", seed.global_status()["listen_port"])
        row = wait_for([leech, seed], ident, {"Seeding", "Completed"}, timeout=40.0, engine=leech)
        self.assertEqual(row["scan_status"], "")

    def test_a_site_rule_sets_folder_for_a_torrent_link(self):
        from core.downloads import siterules

        e = self.engine("rule")
        with patch.object(
            siterules, "load_rules", return_value=[{"host": "t.test", "folder": str(self.tmp / "ruled")}]
        ):
            self.assertEqual(siterules.rule_for("https://t.test/x.torrent")["folder"], str(self.tmp / "ruled"))
        self.assertTrue(e.settings["min_free_space_mb"] >= 0)

    def test_a_torrent_can_override_stop_when_complete(self):
        seed, _ = self.seeder()
        leech = self.engine("leech", stop_when_complete=True)
        ident = leech.add(str(self.torrent), str(self.tmp / "dl"))
        leech.set_seeding_rules(ident, ratio=-1)
        leech.add_peer(ident, "127.0.0.1", seed.global_status()["listen_port"])
        wait_for([leech, seed], ident, {"Seeding", "Completed"}, engine=leech)
        time.sleep(2.5)
        self.assertNotEqual(next(t for t in leech.torrents() if t["id"] == ident)["state"], "Paused")

    def test_remove_with_and_without_files(self):
        seed, sid = self.seeder()
        leech = self.engine("leech")
        ident = leech.add(str(self.torrent), str(self.tmp / "dl"))
        leech.add_peer(ident, "127.0.0.1", seed.global_status()["listen_port"])
        wait_for([leech, seed], ident, {"Seeding", "Completed"}, engine=leech)
        leech.remove(ident, delete_files=False)
        self.assertEqual(leech.torrents(), [])
        self.assertTrue((self.tmp / "dl" / "share" / "a.bin").exists())
        with self.assertRaises(T.TorrentError):
            leech.pause(ident)

    def test_settings_apply_to_the_running_session(self):
        e = self.engine("s")
        e.apply_settings({**LOCAL, "download_limit": 123, "max_active_downloads": 7})
        values = e.session.get_settings()
        self.assertEqual(values["download_rate_limit"], 123 * 1024)
        self.assertEqual(values["active_downloads"], 7)
        e.apply_settings({**LOCAL, "alt_speed_enabled": True, "alt_download_limit": 9})
        self.assertEqual(e.session.get_settings()["download_rate_limit"], 9 * 1024)

    # -- restarting ------------------------------------------------------------

    def test_progress_and_choices_survive_a_restart(self):
        first = T.TorrentEngine(self.tmp / "persist", LOCAL)
        ident = first.add(str(self.torrent), str(self.src.parent), label="keep me")
        wait_for([first], ident, {"Seeding", "Completed"}, engine=first)
        first.set_seeding_rules(ident, ratio=3.0)
        first.shutdown(5.0)
        second = self.engine("persist")
        rows = second.torrents()
        self.assertEqual([r["id"] for r in rows], [ident])
        self.assertEqual(rows[0]["label"], "keep me")
        self.assertEqual(rows[0]["ratio_limit"], 3.0)
        row = wait_for([second], ident, {"Seeding", "Completed"}, engine=second)
        self.assertEqual(row["progress"], 100.0)

    def test_a_torrent_finished_in_an_earlier_session_does_not_announce_itself_again(self):
        first = T.TorrentEngine(self.tmp / "again", LOCAL)
        ident = first.add(str(self.torrent), str(self.src.parent))
        # Downloaded earlier: pretend the finish was recorded in a previous session.
        wait_for([first], ident, {"Seeding", "Completed"}, engine=first)
        first._meta.setdefault(ident, {})["completed_on"] = int(time.time()) - 3600
        first._save_meta()
        first.shutdown(5.0)
        second = self.engine("again")
        wait_for([second], ident, {"Seeding", "Completed"}, engine=second)
        time.sleep(1.5)
        self.assertFalse([e for e in second.events() if e["type"] == "finished"])

    def test_incomplete_folder_is_used_then_files_move_to_the_save_folder(self):
        seed, _sid = self.seeder()
        incomplete = self.tmp / "partial"
        leech = self.engine("leech", incomplete_path=str(incomplete))
        final = self.tmp / "final"
        ident = leech.add(str(self.torrent), str(final))
        # The same folder can be spelled two ways (Windows short names RUNNER~1 / runneradmin, macOS /var and
        # /private/var), so compare the folders themselves, not the text.
        self.assertTrue(incomplete.is_dir())
        self.assertTrue(os.path.samefile(leech._meta[ident]["incomplete"], incomplete))
        leech.add_peer(ident, "127.0.0.1", seed.global_status()["listen_port"])
        wait_for([leech, seed], ident, {"Seeding", "Completed"}, engine=leech)
        deadline = time.time() + 15
        while time.time() < deadline and not (final / "share" / "a.bin").exists():
            time.sleep(0.2)
        self.assertEqual(leech._meta[ident]["incomplete"], "")
        got = read_when_flushed(final / "share" / "a.bin", self.payload)
        self.assertEqual(got, self.payload)

    def test_a_stale_resume_file_from_before_the_move_still_restores_a_finished_torrent(self):
        """The resume file written the moment a download finishes can still name the folder for unfinished torrents.
        After a crash or an update the next start must find the finished files, not show 0 % and paused."""
        seed, _sid = self.seeder()
        incomplete, final = self.tmp / "partial2", self.tmp / "final2"
        leech = T.TorrentEngine(self.tmp / "stale", {**LOCAL, "incomplete_path": str(incomplete)})
        ident = leech.add(str(self.torrent), str(final))
        leech.add_peer(ident, "127.0.0.1", seed.global_status()["listen_port"])
        wait_for([leech, seed], ident, {"Seeding", "Completed"}, engine=leech)
        deadline = time.time() + 15
        while time.time() < deadline and not (final / "share" / "b.bin").exists():
            time.sleep(0.2)
        self.assertEqual(leech._meta[ident]["incomplete"], "")
        self.assertTrue(leech._meta[ident]["save_path"])
        leech.shutdown(5.0)
        path = self.tmp / "stale" / f"{ident}.fastresume"
        params = T.lt.read_resume_data(path.read_bytes())
        params.save_path = str(incomplete)  # what a resume file saved before the move would say
        path.write_bytes(T.lt.write_resume_data_buf(params))
        again = self.engine("stale")
        row = wait_for([again], ident, {"Seeding", "Completed"}, engine=again)
        self.assertEqual(row["progress"], 100.0)
        self.assertTrue(os.path.samefile(row["save_path"], final))


sys.path.insert(0, str(Path(__file__).resolve().parent))


if __name__ == "__main__":
    unittest.main()
