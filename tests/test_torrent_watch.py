"""F36: the watched .torrent folder (core rules)."""

import os
import shutil
import tempfile
import unittest
from pathlib import Path

import _testkit  # noqa: F401
from core.downloads import torrent as T
from core.downloads import torrent_watch as W

GOOD = b"d8:announce3:x://4:infod6:lengthi1e4:name1:a12:piece lengthi16384e6:pieces20:" + b"x" * 20 + b"ee"
OLD = 1_000_000.0


class WatchTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)

    def put(self, name, data=GOOD):
        path = self.dir / name
        path.write_bytes(data)
        os.utime(path, (OLD, OLD))
        return path

    def test_only_settled_plain_torrent_files_are_listed(self):
        good = self.put("a.torrent")
        self.put("b.txt")
        self.put("empty.torrent", b"")
        self.put("notbencode.torrent", b"hello")
        self.put("done.torrent.added")
        fresh = self.dir / "fresh.torrent"
        fresh.write_bytes(GOOD)
        (self.dir / "sub.torrent").mkdir()
        self.assertEqual(W.due_files(self.dir, now=OLD + 100), [good])
        self.assertEqual(W.due_files(self.dir, now=OLD + 100, limit=0), [])

    def test_too_large_and_links_are_refused(self):
        big = self.put("big.torrent", b"d4:info" + b"x" * (W.MAX_TORRENT_FILE + 1))
        self.assertTrue(big.exists())
        self.assertEqual(W.due_files(self.dir, now=OLD + 100), [])
        real = self.put("real.torrent")
        link = self.dir / "link.torrent"
        try:
            link.symlink_to(real)
        except OSError:
            self.skipTest("no symlinks")
        self.assertEqual(W.due_files(self.dir, now=OLD + 100), [real])

    def test_missing_or_blank_folder_is_quiet(self):
        self.assertEqual(W.due_files(self.dir / "nope"), [])
        self.assertEqual(W.due_files(""), [])

    def test_finish_renames_deletes_and_never_overwrites(self):
        one = self.put("one.torrent")
        self.assertEqual(W.finish(one, True), self.dir / "one.torrent.added")
        again = self.put("one.torrent")
        self.assertEqual(W.finish(again, True), self.dir / "one.torrent.added2")
        bad = self.put("bad.torrent")
        self.assertEqual(W.finish(bad, False), self.dir / "bad.torrent.failed")
        gone = self.put("gone.torrent")
        self.assertIsNone(W.finish(gone, True, "delete"))
        self.assertFalse(gone.exists())
        kept = self.put("kept.torrent")
        W.finish(kept, False, "delete")  # a failure is never deleted
        self.assertTrue((self.dir / "kept.torrent.failed").exists())

    def test_settings_are_known_and_off_by_default(self):
        s = T.normalize_settings({})
        self.assertTrue(s["intake_enabled"])
        self.assertFalse(s["watch_enabled"])
        self.assertEqual(T.normalize_settings({"watch_after": "x"})["watch_after"], "rename")


if __name__ == "__main__":
    unittest.main()
