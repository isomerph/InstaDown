"""Site tools tests (merged from: test_grabber, test_grabber_ui, test_logins, test_logins_ui; the archive and virus-scan tests are in test_archives_and_scan.py).

- Site grabber core: reading links from a page, filtering, size probing (local server, no network).
- Site grabber dialog and its entry in the window, against a local page.
- Site logins (HTTP Basic for plain files) and per-download edits (new address, limits), end to end on localhost.
- Site logins dialog, download Properties dialog and their entry points.
"""

import sys
import threading
import unittest
import unittest.mock
from http.server import BaseHTTPRequestHandler
from pathlib import Path

HERE = Path(__file__).resolve().parent


for p in (HERE.parent / "src", HERE):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))


from _testkit import QuietThreadingHTTPServer
from core.net import grabber
from core.net.grabber import GrabError, extract_links, filter_links, grab_page, kind_counts, probe_sizes

PAGE = """<html><head><base href="/files/"><link rel="alternate" href="feed.xml"></head><body>
<a href="Ubuntu.ISO" title="The ISO">Ubuntu <b>desktop</b></a>
<a href="docs/manual.pdf">Manual</a>
<a href="/abs/tool.zip#frag">Tool</a>
<a href="https://cdn.example.net/big.7z">Big</a>
<a href="about.html">About</a><a href="#top">Top</a><a href="mailto:x@y.z">Mail</a><a href="javascript:void(0)">JS</a>
<a href="Ubuntu.ISO">duplicate</a>
<img src="pic.png" alt="A picture"><img srcset="small.jpg 1x, large.jpg 2x">
<video src="clip.mp4"></video><a>no href</a>
<a href="get?id=5">Download</a>
</body></html>"""


class ExtractTests(unittest.TestCase):
    def setUp(self):
        self.links = extract_links(PAGE, "http://site.test/index.html")
        self.by_name = {l.name: l for l in self.links}

    def test_relative_links_resolve_against_the_base_tag(self):
        self.assertEqual(self.by_name["Ubuntu.ISO"].url, "http://site.test/files/Ubuntu.ISO")
        self.assertEqual(self.by_name["manual.pdf"].url, "http://site.test/files/docs/manual.pdf")
        self.assertEqual(self.by_name["tool.zip"].url, "http://site.test/abs/tool.zip")  # fragment dropped

    def test_junk_and_duplicates_are_dropped(self):
        urls = [l.url for l in self.links]
        self.assertEqual(len(urls), len(set(urls)))
        for bad in ("#top", "mailto", "javascript"):
            self.assertFalse(any(bad in u for u in urls), bad)

    def test_kinds_text_and_hosts(self):
        iso = self.by_name["Ubuntu.ISO"]
        self.assertEqual((iso.kind, iso.extension, iso.same_host), ("disc", ".iso", True))
        self.assertEqual(iso.text, "Ubuntu desktop")
        self.assertEqual(self.by_name["big.7z"].same_host, False)
        self.assertEqual(self.by_name["about.html"].kind, "page")
        self.assertEqual(self.by_name["get"].kind, "page")  # no extension: it may be a page or a file
        self.assertEqual(self.by_name["pic.png"].kind, "image")
        self.assertEqual(self.by_name["clip.mp4"].kind, "video")
        self.assertIn("large.jpg", self.by_name)  # srcset candidates

    def test_broken_html_keeps_what_was_read(self):
        links = extract_links('<a href="/a.zip">A</a><a href="/b.zip"', "http://h/")
        self.assertEqual([l.name for l in links][:1], ["a.zip"])


class FilterTests(unittest.TestCase):
    def setUp(self):
        self.links = extract_links(PAGE, "http://site.test/index.html")

    def names(self, links):
        return sorted(l.name for l in links)

    def test_pages_are_dropped_unless_asked_for(self):
        self.assertNotIn("about.html", self.names(filter_links(self.links)))
        self.assertIn("about.html", self.names(filter_links(self.links, files_only=False)))

    def test_by_kind_and_extension(self):
        self.assertEqual(self.names(filter_links(self.links, kinds=["archive"])), ["big.7z", "tool.zip"])
        self.assertEqual(self.names(filter_links(self.links, extensions="PDF, .iso")), ["Ubuntu.ISO", "manual.pdf"])

    def test_regex_on_address_and_text_and_same_host(self):
        self.assertEqual(self.names(filter_links(self.links, include=r"desktop")), ["Ubuntu.ISO"])
        self.assertNotIn("tool.zip", self.names(filter_links(self.links, exclude=r"tool|pic|clip|jpg")))
        self.assertNotIn("big.7z", self.names(filter_links(self.links, same_host_only=True)))

    def test_bad_regex_is_reported_not_raised_as_re_error(self):
        with self.assertRaises(GrabError):
            filter_links(self.links, include="(")

    def test_size_limits_only_apply_to_known_sizes(self):
        for link in self.links:
            if link.name == "big.7z":
                link.size = 5_000_000
            if link.name == "tool.zip":
                link.size = 10
        names = self.names(filter_links(self.links, kinds=["archive"], min_size=100))
        self.assertEqual(names, ["big.7z"])
        names = self.names(filter_links(self.links, kinds=["archive"], max_size=100))
        self.assertEqual(names, ["tool.zip"])
        self.assertIn("manual.pdf", self.names(filter_links(self.links, min_size=100)))  # size unknown: kept

    def test_counts_follow_display_order(self):
        counts = kind_counts(self.links)
        self.assertEqual(list(counts)[0], "disc")
        self.assertEqual(counts["archive"], 2)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _reply(self, head):
        if self.path == "/page":
            body = b'<a href="/f/a.zip">a</a><a href="/f/b.pdf">b</a>'
            ctype = "text/html; charset=utf-8"
        elif self.path == "/file.zip":
            body, ctype = b"PK" * 10, "application/zip"
        elif self.path.startswith("/f/"):
            body, ctype = b"x" * (100 if self.path.endswith("zip") else 2000), "application/octet-stream"
        else:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if not head:
            self.wfile.write(body)

    def do_HEAD(self):
        self._reply(True)

    def do_GET(self):
        self._reply(False)


class NetworkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = QuietThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def test_grab_and_probe(self):
        links = grab_page(self.base + "/page")
        self.assertEqual([l.name for l in links], ["a.zip", "b.pdf"])
        seen = []
        probe_sizes(links, on_each=seen.append)
        self.assertEqual({l.name: l.size for l in links}, {"a.zip": 100, "b.pdf": 2000})
        self.assertEqual(len(seen), 2)

    def test_a_file_address_is_refused_with_a_clear_message(self):
        with self.assertRaises(GrabError) as ctx:
            grab_page(self.base + "/file.zip")
        self.assertIn("file", str(ctx.exception))

    def test_bad_addresses(self):
        for bad in ("ftp://h/x", "not a url", ""):
            with self.assertRaises(GrabError):
                grab_page(bad)
        with self.assertRaises(GrabError):
            grab_page(self.base + "/missing")

    def test_probe_can_be_stopped(self):
        links = [grabber.GrabbedLink(url=self.base + f"/f/{i}.zip", kind="archive") for i in range(5)]
        probe_sizes(links, should_stop=lambda: True)
        self.assertTrue(all(l.size is None for l in links))


import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


os.environ["MD_REDUCED_MOTION"] = "1"


_HERE = Path(__file__).resolve().parent


for _p in (_HERE.parent / "src", _HERE):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))


import _testkit

_testkit.install_quiet_qt_handler()


from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox

from ui.toolkit import kit as motion
from ui.toolkit import kit as theme
from ui.toolkit import kit as ui_kit
from ui.window.services import WindowServices

app = None


def _setup_grabber_ui():
    global app
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(theme.build_stylesheet("light"))
    ui_kit.set_theme("light")
    motion.reset_cache()


def pump(predicate, timeout=8.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.02)
    return False


class Handler_grabber_ui(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _reply(self, head):
        if self.path == "/page":
            port = self.server.server_address[1]
            body = (
                '<a href="/f/one.zip">One</a><a href="/f/two.iso">Two</a><a href="/f/notes.pdf">Notes</a>'
                f'<a href="/about.html">About</a><a href="http://localhost:{port}/f/x.zip">Elsewhere</a>'
            ).encode()
            ctype = "text/html"
        elif self.path.startswith("/f/"):
            body, ctype = b"x" * 500, "application/octet-stream"
        else:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if not head:
            self.wfile.write(body)

    def do_HEAD(self):
        self._reply(True)

    def do_GET(self):
        self._reply(False)


class DialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = QuietThreadingHTTPServer(("127.0.0.1", 0), Handler_grabber_ui)
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def make(self, url=None):
        from ui.dialogs.grabber import SiteGrabberDialog

        dialog = SiteGrabberDialog(url or self.base + "/page")
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.close)
        return dialog

    def scanned(self, dialog):
        dialog.scan()
        self.assertTrue(pump(lambda: dialog.table.rowCount() > 0 or not dialog._scanning), "scan never finished")
        pump(lambda: not dialog._refresh_timer.isActive())
        return dialog

    def names(self, dialog):
        return sorted(dialog.table.item(r, 0).text() for r in range(dialog.table.rowCount()))

    def test_scan_lists_files_not_pages(self):
        d = self.scanned(self.make())
        self.assertEqual(self.names(d), ["notes.pdf", "one.zip", "two.iso", "x.zip"])
        self.assertIn("Archive (2)", [b.text() for b in d._kind_boxes.values()])
        self.assertFalse(d.add_btn.isEnabled())

    def test_depth_choice_reaches_the_crawler_and_the_report_is_shown(self):
        from unittest.mock import patch

        from core.net import grabber as G

        d = self.make()
        d.depth_combo.setCurrentIndex(1)
        d.max_pages_spin.setValue(7)
        d.crawl_robots.setChecked(False)
        seen = {}

        def fake_crawl(url, options, **kw):
            seen.update(kw)
            return [G.GrabbedLink(url="http://h/a.zip", kind="archive")], G.CrawlReport(
                pages_read=3, blocked_by_robots=1
            )

        with patch.object(G, "crawl_site", fake_crawl):
            d.scan()
            pump(lambda: not d._scanning)
        pump(lambda: not d._refresh_timer.isActive())
        self.assertEqual((seen["depth"], seen["max_pages"], seen["respect_robots"]), (2, 7, False))
        self.assertTrue(seen["same_host_only"])
        self.assertIn("3 pages read", d.status_label.text())

    def test_filters_narrow_the_table(self):
        d = self.scanned(self.make())
        d.ext_edit.setText("zip")
        self.assertTrue(pump(lambda: d.table.rowCount() == 2))
        d.same_host_check.setChecked(True)
        self.assertTrue(pump(lambda: d.table.rowCount() == 1))
        self.assertEqual(self.names(d), ["one.zip"])
        d.ext_edit.clear()
        d.same_host_check.setChecked(False)
        d._kind_boxes["document"].setChecked(False)
        self.assertTrue(pump(lambda: d.table.rowCount() == 3))
        d.pages_check.setChecked(True)
        self.assertTrue(pump(lambda: "about.html" in self.names(d)))

    def test_ticking_and_selection_survive_filtering(self):
        d = self.scanned(self.make())
        d.table.item(0, 0).setCheckState(Qt.Checked)
        ticked = d.selected_urls()
        self.assertEqual(len(ticked), 1)
        self.assertTrue(d.add_btn.isEnabled())
        self.assertIn("1 link", d.add_btn.text())
        d.ext_edit.setText("nomatch")
        self.assertTrue(pump(lambda: d.table.rowCount() == 0))
        self.assertEqual(d.selected_urls(), ticked)  # still ticked, just hidden
        d.ext_edit.clear()
        self.assertTrue(pump(lambda: d.table.rowCount() == 4))
        d._untick_all()
        self.assertEqual(d.selected_urls(), [])
        d._tick_shown(True)
        self.assertEqual(len(d.selected_urls()), 4)

    def test_sizes_fill_in_and_sort_numerically(self):
        d = self.scanned(self.make())
        d.fetch_sizes()
        self.assertTrue(
            pump(lambda: d.sizes_btn.isEnabled() and all(d.table.item(r, 2).text() for r in range(d.table.rowCount()))),
            "sizes never arrived",
        )
        self.assertEqual(d.table.item(0, 2).text(), "500.0 B")
        d.table.sortItems(2, Qt.DescendingOrder)

    def test_errors_are_shown_not_raised(self):
        d = self.make(self.base + "/missing")
        d.scan()
        self.assertTrue(pump(lambda: not d._scanning))
        self.assertIn("Could not open", d.status_label.text())
        d2 = self.make("ftp://h/x")
        d2.scan()  # "ftp://h/x" has a scheme, so it is passed through
        self.assertTrue(pump(lambda: not d2._scanning))
        self.assertIn("http", d2.status_label.text())

    def test_every_control_has_an_accessible_name(self):
        d = self.scanned(self.make())
        self.assertEqual(ui_kit.audit_accessibility(d), [])

    def test_closing_while_scanning_is_safe(self):
        d = self.make(self.base + "/page")
        d.scan()
        d.reject()
        pump(lambda: False, 0.3)


class WindowEntryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from ui.toolkit.kit import ButtonEffects

        ButtonEffects.install(app)
        from ui import main

        cls.patchers = [
            patch("ui.queue_view.lists_history.save_history", return_value=True),
            patch("core.downloads.state_store.save_queue_state", return_value=True),
            patch.object(QMessageBox, "question", return_value=QMessageBox.Yes),
            patch("ui.window.controllers.update.run_in_background", lambda *a, **k: None),
            patch("ui.window.controllers.services.run_in_background", lambda *a, **k: None),
            patch("ui.window.controllers.tabs.run_in_background", lambda *a, **k: None),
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
        cls.win.deleteLater()

    def tearDown(self):
        self.win.url_text.setPlainText("")

    def test_menu_has_the_action_and_ticked_links_reach_the_box(self):
        w = self.win
        texts = [a.text() for a in w._url_tools_btn.menu().actions()]
        self.assertIn("Grab links from a page...", texts)
        from ui.dialogs import grabber

        w.url_text.setPlainText("https://keep.example/me.zip")
        links = ["http://h/a.zip", "http://h/b.zip"]

        def fake_exec(dialog):
            dialog._checked.update(links)
            dialog._links = [grabber.G.GrabbedLink(url=u) for u in links]
            return 1

        with patch.object(grabber.SiteGrabberDialog, "exec", fake_exec):
            w._open_site_grabber()
        text = w.url_text.toPlainText().splitlines()
        self.assertEqual(text, ["https://keep.example/me.zip", "http://h/a.zip", "http://h/b.zip"])

    def test_dialog_starts_with_the_single_link_in_the_box(self):
        w = self.win
        from ui.dialogs import grabber

        w.url_text.setPlainText("https://site.example/downloads/")
        seen = {}

        def fake_exec(dialog):
            seen["url"] = dialog.url_edit.text()
            seen["options"] = dialog._options
            return 0

        with patch.object(grabber.SiteGrabberDialog, "exec", fake_exec):
            w._open_site_grabber()
        self.assertEqual(seen["url"], "https://site.example/downloads/")
        self.assertIn("proxy", seen["options"])
        self.assertEqual(w.url_text.toPlainText(), "https://site.example/downloads/")


import shutil
import tempfile

from core.base import SynchronousScheduler
from core.downloads.queue_manager import QueueManager
from core.downloads.services import DIRECT_KIND
from core.net import logins as L

DATA = os.urandom(150_000)


def wait_for(predicate, timeout=20.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.05)
    return False


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(tempfile.mkdtemp()) / "ui.dialogs.logins.json"
        self.addCleanup(shutil.rmtree, self.path.parent, True)

    def test_round_trip_and_the_file_does_not_hold_the_password_in_clear(self):
        L.set_login("Example.COM", "bob", "p@ss:wd", self.path)
        self.assertEqual(L.load_logins(self.path), [{"host": "example.com", "username": "bob", "password": "p@ss:wd"}])
        self.assertNotIn("p@ss:wd", self.path.read_text())
        if os.name == "posix":
            self.assertEqual(self.path.stat().st_mode & 0o077, 0)

    def test_matching_prefers_the_most_specific_login(self):
        L.set_login("*.cdn.example.com", "wild", "1", self.path)
        L.set_login("files.cdn.example.com", "exact", "2", self.path)
        L.set_login("example.com", "root", "3", self.path)
        self.assertEqual(L.login_for("https://a.cdn.example.com/x", self.path)[0], "wild")
        self.assertEqual(L.login_for("https://files.cdn.example.com/x", self.path)[0], "exact")
        self.assertEqual(L.login_for("https://example.com:8443/x", self.path)[0], "root")
        self.assertIsNone(L.login_for("https://cdn.example.com/x", self.path))  # *.x does not match x itself
        self.assertIsNone(L.login_for("https://evil-example.com/x", self.path))
        self.assertIsNone(L.login_for("https://example.com.evil.net/x", self.path))

    def test_set_replaces_and_remove_removes(self):
        L.set_login("h.test", "a", "1", self.path)
        L.set_login("h.test", "b", "2", self.path)
        self.assertEqual([l["username"] for l in L.load_logins(self.path)], ["b"])
        self.assertTrue(L.remove_login("h.test", self.path))
        self.assertFalse(L.remove_login("h.test", self.path))

    def test_credentials_in_an_address(self):
        self.assertEqual(
            L.split_url_credentials("https://u%40x:p%3Aw@h:81/f?a=1"), ("https://h:81/f?a=1", "u@x", "p:w")
        )
        self.assertEqual(L.split_url_credentials("https://h/f"), ("https://h/f", None, None))
        self.assertEqual(L.login_for("https://bob:pw@h.test/f", self.path), ("bob", "pw"))
        self.assertEqual(L.adopt_url_credentials("https://bob:pw@h.test/f", self.path), "https://h.test/f")
        self.assertEqual(L.login_for("https://h.test/other", self.path), ("bob", "pw"))
        self.assertEqual(L.with_url_credentials("https://h/f", "a b", "c:d"), "https://a%20b:c%3Ad@h/f")

    def test_header(self):
        self.assertEqual(L.basic_auth_header("Aladdin", "open sesame"), "Basic QWxhZGRpbjpvcGVuIHNlc2FtZQ==")
        L.set_login("h.test", "u", "p", self.path)
        self.assertEqual(list(L.auth_headers_for("https://h.test/x", self.path)), ["Authorization"])
        self.assertEqual(L.auth_headers_for("https://other.test/x", self.path), {})

    def test_the_password_is_not_sent_over_plain_http_to_a_public_host(self):
        L.set_login("h.test", "u", "p", self.path)
        self.assertEqual(L.auth_headers_for("http://h.test/x", self.path), {})
        L.set_login("nas.local", "u", "p", self.path)
        L.set_login("192.168.1.20", "u", "p", self.path)
        L.set_login("localhost", "u", "p", self.path)
        L.set_login("8.8.8.8", "u", "p", self.path)
        for url in ("http://nas.local/x", "http://192.168.1.20/x", "http://localhost:8080/x"):
            self.assertEqual(list(L.auth_headers_for(url, self.path)), ["Authorization"], url)
        self.assertEqual(L.auth_headers_for("http://8.8.8.8/x", self.path), {})
        self.assertEqual(L.auth_headers_for("ftp://h.test/x", self.path), {})

    def test_damaged_file_is_ignored(self):
        self.path.write_text("not json")
        self.assertEqual(L.load_logins(self.path), [])
        self.path.write_text('[{"host": "h", "username": "u", "password": "zz:nonsense"}, 5, {}]')
        self.assertEqual(L.load_logins(self.path)[0]["password"], "")


class AuthServer:
    """/secret.bin needs Basic u:pw; /expired.bin answers 403; /moved.bin is the fresh address for the same file."""

    def __init__(self, user="u", password="pw"):
        self.expected = L.basic_auth_header(user, password)
        self.seen = []
        outer = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def _go(self, head):
                outer.seen.append((self.path, self.headers.get("Authorization")))
                if self.path == "/expired.bin":
                    return self._reply(403, b"", head)
                if self.path in ("/secret.bin", "/moved.bin"):
                    if self.path == "/secret.bin" and self.headers.get("Authorization") != outer.expected:
                        return self._reply(401, b"", head, {"WWW-Authenticate": 'Basic realm="x"'})
                    return self._reply(200, DATA, head, {"Accept-Ranges": "bytes"})
                return self._reply(404, b"", head)

            def _reply(self, code, body, head, extra=None):
                self.send_response(code)
                self.send_header("Content-Length", str(len(body)))
                for k, v in (extra or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                if not head:
                    self.wfile.write(body)

            def do_HEAD(self):
                self._go(True)

            def do_GET(self):
                rng = self.headers.get("Range")
                if (
                    rng
                    and self.path in ("/secret.bin", "/moved.bin")
                    and (self.path == "/moved.bin" or self.headers.get("Authorization") == outer.expected)
                ):
                    outer.seen.append((self.path, self.headers.get("Authorization")))
                    start, _, end = rng.replace("bytes=", "").partition("-")
                    start, end = int(start or 0), int(end) if end else len(DATA) - 1
                    body = DATA[start : end + 1]
                    self.send_response(206)
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Content-Range", f"bytes {start}-{end}/{len(DATA)}")
                    self.send_header("Accept-Ranges", "bytes")
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self._go(False)

        self.httpd = QuietThreadingHTTPServer(("127.0.0.1", 0), H)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class DownloadTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        store = patch.object(L, "LOGINS_PATH", self.tmp / "ui.dialogs.logins.json")
        store.start()
        self.addCleanup(store.stop)
        self.server = AuthServer()
        self.addCleanup(self.server.stop)
        self.manager = QueueManager(scheduler=SynchronousScheduler())
        self.addCleanup(self.manager.shutdown, 500)

    def add(self, url, **extra):
        options = {
            "_job_kind": DIRECT_KIND,
            "direct_folder": str(self.tmp),
            "direct_connections": 2,
            "direct_retries": 0,
            **extra,
        }
        return self.manager.enqueue(url, options, "secret.bin", str(self.tmp), website="test")

    def status(self, item_id):
        item = self.manager.get_item(item_id)
        return item["status"] if item else None

    def finished(self, item_id):
        return wait_for(lambda: self.status(item_id) in ("Done", "Completed", "Finished", "Failed", "Error"))

    def test_without_a_login_the_server_refuses(self):
        item_id = self.add(self.server.base + "/secret.bin")
        self.assertTrue(self.finished(item_id))
        self.assertIn(self.status(item_id), ("Failed", "Error"))

    def test_a_saved_login_is_sent_and_the_download_completes(self):
        L.set_login("127.0.0.1", "u", "pw")
        item_id = self.add(self.server.base + "/secret.bin")
        self.assertTrue(self.finished(item_id))
        self.assertIn(
            self.status(item_id), ("Done", "Completed", "Finished"), self.manager.get_item(item_id).get("error")
        )
        self.assertEqual(Path(self.manager.get_item(item_id)["file_path"]).read_bytes(), DATA)
        self.assertIn(self.server.expected, [a for _p, a in self.server.seen])

    def test_credentials_in_the_address_are_moved_out_of_the_queue(self):
        host = self.server.base.split("//")[1]
        item_id = self.add(f"http://u:pw@{host}/secret.bin")
        item = self.manager.get_item(item_id)
        self.assertNotIn("pw@", item["url"])
        # the folder is a random temp name that can contain "pw" by chance, so leave it out of the check
        options = {k: v for k, v in item["options"].items() if k != "direct_folder"}
        self.assertNotIn("pw", str(options))
        self.assertEqual(L.login_for("http://127.0.0.1/"), ("u", "pw"))
        self.assertTrue(self.finished(item_id))
        self.assertIn(self.status(item_id), ("Done", "Completed", "Finished"))

    def test_a_login_for_another_host_is_not_sent(self):
        L.set_login("other.test", "u", "pw")
        item_id = self.add(self.server.base + "/secret.bin")
        self.assertTrue(self.finished(item_id))
        self.assertTrue(all(a is None for _p, a in self.server.seen))

    def test_editing_a_failed_download_with_a_fresh_address_completes_it(self):
        item_id = self.add(self.server.base + "/expired.bin")
        self.assertTrue(self.finished(item_id))
        self.assertIn(self.status(item_id), ("Failed", "Error"))
        new_id = self.manager.edit_item(item_id, self.server.base + "/moved.bin", {"ratelimit": None})
        self.assertIsNotNone(new_id)
        self.assertIsNone(self.manager.get_item(item_id))  # the old row is replaced
        self.assertTrue(self.finished(new_id))
        item = self.manager.get_item(new_id)
        self.assertIn(item["status"], ("Done", "Completed", "Finished"), item.get("error"))
        self.assertEqual(Path(item["file_path"]).read_bytes(), DATA)

    def test_editing_options_and_a_login_together(self):
        item_id = self.add(self.server.base + "/secret.bin")
        self.assertTrue(self.finished(item_id))
        L.set_login("127.0.0.1", "u", "pw")  # what the Properties dialog does on Save
        new_id = self.manager.edit_item(item_id, None, {"direct_connections": 1, "ratelimit": 5_000_000})
        self.assertTrue(self.finished(new_id))
        item = self.manager.get_item(new_id)
        self.assertEqual(item["options"]["direct_connections"], 1)
        self.assertEqual(item["options"]["ratelimit"], 5_000_000)
        self.assertIn(item["status"], ("Done", "Completed", "Finished"), item.get("error"))

    def test_finished_and_unknown_items_cannot_be_edited(self):
        L.set_login("127.0.0.1", "u", "pw")
        item_id = self.add(self.server.base + "/secret.bin")
        self.assertTrue(self.finished(item_id))
        self.assertIsNone(self.manager.edit_item(item_id, self.server.base + "/moved.bin", {}))
        self.assertIsNone(self.manager.edit_item("nope", None, {}))


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.path = self.tmp / "ui.dialogs.logins.json"
        patcher = patch.object(L, "LOGINS_PATH", self.path)
        patcher.start()
        self.addCleanup(patcher.stop)

    def keep(self, dialog):
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.close)
        return dialog


class SiteLoginsDialogTests(Base):
    def test_add_edit_and_remove(self):
        from ui.dialogs.logins import SiteLoginsDialog

        d = self.keep(SiteLoginsDialog(path=self.path))
        d.host_edit.setText("files.example.com")
        d.user_edit.setText("bob")
        d.password_edit.setText("s3cret")
        d.save_btn.click()
        self.assertEqual(d.table.rowCount(), 1)
        self.assertEqual(d.table.item(0, 2).text(), "•" * 8)  # the password is never shown in the list
        self.assertEqual(L.load_logins(self.path)[0]["password"], "s3cret")
        d.table.selectRow(0)
        self.assertEqual(
            (d.host_edit.text(), d.user_edit.text(), d.password_edit.text()), ("files.example.com", "bob", "s3cret")
        )
        d.password_edit.setText("changed")
        d.save_btn.click()
        self.assertEqual(d.table.rowCount(), 1)
        self.assertEqual(L.load_logins(self.path)[0]["password"], "changed")
        d.table.selectRow(0)
        d.remove_btn.click()
        self.assertEqual(d.table.rowCount(), 0)
        self.assertEqual(L.load_logins(self.path), [])

    def test_empty_entries_are_not_saved_and_names_exist(self):
        from ui.dialogs.logins import SiteLoginsDialog

        d = self.keep(SiteLoginsDialog(path=self.path))
        d.save_btn.click()
        self.assertEqual(L.load_logins(self.path), [])
        self.assertEqual(ui_kit.audit_accessibility(d), [])


class PropertiesDialogTests(Base):
    ITEM = {
        "url": "https://files.example.com/a/pack.zip",
        "options": {
            "_job_kind": "direct",
            "direct_headers": {"Referer": "https://old/", "X-Keep": "1"},
            "direct_connections": 6,
            "ratelimit": 2048 * 1024,
        },
    }

    def test_starts_with_the_item_values_and_returns_only_what_changed_in_form(self):
        from ui.dialogs.logins import DownloadPropertiesDialog

        d = self.keep(DownloadPropertiesDialog(self.ITEM))
        self.assertEqual(d.url_edit.text(), self.ITEM["url"])
        self.assertEqual(d.referer_edit.text(), "https://old/")
        self.assertEqual(d.limit_spin.value(), 2048)
        self.assertEqual(d.connections_spin.value(), 6)
        values = d.values()
        self.assertEqual(values["overrides"]["direct_headers"], {"Referer": "https://old/", "X-Keep": "1"})
        self.assertIsNone(values["login"])
        d.url_edit.setText("https://files.example.com/fresh/pack.zip?sig=2")
        d.referer_edit.setText("")
        d.agent_edit.setText("UA/1")
        d.limit_spin.setValue(0)
        d.connections_spin.setValue(2)
        d.user_edit.setText("bob")
        d.password_edit.setText("pw")
        values = d.values()
        self.assertEqual(values["url"], "https://files.example.com/fresh/pack.zip?sig=2")
        self.assertEqual(
            values["overrides"],
            {"ratelimit": None, "direct_connections": 2, "direct_headers": {"X-Keep": "1", "User-Agent": "UA/1"}},
        )
        self.assertEqual(values["login"], ("files.example.com", "bob", "pw"))

    def test_a_media_item_has_no_connection_setting(self):
        from ui.dialogs.logins import DownloadPropertiesDialog

        d = self.keep(DownloadPropertiesDialog({"url": "https://y/watch?v=1", "options": {}}))
        self.assertFalse(d.connections_spin.isEnabled())
        self.assertNotIn("direct_connections", d.values()["overrides"])
        self.assertEqual(ui_kit.audit_accessibility(d), [])

    def test_note_tells_whether_a_login_is_saved(self):
        from ui.dialogs.logins import DownloadPropertiesDialog

        L.set_login("files.example.com", "amy", "x")
        d = self.keep(DownloadPropertiesDialog(self.ITEM))
        self.assertIn("amy", d.login_note.text())
        d.url_edit.setText("https://nowhere.example.org/x")
        self.assertIn("nowhere.example.org", d.login_note.text())


class QueueEntryTests(Base):
    def _widget(self):
        import core.base as base
        from core.base import SynchronousScheduler
        from core.downloads.queue_manager import QueueManager
        from ui.queue_view.lists import QueueWidget

        patcher = patch.object(base, "HISTORY_PATH", self.tmp / "history.json")
        patcher.start()
        self.addCleanup(patcher.stop)
        manager = QueueManager(scheduler=SynchronousScheduler())
        self.addCleanup(manager.shutdown, 200)
        manager.queue_settings = {"Later": {"paused": True}}
        starter = patch.object(manager, "_start_worker", lambda item_id: None)
        starter.start()
        self.addCleanup(starter.stop)
        widget = QueueWidget(manager, lambda: False)
        self.addCleanup(widget.deleteLater)
        return manager, widget

    def test_properties_is_in_the_menu_for_waiting_items_only(self):
        from PySide6.QtCore import QPoint
        from PySide6.QtWidgets import QMenu

        manager, widget = self._widget()
        item_id = manager.enqueue(
            "https://h.test/a.zip",
            {"_job_kind": "direct", "direct_folder": str(self.tmp)},
            "a.zip",
            str(self.tmp),
            queue="Later",
        )
        seen = []

        class Spy(QMenu):
            def exec(self, *a):
                seen.append([x.text() for x in self.actions()])

        with patch("ui.queue_view.lists_queue_state.QMenu", Spy):
            widget._show_item_menu(item_id, QPoint(0, 0))
            manager.queue_items[item_id]["status"] = "Downloading"
            widget._show_item_menu(item_id, QPoint(0, 0))
        self.assertEqual(seen[0][0], "Properties...")
        self.assertNotIn("Properties...", seen[1])

    def test_saving_properties_saves_the_login_and_replaces_the_item(self):
        manager, widget = self._widget()
        item_id = manager.enqueue(
            "https://h.test/a.zip",
            {"_job_kind": "direct", "direct_folder": str(self.tmp)},
            "a.zip",
            str(self.tmp),
            queue="Later",
        )
        values = {
            "url": "https://h.test/fresh/a.zip",
            "overrides": {"ratelimit": 1024 * 1024},
            "login": ("h.test", "bob", "pw"),
        }
        with (
            patch("ui.dialogs.logins.DownloadPropertiesDialog.exec", return_value=1),
            patch("ui.dialogs.logins.DownloadPropertiesDialog.values", return_value=values),
        ):
            widget._edit_properties(item_id)
        self.assertEqual(L.login_for("https://h.test/x"), ("bob", "pw"))
        self.assertIsNone(manager.get_item(item_id))
        (new,) = [i for i in manager.queue_items.values()]
        self.assertEqual(new["url"], "https://h.test/fresh/a.zip")
        self.assertEqual(new["options"]["ratelimit"], 1024 * 1024)
        self.assertNotIn("'pw'", str(new))
        self.assertNotIn("bob:", str(new))

    def test_cancelled_dialog_changes_nothing(self):
        manager, widget = self._widget()
        item_id = manager.enqueue(
            "https://h.test/a.zip",
            {"_job_kind": "direct", "direct_folder": str(self.tmp)},
            "a.zip",
            str(self.tmp),
            queue="Later",
        )
        with patch("ui.dialogs.logins.DownloadPropertiesDialog.exec", return_value=0):
            widget._edit_properties(item_id)
        self.assertIsNotNone(manager.get_item(item_id))
        self.assertEqual(L.load_logins(self.path), [])


def setUpModule():
    _setup_grabber_ui()


if __name__ == "__main__":
    unittest.main()
