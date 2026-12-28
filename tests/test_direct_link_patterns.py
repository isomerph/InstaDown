"""Numbered batch links ([001-100]), recognising files behind addresses with no extension, checksum lists, and the window's paste box sending plain-file links to the direct engine and media links to yt-dlp."""

import shutil
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from unittest.mock import patch

import _testkit  # noqa: F401
from _testkit import QuietThreadingHTTPServer  # noqa: F401
from core.net import link_router
from core.utils import (
    PATTERN_LIMIT,
    check_link_smart,
    expand_url_pattern,
    extract_url_candidates,
    has_url_pattern,
    probe_file_link,
)
from ui.window.services import WindowServices


class PatternTests(unittest.TestCase):
    def test_numbers_keep_their_zero_padding(self):
        self.assertEqual(
            expand_url_pattern("http://h/p[001-003].jpg"),
            ["http://h/p001.jpg", "http://h/p002.jpg", "http://h/p003.jpg"],
        )
        self.assertEqual(expand_url_pattern("http://h/p[8-10].jpg")[-1], "http://h/p10.jpg")
        self.assertEqual(expand_url_pattern("http://h/p[08-10].jpg")[0], "http://h/p08.jpg")

    def test_steps_letters_lists_and_counting_down(self):
        self.assertEqual(expand_url_pattern("http://h/[1-9:4]"), ["http://h/1", "http://h/5", "http://h/9"])
        self.assertEqual(expand_url_pattern("http://h/[a-c]"), ["http://h/a", "http://h/b", "http://h/c"])
        self.assertEqual(expand_url_pattern("http://h/f.[zip,rar]"), ["http://h/f.zip", "http://h/f.rar"])
        self.assertEqual(expand_url_pattern("http://h/[3-1]"), ["http://h/3", "http://h/2", "http://h/1"])

    def test_groups_multiply(self):
        self.assertEqual(len(expand_url_pattern("http://h/[1-3]/[a-b].x")), 6)

    def test_things_that_are_not_patterns_are_left_alone(self):
        for url in ("http://[::1]:8080/a.zip", "http://h/a.zip", "http://h/q?x=[abc]", "http://h/a[1].zip"):
            self.assertEqual(expand_url_pattern(url), [url], url)
            self.assertFalse(has_url_pattern(url), url)

    def test_runaway_ranges_are_capped(self):
        self.assertEqual(expand_url_pattern("http://h/[1-999999]"), ["http://h/[1-999999]"])
        many = expand_url_pattern("http://h/[1-2000]/[1-2000]")
        self.assertEqual(len(many), PATTERN_LIMIT)

    def test_pasted_text_expands_and_has_no_stray_fragment(self):
        found = extract_url_candidates("grab http://h/p[08-11].zip please\nhttp://[::1]/x.zip")
        self.assertEqual(
            found,
            ["http://h/p08.zip", "http://h/p09.zip", "http://h/p10.zip", "http://h/p11.zip", "http://[::1]/x.zip"],
        )
        only_line = extract_url_candidates("http://h/p[1-2].zip")
        self.assertEqual(only_line, ["http://h/p1.zip", "http://h/p2.zip"])


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    ROUTES = {
        "/get?id=7": ("application/zip", {"Content-Disposition": 'attachment; filename="pack.zip"'}),
        "/dl": ("application/octet-stream", {}),
        "/disc": ("application/x-iso9660-image", {}),
        "/page": ("text/html; charset=utf-8", {}),
        "/watch": ("video/mp4", {}),
        "/feed": ("application/json", {}),
        "/csv?id=1": ("text/csv", {"Content-Disposition": "attachment; filename=data.csv"}),
    }

    def _send(self, head_only):
        route = self.ROUTES.get(self.path)
        if route is None:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        ctype, extra = route
        body = b"x" * 1234
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in extra.items():
            self.send_header(k, v)
        self.end_headers()
        if not head_only:
            self.wfile.write(body)

    def do_HEAD(self):
        self._send(True)

    def do_GET(self):
        self._send(False)


class ProbeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = QuietThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def test_attachment_without_extension_is_a_file(self):
        result = probe_file_link(self.base + "/get?id=7")
        self.assertTrue(result["direct"])
        self.assertEqual(result["info"]["title"], "pack.zip")
        self.assertEqual(result["file_kind"], "archive")
        self.assertEqual(result["size_bytes"], 1234)

    def test_content_type_decides_when_there_is_no_name(self):
        result = probe_file_link(self.base + "/disc")
        self.assertEqual(result["file_kind"], "disc")
        self.assertTrue(probe_file_link(self.base + "/dl")["direct"])

    def test_pages_media_and_json_are_left_to_ytdlp(self):
        for path in ("/page", "/watch", "/feed", "/missing"):
            self.assertIsNone(probe_file_link(self.base + path), path)

    def test_a_text_attachment_with_a_name_is_still_a_file(self):
        self.assertEqual(probe_file_link(self.base + "/csv?id=1")["file_kind"], "document")

    def test_unreachable_or_odd_links_give_none(self):
        self.assertIsNone(probe_file_link("ftp://h/x"))
        self.assertIsNone(probe_file_link("http://127.0.0.1:9/nothing", timeout=1))

    def test_smart_check_falls_back_only_for_unsupported_links(self):
        unsupported = {"valid": False, "error": "ERROR: Unsupported URL: http://x/get?id=7"}
        with patch.object(link_router, "check_link_status", return_value=unsupported):
            self.assertTrue(check_link_smart(self.base + "/get?id=7")["direct"])
            self.assertFalse(check_link_smart(self.base + "/page")["valid"])
        other = {"valid": False, "error": "HTTP Error 403: Forbidden"}
        with (
            patch.object(link_router, "check_link_status", return_value=other),
            patch.object(link_router, "probe_file_link", side_effect=AssertionError("probed")),
        ):
            self.assertEqual(check_link_smart(self.base + "/get?id=7"), other)
        ok = {"valid": True}
        with patch.object(link_router, "check_link_status", return_value=ok):
            self.assertEqual(check_link_smart("http://y/watch?v=1"), ok)


_testkit.install_quiet_qt_handler()


from PySide6.QtWidgets import QApplication, QMessageBox

from ui.toolkit import kit as theme

app = None


def _setup_window_link_routing():
    global app
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(theme.build_stylesheet("light"))


class _Handler(BaseHTTPRequestHandler):
    def do_HEAD(self):
        self.send_response(200)
        self.send_header("Content-Length", "1234")
        self.end_headers()

    def log_message(self, *args):
        pass


class WindowLinkRoutingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from ui import main

        cls.patchers = [
            patch("ui.queue_view.lists_history.save_history", return_value=True),
            patch("core.downloads.state_store.save_queue_state", return_value=True),
            patch.object(QMessageBox, "question", return_value=QMessageBox.Yes),
        ]
        for p in cls.patchers:
            p.start()
        cls.win = main.DownloaderWindow(services=WindowServices.quiet())
        cls.httpd = QuietThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.httpd.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.win._force_exit = True
        for p in cls.patchers:
            p.stop()
        cls.win.close()

    def _wait_for_check(self, url):
        deadline = time.time() + 15
        while time.time() < deadline:
            app.processEvents()
            tab = self.win.video_tabs.get(url)
            if tab is not None and tab.check_result:
                return tab.check_result
            time.sleep(0.02)
        self.fail("link check never finished")

    def test_file_link_is_checked_without_yt_dlp_and_queued_as_a_direct_job(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        self.win.folder_edit.setText(str(folder))
        url = self.base + "/archive.zip"
        self.win.url_text.setPlainText(url)
        self.win._scan_urls()
        result = self._wait_for_check(url)
        self.assertTrue(result["valid"] and result["direct"])
        self.assertEqual(result["size_bytes"], 1234)
        self.assertEqual(result["info"]["title"], "archive.zip")
        queued = []
        with patch(
            "core.downloads.queue_manager.DownloadJob.enqueue_with", lambda job, manager, **kw: queued.append(job)
        ):
            self.win._add_all_to_queue()
        self.assertEqual(len(queued), 1)
        job = queued[0]
        self.assertEqual(job.options["_job_kind"], "direct")
        self.assertEqual(job.url, url)
        self.assertEqual(job.options["direct_folder"], str(folder))
        self.win.url_text.setPlainText("")
        self.win._scan_urls()

    def test_a_sha256_after_the_link_is_passed_to_the_direct_job(self):
        digest = "cd" * 32
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        self.win.folder_edit.setText(str(folder))
        url = self.base + "/with-hash.zip"
        self.win.url_text.setPlainText(f"{url} sha256:{digest.upper()}")
        self.win._scan_urls()
        self._wait_for_check(url)
        queued = []
        with patch(
            "core.downloads.queue_manager.DownloadJob.enqueue_with", lambda job, manager, **kw: queued.append(job)
        ):
            self.win._add_all_to_queue()
        self.assertEqual(queued[0].options["direct_sha256"], digest)
        self.win.url_text.setPlainText("")
        self.win._scan_urls()

    def test_a_named_package_gets_its_own_folder_and_one_queue_group(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        self.win.folder_edit.setText(str(folder))
        urls = [self.base + "/one.zip", self.base + "/two.zip"]
        self.win.url_text.setPlainText("\n".join(urls))
        self.win._scan_urls()
        for url in urls:
            self._wait_for_check(url)
        self.win.package_edit.setText("  My: pack/../ ")
        queued = []
        with patch(
            "core.downloads.queue_manager.DownloadJob.enqueue_with", lambda job, manager, **kw: queued.append(job)
        ):
            self.win._add_all_to_queue()
        self.assertEqual(len(queued), 2)
        self.assertEqual({job.group_title for job in queued}, {"My pack"})
        self.assertEqual(len({job.group_id for job in queued}), 1)
        for job in queued:
            self.assertEqual(job.options["direct_folder"], str(folder / "My pack"))
        self.assertTrue((folder / "My pack").is_dir())
        self.assertEqual(self.win.package_edit.text(), "")  # the name is for one batch only
        self.win.url_text.setPlainText("")
        self.win._scan_urls()

    def test_without_a_package_name_nothing_is_grouped(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        self.win.folder_edit.setText(str(folder))
        url = self.base + "/solo.zip"
        self.win.url_text.setPlainText(url)
        self.win._scan_urls()
        self._wait_for_check(url)
        self.win.package_edit.clear()
        queued = []
        with patch(
            "core.downloads.queue_manager.DownloadJob.enqueue_with", lambda job, manager, **kw: queued.append(job)
        ):
            self.win._add_all_to_queue()
        self.assertIsNone(queued[0].group_id)
        self.assertEqual(queued[0].options["direct_folder"], str(folder))
        self.win.url_text.setPlainText("")
        self.win._scan_urls()


class ChecksumTextTests(unittest.TestCase):
    def test_only_unambiguous_lines_get_a_hash(self):
        from core.utils import checksums_from_text

        h = "ab" * 32
        text = (
            f"https://a.test/x.iso sha256:{h.upper()}\n"
            f"https://a.test/two {h} {h}\n"
            f"https://a.test/1 https://a.test/2 {h}\n"
            "https://a.test/plain\n"
            f"https://a.test/short {h[:63]}"
        )
        self.assertEqual(checksums_from_text(text), {"https://a.test/x.iso": h})


class ClassifyTests(unittest.TestCase):
    def test_media_pages_and_files(self):
        from core.utils import DIRECT, MEDIA, classify_url

        self.assertEqual(classify_url("https://example.com/a.zip", is_media_site=lambda u: False), DIRECT)
        self.assertEqual(classify_url("https://example.com/watch?v=1"), MEDIA)


def setUpModule():
    _setup_window_link_routing()


if __name__ == "__main__":
    unittest.main()
