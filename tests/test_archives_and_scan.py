"""Archives and virus scan: sets, passwords, 7z, safety, the extract rule, the scanner and its queue hook
(split out of test_site_tools, E8)."""

import os
import sys
import threading
import time
import unittest
import unittest.mock
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["MD_REDUCED_MOTION"] = "1"

HERE = Path(__file__).resolve().parent
for p in (HERE.parent / "src", HERE):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import _testkit  # noqa: E402

_testkit.install_quiet_qt_handler()

import shutil  # noqa: E402
import tempfile  # noqa: E402
from http.server import BaseHTTPRequestHandler  # noqa: E402
from unittest.mock import patch  # noqa: E402

from PySide6.QtWidgets import QApplication  # noqa: E402

from _testkit import QuietThreadingHTTPServer, make_launcher  # noqa: E402
from core.base import SynchronousScheduler  # noqa: E402
from core.downloads.queue_manager import QueueManager  # noqa: E402
from core.downloads.services import DIRECT_KIND  # noqa: E402

app = None


def wait_for(predicate, timeout=20.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.05)
    return False


def setUpModule():
    global app
    app = QApplication.instance() or QApplication([])


import zipfile
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))


from core.processing import (
    archives,
    media,  # noqa: E402
)


def touch(folder, *names):
    for n in names:
        (Path(folder) / n).write_bytes(b"x")


class SetDetectionTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())

    def test_single_archive_is_not_multipart(self):
        touch(self.dir, "a.zip")
        s = archives.archive_set(self.dir / "a.zip")
        self.assertFalse(s.multipart)
        self.assertTrue(s.complete)

    def test_part_rar_complete_and_first_found_from_any_part(self):
        touch(self.dir, "m.part1.rar", "m.part2.rar", "m.part3.rar")
        s = archives.archive_set(self.dir / "m.part3.rar")
        self.assertTrue(s.multipart and s.complete)
        self.assertEqual(s.first.name, "m.part1.rar")
        self.assertEqual(len(s.volumes), 3)

    def test_part_rar_with_gap_is_incomplete(self):
        touch(self.dir, "m.part1.rar", "m.part3.rar")
        s = archives.archive_set(self.dir / "m.part1.rar")
        self.assertFalse(s.complete)
        self.assertIn("part 2", s.missing)

    def test_part_rar_without_first_part_waits(self):
        touch(self.dir, "m.part2.rar")
        self.assertFalse(archives.archive_set(self.dir / "m.part2.rar").complete)

    def test_old_style_rar_set(self):
        touch(self.dir, "o.rar", "o.r00", "o.r01")
        s = archives.archive_set(self.dir / "o.r01")
        self.assertTrue(s.complete)
        self.assertEqual(s.first.name, "o.rar")
        self.assertEqual(len(s.volumes), 3)

    def test_old_style_rar_missing_head_or_gap(self):
        touch(self.dir, "o.r00", "o.r01")
        self.assertFalse(archives.archive_set(self.dir / "o.r00").complete)
        touch(self.dir, "o.rar", "o.r03")
        self.assertFalse(archives.archive_set(self.dir / "o.rar").complete)

    def test_numbered_7z_and_split_zip(self):
        touch(self.dir, "x.7z.001", "x.7z.002")
        s = archives.archive_set(self.dir / "x.7z.002")
        self.assertTrue(s.complete)
        self.assertEqual(s.first.name, "x.7z.001")
        touch(self.dir, "z.zip", "z.z01")
        self.assertTrue(archives.archive_set(self.dir / "z.z01").complete)
        self.assertEqual(archives.archive_set(self.dir / "z.z01").first.name, "z.zip")

    def test_stems(self):
        self.assertEqual(archives.archive_stem(Path("m.part1.rar")), "m")
        self.assertEqual(archives.archive_stem(Path("x.7z.001")), "x")
        self.assertEqual(archives.archive_stem(Path("a.tar.gz")), "a")
        self.assertEqual(archives.archive_stem(Path("a.zip")), "a")

    def test_kinds(self):
        for name in ("a.7z", "a.rar", "a.r05", "a.z01", "a.7z.001"):
            self.assertEqual(media.file_kind(name), "archive", name)

    def test_passwords_cleaned(self):
        self.assertEqual(archives.clean_passwords(" a \n\nb\na\n"), ["a", "b"])
        self.assertEqual(len(archives.clean_passwords([str(i) for i in range(50)])), archives.MAX_PASSWORDS)


class ExtractTests_archives(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.out = self.dir / "out"
        self.out.mkdir()

    def test_zip_plain(self):
        z = self.dir / "a.zip"
        with zipfile.ZipFile(z, "w") as f:
            f.writestr("d/x.txt", "hi")
        self.assertEqual(archives.extract_set(z, self.out), 1)
        self.assertEqual((self.out / "d" / "x.txt").read_text(), "hi")

    def test_zip_traversal_refused(self):
        z = self.dir / "bad.zip"
        with zipfile.ZipFile(z, "w") as f:
            f.writestr("../evil.txt", "x")
        with self.assertRaises(archives.ArchiveError):
            archives.extract_set(z, self.out)
        self.assertFalse((self.dir / "evil.txt").exists())

    def test_zip_that_would_not_fit_on_the_disk_is_refused_before_writing(self):
        z = self.dir / "bomb.zip"
        with zipfile.ZipFile(z, "w") as f:
            f.writestr("big.bin", "x" * 1000)
        room = archives.DISK_MARGIN + 10  # 10 bytes of room beyond the safety margin
        with unittest.mock.patch(
            "core.processing.archives.shutil.disk_usage", return_value=unittest.mock.Mock(free=room)
        ):
            with self.assertRaises(archives.ArchiveError) as caught:
                archives.extract_set(z, self.out)
        self.assertIn("free", str(caught.exception))
        self.assertFalse((self.out / "big.bin").exists())

    def test_archive_with_too_many_files_is_refused(self):
        z = self.dir / "many.zip"
        with zipfile.ZipFile(z, "w") as f:
            for i in range(5):
                f.writestr(f"f{i}.txt", "x")
        with unittest.mock.patch.object(archives, "MAX_MEMBERS", 3):
            with self.assertRaises(archives.ArchiveError):
                archives.extract_set(z, self.out)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_7z_with_a_path_that_climbs_out_is_refused_before_extracting(self):
        import py7zr

        arc = self.dir / "evil.7z"
        src = self.dir / "src.txt"
        src.write_text("x")
        with py7zr.SevenZipFile(arc, "w") as a:
            a.write(src, "../evil.txt")
        with self.assertRaises(archives.ArchiveError):
            archives.extract_set(arc, self.out)
        self.assertFalse((self.dir / "evil.txt").exists())

    def test_7z_with_py7zr_and_passwords(self):
        import py7zr

        src = self.dir / "f.txt"
        src.write_text("secret")
        arc = self.dir / "s.7z"
        with py7zr.SevenZipFile(arc, "w", password="pw2") as a:
            a.write(src, "f.txt")
        with mock.patch.object(archives, "find_seven_zip", return_value=None):
            with self.assertRaises(archives.NeedPassword):
                archives.extract_set(arc, self.out, [])
            with self.assertRaises(archives.NeedPassword):
                archives.extract_set(arc, self.out, ["nope"])
            self.assertEqual(archives.extract_set(arc, self.out, ["nope", "pw2"]), 1)
        self.assertEqual((self.out / "f.txt").read_text(), "secret")

    def test_rar_without_any_tool_says_what_to_install(self):
        rar = self.dir / "r.rar"
        rar.write_bytes(b"Rar!")
        with (
            mock.patch.object(archives, "find_seven_zip", return_value=None),
            mock.patch.object(archives, "find_unrar", return_value=None),
        ):
            with self.assertRaises(archives.ArchiveError) as ctx:
                archives.extract_set(rar, self.out)
        self.assertIn("7-Zip", str(ctx.exception))

    def test_external_tool_password_loop_and_traversal_cleanup(self):
        tool = make_launcher(
            self.dir,
            "fake7z",
            (
                "import os, sys\n"
                "out = pw = None\n"
                "for a in sys.argv[1:]:\n"
                "    if a.startswith('-o'): out = a[2:]\n"
                "    elif a.startswith('-p'): sys.exit(9)     # a password on the command line would be readable by other users\n"
                "pw = sys.stdin.readline().strip() or None\n"
                "if pw != 'good':\n"
                "    print('ERROR: Wrong password'); sys.exit(2)\n"
                "open(os.path.join(out, 'a.txt'), 'w').write('data')\n"
                "try:\n"
                "    os.symlink(os.path.abspath(sys.argv[0]), os.path.join(out, 'link'))\n"
                "except (OSError, NotImplementedError):\n"
                "    pass                                    # symlinks need a privilege on Windows\n"
                "sys.exit(0)\n"
            ),
        )
        rar = self.dir / "r.rar"
        rar.write_bytes(b"Rar!")
        with mock.patch.object(archives, "find_seven_zip", return_value=str(tool)):
            with self.assertRaises(archives.NeedPassword):
                archives.extract_set(rar, self.out, ["bad"])
            self.assertEqual(archives.extract_set(rar, self.out, ["bad", "good"]), 1)
        self.assertTrue((self.out / "a.txt").exists())
        if os.name != "nt":  # a link the tool leaves behind must be removed
            self.assertFalse((self.out / "link").exists() or (self.out / "link").is_symlink())

    def test_missing_volume_message_is_classified(self):
        tool = make_launcher(self.dir, "fake7z", "print('Unexpected end of archive')\nraise SystemExit(2)\n")
        rar = self.dir / "r.rar"
        rar.write_bytes(b"Rar!")
        with mock.patch.object(archives, "find_seven_zip", return_value=str(tool)):
            with self.assertRaises(archives.MissingParts):
                archives.extract_set(rar, self.out)


class RuleTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())

    def rule(self, **kw):
        r = media.default_rule()
        r.update(action="extract", kind="archive", **kw)
        return media.normalize_rule(r)

    def test_zip_extracted_and_removed(self):
        z = self.dir / "pack.zip"
        with zipfile.ZipFile(z, "w") as f:
            f.writestr("a.txt", "1")
        res = media._extract_archive(self.rule(), str(z))
        self.assertTrue(res["ok"])
        self.assertFalse(z.exists())
        self.assertTrue((Path(res["output_path"]) / "a.txt").exists())

    def test_keep_original(self):
        z = self.dir / "pack.zip"
        with zipfile.ZipFile(z, "w") as f:
            f.writestr("a.txt", "1")
        res = media._extract_archive(self.rule(keep_original=True), str(z))
        self.assertTrue(res["ok"] and z.exists())

    def test_incomplete_set_is_skipped_not_failed(self):
        touch(self.dir, "m.part1.rar", "m.part3.rar")
        res = media._extract_archive(self.rule(), str(self.dir / "m.part1.rar"))
        self.assertTrue(res["ok"] and res.get("skipped"))
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ["m.part1.rar", "m.part3.rar"])

    def test_wrong_password_is_a_failure_and_leaves_files(self):
        import py7zr

        f = self.dir / "f.txt"
        f.write_text("x")
        arc = self.dir / "s.7z"
        with py7zr.SevenZipFile(arc, "w", password="right") as a:
            a.write(f, "f.txt")
        with mock.patch.object(archives, "find_seven_zip", return_value=None):
            res = media._extract_archive(self.rule(passwords="wrong"), str(arc))
            self.assertFalse(res["ok"])
            self.assertTrue(arc.exists())
            self.assertEqual([p.name for p in self.dir.iterdir() if p.is_dir()], [])
            res = media._extract_archive(self.rule(passwords="wrong\nright"), str(arc))
        self.assertTrue(res["ok"])
        self.assertFalse(arc.exists())

    def test_multipart_delete_removes_every_part(self):
        touch(self.dir, "m.part1.rar", "m.part2.rar")
        fake = mock.Mock(return_value=2)
        with mock.patch.object(archives, "extract_set", fake):
            res = media._extract_archive(self.rule(), str(self.dir / "m.part2.rar"))
        self.assertTrue(res["ok"])
        self.assertEqual(fake.call_args[0][0].name, "m.part1.rar")
        self.assertEqual([p.name for p in self.dir.iterdir()], ["m"])

    def test_passwords_normalised(self):
        self.assertEqual(self.rule(passwords=" a \n a \nb")["passwords"], "a\nb")


from core.processing import scanner as S

MARKER = b"EICAR-FAKE-TEST-MARKER"


FAKE = """import os, sys
args = sys.argv[1:]
with open(os.path.join(os.path.dirname(__file__), "calls.log"), "a") as log:
    log.write(" ".join(args) + "\\n")
path = args[args.index("-File") + 1] if "-File" in args else args[-1]
data = open(path, "rb").read() if os.path.exists(path) else b""
defender = "-Scan" in args
if {slow}:
    import time; time.sleep(30)
if {marker!r} in data:
    if defender:
        print("Scanning %s found 1 threats.\\n\\n----- Threat information -----\\nThreat                  : Virus:DOS/EICAR_Test_File" % path)
        sys.exit(2)
    print("%s: Eicar-Test-Signature FOUND" % path); sys.exit(1)
print("Scanning %s found no threats." % path if defender else "%s: OK" % path)
"""


def make_fake(directory, slow=False):
    return make_launcher(directory, "fakescan", FAKE.format(marker=MARKER, slow=slow))


class ScannerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.script = make_fake(self.tmp)
        self.clean = self.tmp / "clean.bin"
        self.clean.write_bytes(b"hello")
        self.bad = self.tmp / "bad.bin"
        self.bad.write_bytes(b"xx" + MARKER)

    def test_rules(self):
        risky = {"mode": "Risky files"}
        for name in ("a.exe", "b.ZIP", "c.iso", "d.pdf", "e.ps1"):
            self.assertTrue(S.should_scan(risky, name), name)
        for name in ("v.mp4", "m.mp3", "p.png", "t.part", "x.torrent"):
            self.assertFalse(S.should_scan(risky, name), name)
        self.assertTrue(S.should_scan({"mode": "All files"}, "v.mp4"))
        self.assertFalse(S.should_scan({"mode": "All files"}, "x.part"))
        self.assertFalse(S.should_scan({"mode": "Off"}, "a.exe"))
        self.assertTrue(S.should_scan({"mode": "junk"}, "a.exe"))  # a bad value falls back to the default
        self.assertTrue(S.should_scan(None, "a.exe"))

    def test_defender_command_line_and_verdicts(self):
        scanner = S.Scanner("defender", str(self.script), "Microsoft Defender")
        clean = S.scan_file(str(self.clean), scanner=scanner)
        self.assertEqual((clean["status"], clean["scanner"]), ("clean", "Microsoft Defender"))
        bad = S.scan_file(str(self.bad), scanner=scanner)
        self.assertEqual(bad["status"], "infected")
        self.assertIn("EICAR_Test_File", bad["detail"])
        calls = (self.tmp / "calls.log").read_text().splitlines()
        self.assertEqual(calls[0].split()[:5], ["-Scan", "-ScanType", "3", "-File", str(self.clean)])
        self.assertIn("-DisableRemediation", calls[0])  # report only: the app decides what happens

    def test_clamav_command_line_and_verdicts(self):
        scanner = S.Scanner("clamav", str(self.script), "ClamAV")
        self.assertEqual(S.scan_file(str(self.clean), scanner=scanner)["status"], "clean")
        bad = S.scan_file(str(self.bad), scanner=scanner)
        self.assertEqual((bad["status"], bad["detail"]), ("infected", "Eicar-Test-Signature"))
        self.assertEqual((self.tmp / "calls.log").read_text().splitlines()[0].split()[0], "--no-summary")

    def test_missing_file_means_the_antivirus_removed_it(self):
        scanner = S.Scanner("clamav", str(self.script), "ClamAV")
        result = S.scan_file(str(self.tmp / "gone.bin"), scanner=scanner)
        self.assertEqual(result["status"], "removed")

    def test_no_scanner_is_reported_not_raised(self):
        with patch.object(S, "find_scanner", return_value=None):
            self.assertEqual(S.scan_file(str(self.clean))["status"], "unavailable")

    def test_a_scanner_that_vanished_is_unavailable(self):
        # The path is gone: the app looks again and, finding nothing, says the scanner is not there (not "error").
        with patch.object(S, "find_scanner", return_value=None):
            result = S.scan_file(str(self.clean), scanner=S.Scanner("clamav", str(self.tmp / "missing"), "ClamAV"))
        self.assertEqual(result["status"], "unavailable")
        self.assertIn("gone", result["detail"])

    def test_abort_stops_a_slow_scan(self):
        slow = make_fake(self.tmp / "slowdir" if (self.tmp / "slowdir").mkdir() is None else self.tmp, slow=True)
        stop = threading.Event()
        threading.Timer(0.5, stop.set).start()
        started = time.monotonic()
        result = S.scan_file(str(self.clean), abort_event=stop, scanner=S.Scanner("clamav", str(slow), "ClamAV"))
        self.assertLess(time.monotonic() - started, 10)
        self.assertEqual(result["status"], "error")
        self.assertIn("cancel", result["detail"].lower())

    def test_judging_real_defender_and_clam_output(self):
        clean = "Scan starting...\nScan finished.\nScanning C:\\f.zip found no threats.\n"
        self.assertEqual(S._judge_defender(0, clean)["status"], "clean")
        infected = (
            "Scanning C:\\f.exe found 1 threats.\n\n----- Threat information -----\n"
            "Threat                  : Trojan:Win32/Wacatac.B!ml\nResources               : 1 total\n"
        )
        verdict = S._judge_defender(2, infected)
        self.assertEqual((verdict["status"], verdict["detail"]), ("infected", "Trojan:Win32/Wacatac.B!ml"))
        self.assertEqual(S._judge_defender(2, "Scan failed with error 0x80508023")["status"], "error")
        self.assertEqual(S._judge_clamav(1, "/x: Win.Test.EICAR_HDB-1 FOUND\n")["detail"], "Win.Test.EICAR_HDB-1")
        self.assertEqual(S._judge_clamav(2, "ERROR: Can't open file")["status"], "error")


class QueueHookTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        script = make_fake(self.tmp)
        self.scanner = S.Scanner("clamav", str(script), "ClamAV")
        patcher = patch.object(S, "find_scanner", return_value=self.scanner)
        patcher.start()
        self.addCleanup(patcher.stop)

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def do_GET(self):
                body = (b"x" * 5000 + MARKER) if "bad" in self.path else b"y" * 5000
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_HEAD = do_GET

        self.httpd = QuietThreadingHTTPServer(("127.0.0.1", 0), H)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (self.httpd.shutdown(), self.httpd.server_close()))
        self.manager = QueueManager(scheduler=SynchronousScheduler())
        self.addCleanup(self.manager.shutdown, 500)
        self.notes = []
        self.manager.notify.connect(lambda *a: self.notes.append(a))

    def run_download(self, name, **rules):
        self.manager.scan_rules = {"mode": "Risky files", "delete": False, **rules}
        item_id = self.manager.enqueue(
            f"{self.base}/{name}",
            {"_job_kind": DIRECT_KIND, "direct_folder": str(self.tmp), "direct_retries": 0},
            name,
            str(self.tmp),
            website="t",
        )
        self.assertTrue(
            wait_for(lambda: self.manager.get_item(item_id)["status"] in ("Done", "Failed", "Error")),
            self.manager.get_item(item_id)["status"],
        )
        return self.manager.get_item(item_id)

    def calls(self):
        log = self.tmp / "calls.log"
        return log.read_text().splitlines() if log.exists() else []

    def test_a_clean_file_is_scanned_and_completes(self):
        item = self.run_download("clean.zip")
        self.assertEqual((item["status"], item["scan_status"], item["scanner"]), ("Done", "clean", "ClamAV"))
        self.assertEqual(len(self.calls()), 1)

    def test_an_infected_file_fails_and_is_kept_by_default(self):
        item = self.run_download("bad.zip")
        self.assertEqual(item["status"], "Failed")
        self.assertEqual(item["scan_status"], "infected")
        self.assertIn("Virus scan (ClamAV): Eicar-Test-Signature", item["error"])
        self.assertTrue((self.tmp / "bad.zip").exists())
        self.assertTrue(any(n[0] == "Virus found" for n in self.notes))
        self.assertEqual(item["error_category"], "virus")
        time.sleep(0.5)
        self.assertEqual(len(self.manager.queue_items), 1)  # flagged files are never retried automatically

    def test_delete_setting_removes_the_flagged_file(self):
        item = self.run_download("bad.zip", delete=True)
        self.assertEqual(item["status"], "Failed")
        self.assertFalse((self.tmp / "bad.zip").exists())
        self.assertIn("deleted", item["scan_detail"])

    def test_after_download_rules_do_not_run_on_an_infected_file(self):
        from core.processing import post_rules

        self.manager.set_post_download_rules_provider(lambda: [{"name": "x", "kind": "any", "action": "convert_audio"}])
        with patch.object(post_rules, "_apply_one", side_effect=AssertionError("a rule ran on an infected file")):
            item = self.run_download("bad.zip")
        self.assertEqual(item["status"], "Failed")

    def test_scope_modes(self):
        self.run_download("clip.mp4")
        self.assertEqual(self.calls(), [])  # video is not "risky"
        self.run_download("clip2.mp4", mode="All files")
        self.assertEqual(len(self.calls()), 1)
        self.run_download("tool.exe", mode="Off")
        self.assertEqual(len(self.calls()), 1)  # off: nothing new

    def test_no_scanner_installed_still_completes(self):
        with patch.object(S, "find_scanner", return_value=None):
            item = self.run_download("clean.zip")
        self.assertEqual(item["status"], "Done")
        self.assertEqual(item["scan_status"], "unavailable")

    def test_scan_problem_does_not_fail_the_download(self):
        broken = S.Scanner("clamav", str(self.tmp / "missing"), "ClamAV")
        with patch.object(S, "find_scanner", return_value=broken):
            item = self.run_download("clean.zip")
        self.assertEqual((item["status"], item["scan_status"]), ("Done", "error"))

    def test_result_is_in_history_entries(self):
        entries = []
        self.manager.history_entry.connect(entries.append)
        self.run_download("bad.zip")
        self.assertTrue(wait_for(lambda: bool(entries)))
        self.assertEqual(entries[-1].get("scan_status"), "infected")


class Py7zrVersionTests(unittest.TestCase):
    """py7zr 1.1.5 fixed three crafted-archive problems (key-derivation CPU, header parsing, testzip size limit)."""

    def test_the_fixed_py7zr_is_installed(self):
        from importlib.metadata import version

        parts = tuple(int(x) for x in version("py7zr").split(".")[:3])
        self.assertGreaterEqual(parts, (1, 1, 5))
        import Crypto  # the package py7zr 1.1.5 uses for 7z encryption  # noqa: F401


if __name__ == "__main__":
    unittest.main()


class SevenZipListingPrecheckTests(unittest.TestCase):
    def test_traversal_in_listing_is_refused_before_extraction(self):
        from unittest.mock import patch

        from core.processing import archives

        listing = "Path = ok.txt\nSize = 3\n\nPath = ../../evil.txt\nSize = 3\n"
        with tempfile.TemporaryDirectory() as tmp, patch.object(archives, "_run_tool", return_value=(0, listing)):
            with self.assertRaises(archives.ArchiveError):
                archives._precheck_listing("7z", Path(tmp) / "a.7z", Path(tmp) / "out", "", None)

    def test_clean_listing_passes(self):
        from unittest.mock import patch

        from core.processing import archives

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(archives, "_run_tool", return_value=(0, "Path = a/b.txt\nSize = 3\n")),
        ):
            archives._precheck_listing("7z", Path(tmp) / "a.7z", Path(tmp) / "out", "", None)


class ArchiveBudgetTests(unittest.TestCase):
    """TAR, single-stream and listing checks share the budget, cancel and refuse-unsafe rules of the other formats."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.out = self.tmp / "out"
        self.out.mkdir()

    def _tar(self, members, mode="w"):
        import io
        import tarfile

        path = self.tmp / "a.tar"
        with tarfile.open(path, mode) as tf:
            for name, data in members:
                info = tarfile.TarInfo(name)
                info.size = len(data)
                tf.addfile(info, io.BytesIO(data))
        return path

    def test_tar_extracts_and_counts(self):
        from core.processing import archives

        self.assertEqual(archives._extract_tar(self._tar([("a.txt", b"hi"), ("d/b.txt", b"yo")]), self.out), 2)
        self.assertEqual((self.out / "d" / "b.txt").read_bytes(), b"yo")

    def test_tar_traversal_is_refused_before_anything_is_written(self):
        from core.processing import archives

        path = self._tar([("ok.txt", b"1"), ("../evil.txt", b"2")])
        with self.assertRaises(archives.ArchiveError):
            archives._extract_tar(path, self.out)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_tar_with_too_many_members_is_refused(self):
        from unittest.mock import patch

        from core.processing import archives

        path = self._tar([(f"f{i}.txt", b"x") for i in range(5)])
        with patch.object(archives, "MAX_MEMBERS", 3), self.assertRaises(archives.ArchiveError):
            archives._extract_tar(path, self.out)

    def test_tar_larger_than_the_free_space_is_refused(self):
        from collections import namedtuple
        from unittest.mock import patch

        from core.processing import archives

        usage = namedtuple("usage", "total used free")
        path = self._tar([("big.bin", b"x" * 5000)])
        with (
            patch.object(archives.shutil, "disk_usage", return_value=usage(10, 5, 5)),
            self.assertRaises(archives.ArchiveError),
        ):
            archives._extract_tar(path, self.out)

    def test_tar_stops_when_cancelled(self):
        import threading

        from core.processing import archives

        stop = threading.Event()
        stop.set()
        with self.assertRaises(archives.ArchiveError):
            archives._extract_tar(self._tar([("a.txt", b"hi")]), self.out, stop)

    def test_single_gz_is_extracted(self):
        import gzip

        from core.processing import archives

        src = self.tmp / "note.txt.gz"
        src.write_bytes(gzip.compress(b"hello"))
        self.assertEqual(archives._extract_single(src, self.out), 1)
        self.assertEqual((self.out / "note.txt").read_bytes(), b"hello")

    def test_single_gz_that_would_not_fit_is_stopped(self):
        import gzip
        from collections import namedtuple
        from unittest.mock import patch

        from core.processing import archives

        usage = namedtuple("usage", "total used free")
        src = self.tmp / "bomb.bin.gz"
        src.write_bytes(gzip.compress(b"\0" * 4_000_000))
        with (
            patch.object(archives.shutil, "disk_usage", return_value=usage(10, 0, archives.DISK_MARGIN + 1_000_000)),
            self.assertRaises(archives.ArchiveError),
        ):
            archives._extract_single(src, self.out)

    def test_single_gz_stops_when_cancelled(self):
        import gzip
        import threading

        from core.processing import archives

        src = self.tmp / "x.bin.gz"
        src.write_bytes(gzip.compress(b"abc" * 10))
        stop = threading.Event()
        stop.set()
        with self.assertRaises(archives.ArchiveError):
            archives._extract_single(src, self.out, stop)

    def test_a_failed_seven_zip_listing_is_refused_unless_it_only_needs_a_password(self):
        from unittest.mock import patch

        from core.processing import archives

        first = self.tmp / "a.7z"
        with patch.object(archives, "_run_tool", return_value=(2, "ERROR: Cannot open the file as archive")):
            with self.assertRaises(archives.ArchiveError):
                archives._precheck_listing("7z", first, self.out, "", None)
        with patch.object(archives, "_run_tool", return_value=(2, "ERROR: Wrong password")):
            archives._precheck_listing("7z", first, self.out, "", None)

    def test_unrar_listing_refuses_traversal_and_links(self):
        from unittest.mock import patch

        from core.processing import archives

        first = self.tmp / "a.rar"
        bad = "Name: ok.txt\nType: File\nSize: 3\n\nName: ../evil.txt\nType: File\nSize: 3\n"
        link = "Name: l\nType: Symlink\nSize: 0\n"
        good = "Name: a/b.txt\nType: File\nSize: 3\n"
        for listing, ok in ((bad, False), (link, False), (good, True)):
            with patch.object(archives, "_run_tool", return_value=(0, listing)):
                if ok:
                    archives._precheck_unrar("unrar", first, self.out, "", None)
                else:
                    with self.assertRaises(archives.ArchiveError):
                        archives._precheck_unrar("unrar", first, self.out, "", None)


class ArchivePasswordNotOnCommandLineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.out = self.tmp / "out"
        self.out.mkdir()
        self.log = self.tmp / "seen.txt"
        script = self.tmp / "fake7z.py"
        script.write_text(
            "import sys\n"
            f"open({str(self.log)!r}, 'a').write(repr(sys.argv[1:]) + '|' + sys.stdin.readline() + '\\n')\n"
            "print('Path = a.txt'); print('Size = 1')\n",
            encoding="utf-8",
        )
        if os.name == "nt":  # a .cmd launcher: Windows has no #! lines
            fake = self.tmp / "fake7z.cmd"
            fake.write_text(f'@"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
        else:
            fake = self.tmp / "fake7z"
            fake.write_text(f"#!{sys.executable}\n" + script.read_text(encoding="utf-8"), encoding="utf-8")
            fake.chmod(0o755)
        self.fake = str(fake)

    def test_seven_zip_gets_the_password_on_its_input_not_in_its_arguments(self):
        from core.processing import archives

        archives._extract_tool(self.tmp / "a.7z", self.out, "s3cret", None, self.fake, None)
        seen = self.log.read_text(encoding="utf-8")
        self.assertIn("s3cret", seen)
        for line in seen.splitlines():
            args, _, typed = line.partition("|")
            self.assertNotIn("s3cret", args)
        self.assertIn("|s3cret", seen)

    def test_unrar_gets_the_password_on_its_input_not_in_its_arguments(self):
        from core.processing import archives

        archives._extract_tool(self.tmp / "a.rar", self.out, "s3cret", None, None, self.fake)
        lines = [x for x in self.log.read_text(encoding="utf-8").splitlines() if x]
        self.assertEqual(len(lines), 2)  # the listing check and the extraction
        for line in lines:
            args, _, typed = line.partition("|")
            self.assertNotIn("s3cret", args)
            self.assertIn("'-p'", args)  # -p alone: unrar asks, and reads the answer from its input
            self.assertEqual(typed, "s3cret")

    def test_unrar_without_a_password_never_asks(self):
        from core.processing import archives

        archives._extract_tool(self.tmp / "a.rar", self.out, "", None, None, self.fake)
        for line in [x for x in self.log.read_text(encoding="utf-8").splitlines() if x]:
            args, _, typed = line.partition("|")
            self.assertIn("'-p-'", args)
            self.assertEqual(typed, "")

    def test_a_password_with_a_line_break_cannot_type_a_second_answer(self):
        from core.processing import archives

        self.assertEqual(archives._unrar_password("ab\ncd"), ("-p", "abcd\n"))
        self.assertEqual(archives._unrar_password(""), ("-p-", None))

    def test_an_archive_without_a_password_is_run_without_input(self):
        from core.processing import archives

        archives._extract_tool(self.tmp / "a.7z", self.out, "", None, self.fake, None)
        self.assertNotIn("-p", self.log.read_text(encoding="utf-8"))


class ConcurrentDestinationTests(unittest.TestCase):
    """Two post-download rules must never pick the same folder or file name, and a failed one must only clean up
    what it created itself."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_a_failed_extraction_does_not_delete_the_other_ones_folder(self):
        from core.processing import archives
        from core.processing import post_rules as P

        out = self.tmp / "out"
        sources = []
        for name in ("a", "b"):
            folder = self.tmp / name
            folder.mkdir()
            path = folder / "pack.zip"
            with zipfile.ZipFile(path, "w") as z:
                z.writestr("hello.txt", name)
            sources.append(path)
        both_claimed = threading.Barrier(2, timeout=10)
        results, targets = {}, {}

        def fake_extract(src, target, passwords="", abort_event=None):
            targets[src.parent.name] = target
            both_claimed.wait()  # both folders exist before either one finishes
            if src.parent.name == "a":
                raise archives.ArchiveError("boom")
            (target / "hello.txt").write_text("b", encoding="utf-8")
            return 1

        def run(path):
            results[path.parent.name] = P._extract_archive({"dest_folder": str(out), "keep_original": True}, str(path))

        with mock.patch.object(archives, "extract_set", fake_extract):
            threads = [threading.Thread(target=run, args=(p,)) for p in sources]
            for t in threads:
                t.start()
            for t in threads:
                t.join(15)
        self.assertNotEqual(targets["a"], targets["b"])
        self.assertFalse(results["a"]["ok"])
        self.assertTrue(results["b"]["ok"])
        self.assertTrue((targets["b"] / "hello.txt").is_file(), "the failed extraction removed the other's folder")
        self.assertFalse(targets["a"].exists())

    def test_claims_give_every_caller_its_own_name(self):
        from core.processing import post_rules as P

        names, folders = [], []
        lock = threading.Lock()

        def grab():
            file_claim = P.claim_file(self.tmp / "song.mp3")
            folder_claim = P.claim_directory(self.tmp / "album")
            with lock:
                names.append(file_claim)
                folders.append(folder_claim)

        threads = [threading.Thread(target=grab) for _ in range(12)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)
        self.assertEqual(len(set(names)), 12)
        self.assertEqual(len(set(folders)), 12)

    def test_release_removes_only_an_empty_claim(self):
        from core.processing import post_rules as P

        claim = P.claim_file(self.tmp / "x.bin")
        P.release_claim(claim)
        self.assertFalse(claim.exists())
        real = self.tmp / "y.bin"
        real.write_bytes(b"data")
        P.release_claim(real)
        self.assertTrue(real.exists())

    def test_rename_and_move_keep_both_files_when_the_name_is_taken(self):
        from core.processing import post_rules as P

        (self.tmp / "taken.mp3").write_bytes(b"first")
        src = self.tmp / "other.mp3"
        src.write_bytes(b"second")
        outcome = P._rename_file({"name_template": "taken"}, str(src), "")
        self.assertTrue(outcome["ok"])
        self.assertEqual((self.tmp / "taken.mp3").read_bytes(), b"first")
        self.assertEqual(Path(outcome["output_path"]).read_bytes(), b"second")
        dest = self.tmp / "moved"
        dest.mkdir()
        (dest / "taken (1).mp3").write_bytes(b"x")
        moved = P._apply_one({"action": "move", "dest_folder": str(dest)}, outcome["output_path"], None)
        self.assertTrue(moved["ok"], moved)
        self.assertEqual(Path(moved["output_path"]).read_bytes(), b"second")
