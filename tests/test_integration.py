"""Integration tests: local REST API and MCP bridge (a fake manager stands in for the app), the browser console and
network options of `mdu serve`, starting the headless service on demand, and the real entry point.

Browser extension files are in test_browser_extension_files.py, the CLI and raw options in
test_cli_and_raw_options.py, the Qt-free core in test_headless_core.py."""

import _testkit

_testkit.install_quiet_qt_handler()  # quiet Qt messages; imports also put src/ and src/ui on sys.path


import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))


from core.system import integration as mcp_server
from core.system.integration import ApiBackend, ApiServer, ApiService, load_or_create_token


class ResolveFolderSafetyTests(unittest.TestCase):
    """A client (extension, phone, AI tool) may not aim a download at a place that is dangerous to write to."""

    def setUp(self):
        self.base = os.path.join(tempfile.gettempdir(), "mdu-base")

    def resolve(self, text):
        return mcp_server.resolve_folder(text, self.base)

    def test_a_relative_folder_lands_under_the_base(self):
        self.assertEqual(self.resolve("movies"), os.path.normpath(os.path.join(self.base, "movies")))

    def test_the_home_folder_and_hidden_config_folders_are_refused(self):
        home = Path.home()
        for text in (str(home), str(home / ".config"), str(home / ".local" / "share")):
            with self.assertRaises(integration.ApiError, msg=text):
                self.resolve(text)
        self.assertEqual(self.resolve(str(home / "Downloads" / "x")), os.path.normpath(str(home / "Downloads" / "x")))

    def test_a_relative_folder_cannot_climb_out_of_the_base(self):
        for text in ("..", "../x", "a/../../x"):
            with self.assertRaises(mcp_server.ApiError, msg=text):
                self.resolve(text)

    def test_network_and_device_paths_are_refused(self):
        for text in ("\\\\attacker.example\\share", "//attacker.example/share", "\\\\?\\C:\\x"):
            with self.assertRaises(mcp_server.ApiError, msg=text):
                self.resolve(text)

    def test_folders_that_run_code_or_hold_keys_are_refused(self):
        home = os.path.expanduser("~")
        for text in (
            os.path.join(home, ".ssh"),
            os.path.join(home, ".config", "autostart", "x"),
            os.path.join(home, "Library", "LaunchAgents"),
        ):
            with self.assertRaises(mcp_server.ApiError, msg=text):
                self.resolve(text)

    def test_an_ordinary_absolute_folder_is_still_allowed(self):
        folder = os.path.join(tempfile.gettempdir(), "mdu-elsewhere")
        self.assertEqual(self.resolve(folder), os.path.normpath(folder))

    def test_no_folder_means_none_given(self):
        self.assertEqual(self.resolve("  "), "")


class ResolveFolderSymlinkTests(unittest.TestCase):
    """A link inside the download folder is judged by where it leads."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.base = os.path.join(self.tmp, "Downloads")
        self.outside = os.path.join(self.tmp, "Documents")
        os.makedirs(self.base)
        os.makedirs(self.outside)
        try:
            os.symlink(self.outside, os.path.join(self.base, "out_link"), target_is_directory=True)
            os.symlink(os.path.join(self.base, "real"), os.path.join(self.base, "in_link"), target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks are not available here")
        os.makedirs(os.path.join(self.base, "real"))

    def test_a_link_that_leaves_the_base_is_refused(self):
        with self.assertRaises(mcp_server.ApiError):
            mcp_server.resolve_folder("out_link/new", self.base)
        with self.assertRaises(mcp_server.ApiError):
            mcp_server.resolve_folder("out_link", self.base)

    def test_a_link_that_stays_inside_is_allowed(self):
        self.assertTrue(mcp_server.resolve_folder("in_link/sub", self.base).endswith(os.path.join("in_link", "sub")))

    def test_a_link_to_a_protected_folder_is_refused(self):
        ssh = os.path.join(self.tmp, ".ssh")
        os.makedirs(ssh)
        os.symlink(ssh, os.path.join(self.base, "keys"), target_is_directory=True)
        with self.assertRaises(mcp_server.ApiError):
            mcp_server.resolve_folder("keys", self.base)
        with self.assertRaises(mcp_server.ApiError):
            mcp_server.resolve_folder(os.path.join(self.base, "keys"), self.base)


ROOT_extension_package = Path(__file__).resolve().parent.parent

from integration_support import GOOD, TOKEN, FakeBackend, FakeManager  # noqa: E402,F401


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.b = FakeBackend()
        self.s = ApiService(self.b, TOKEN)

    def call(self, method, path, body=None, headers=None):
        return self.s.handle(method, path, headers or GOOD, json.dumps(body).encode() if body is not None else b"")

    def test_auth_required_but_not_for_health(self):
        self.assertEqual(self.call("GET", "/v1/status", headers={"host": "127.0.0.1"})[0], 401)
        self.assertEqual(
            self.call("GET", "/v1/status", headers={"host": "127.0.0.1", "authorization": "Bearer nope"})[0], 401
        )
        self.assertEqual(self.call("GET", "/v1/health", headers={"host": "localhost:1"})[0], 200)
        code, data = self.call("GET", "/v1/status")
        self.assertEqual((code, data["version"], data["counts"]["failed"]), (200, "9.9", 1))

    def test_rebinding_and_cross_origin_are_refused(self):
        self.assertEqual(self.call("GET", "/v1/status", headers={**GOOD, "host": "evil.example"})[0], 403)
        self.assertEqual(self.call("GET", "/v1/status", headers={**GOOD, "origin": "https://evil.example"})[0], 403)
        self.s.allowed_origins.add("chrome-extension://abc")
        self.assertEqual(self.call("GET", "/v1/status", headers={**GOOD, "origin": "chrome-extension://abc"})[0], 200)
        self.assertEqual(self.call("GET", "/v1/status", headers={**GOOD, "host": "[::1]:80"})[0], 200)

    def test_list_filter_and_only_plain_fields_are_exposed(self):
        _c, d = self.call("GET", "/v1/downloads")
        self.assertEqual(len(d["items"]), 2)
        self.assertNotIn("secret", d["items"][0])
        _c, d = self.call("GET", "/v1/downloads?status=failed")
        self.assertEqual([i["id"] for i in d["items"]], ["item2"])

    def test_add_validates_links(self):
        code, d = self.call("POST", "/v1/downloads", {"urls": ["https://example.com/v", "javascript:alert(1)"]})
        self.assertEqual(code, 200)
        self.assertEqual(d["items"][0]["status"], "Queued")
        self.assertEqual(d["items"][1]["status"], "Rejected")
        self.assertEqual(self.b.added[0][0], ["https://example.com/v"])
        self.assertEqual(self.call("POST", "/v1/downloads", {"urls": ["file:///etc/passwd"]})[0], 400)
        self.assertEqual(self.call("POST", "/v1/downloads", {"urls": []})[0], 400)
        self.assertEqual(self.call("POST", "/v1/downloads", {"urls": ["https://a.test"] * 201})[0], 400)
        self.assertEqual(self.s.handle("POST", "/v1/downloads", GOOD, b"not json")[0], 400)

    def test_public_item_says_whether_it_is_a_file_or_a_media_download(self):
        from core.system.integration import public_item

        self.assertEqual(public_item("1", {"status": "Queued", "options": {"_job_kind": "direct"}})["kind"], "file")
        self.assertEqual(public_item("2", {"status": "Queued", "options": {}})["kind"], "media")
        self.assertNotIn("options", public_item("3", {"options": {"proxy": "http://secret"}}))

    def test_add_accepts_a_sha256_for_one_link_only(self):
        digest = "ab" * 32
        code, _ = self.call("POST", "/v1/downloads", {"url": "https://example.com/f.bin", "sha256": digest.upper()})
        self.assertEqual(code, 200)
        self.assertEqual(self.b.added[-1], (["https://example.com/f.bin"], None, digest))
        self.assertEqual(
            self.call("POST", "/v1/downloads", {"url": "https://example.com/f.bin", "sha256": "xyz"})[0], 400
        )
        self.assertEqual(
            self.call("POST", "/v1/downloads", {"urls": ["https://a.test/1", "https://a.test/2"], "sha256": digest})[0],
            400,
        )

    def test_add_accepts_mirrors_for_one_link_only(self):
        url = "https://example.com/f.bin"
        code, _ = self.call("POST", "/v1/downloads", {"url": url, "mirrors": ["https://m.test/f.bin"]})
        self.assertEqual(code, 200)
        self.assertEqual(self.b.mirrors, ["https://m.test/f.bin"])
        self.assertEqual(self.call("POST", "/v1/downloads", {"url": url, "mirrors": ["ftp://x"]})[0], 400)
        self.assertEqual(self.call("POST", "/v1/downloads", {"url": url, "mirrors": "https://m.test"})[0], 400)
        self.assertEqual(
            self.call("POST", "/v1/downloads", {"urls": [url, url + "2"], "mirrors": ["https://m.test/f"]})[0], 400
        )

    def test_item_and_queue_actions(self):
        self.assertEqual(self.call("POST", "/v1/downloads/item1/pause")[1]["status"], "Paused")
        self.call("POST", "/v1/downloads/item2/retry")
        self.assertIn(("retry", "item2"), self.b.mgr.calls)
        self.assertEqual(self.call("DELETE", "/v1/downloads/item1")[1], {"removed": "item1"})
        self.assertEqual(self.call("GET", "/v1/downloads/item1")[0], 404)
        self.assertEqual(self.call("POST", "/v1/queue/pause")[1], {"affected": 1})
        self.assertEqual(self.call("POST", "/v1/queue/cancel")[1], {"affected": 3})
        self.assertEqual(self.call("POST", "/v1/nonsense")[0], 404)
        self.assertEqual(self.call("GET", "/other")[0], 404)

    def test_history(self):
        _c, d = self.call("GET", "/v1/history?q=cats&limit=5")
        self.assertEqual(d["entries"], [{"title": "hit cats", "limit": 5}])
        self.assertEqual(self.call("GET", "/v1/history?limit=x")[0], 400)

    def test_token_file_is_created_and_reused(self):
        p = os.path.join(tempfile.mkdtemp(), "sub", "tok")
        a = load_or_create_token(__import__("pathlib").Path(p))
        self.assertGreaterEqual(len(a), 32)
        self.assertEqual(load_or_create_token(__import__("pathlib").Path(p)), a)


class SocketTests(unittest.TestCase):
    def test_real_server_round_trip_and_mcp_bridge(self):
        backend = FakeBackend()
        server = ApiServer(ApiService(backend, TOKEN), port=0)
        port = server.start()
        self.addCleanup(server.stop)
        base = f"http://127.0.0.1:{port}"

        def get(path, token=TOKEN):
            req = urllib.request.Request(base + path, headers={"Authorization": f"Bearer {token}"})
            with urllib.request.urlopen(req, timeout=5) as r:
                return json.loads(r.read())

        self.assertEqual(get("/v1/status")["version"], "9.9")
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            get("/v1/status", "wrong")
        self.assertEqual(ctx.exception.code, 401)
        ctx.exception.close()

        api = mcp_server.ApiClient(base, TOKEN)
        init = mcp_server.handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}, api)
        self.assertEqual(init["result"]["serverInfo"]["name"], "media-downloader-ultra")
        self.assertIsNone(mcp_server.handle_message({"jsonrpc": "2.0", "method": "notifications/initialized"}, api))
        tools = mcp_server.handle_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, api)["result"]["tools"]
        self.assertIn("add_downloads", {t["name"] for t in tools})
        out = mcp_server.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "add_downloads", "arguments": {"urls": ["https://example.com/q"]}},
            },
            api,
        )
        self.assertFalse(out["result"]["isError"])
        self.assertIn("Queued", out["result"]["content"][0]["text"])
        out = mcp_server.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {"name": "get_download", "arguments": {"id": "nope"}},
            },
            api,
        )
        self.assertTrue(out["result"]["isError"])
        bad = mcp_server.ApiClient(base, "wrong")
        out = mcp_server.handle_message(
            {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "queue_status", "arguments": {}}},
            bad,
        )
        self.assertTrue(out["result"]["isError"])
        self.assertEqual(
            mcp_server.handle_message({"jsonrpc": "2.0", "id": 6, "method": "bogus"}, api)["error"]["code"], -32601
        )

    def test_stdio_loop_and_unreachable_app(self):
        stdin = io.StringIO('{"jsonrpc":"2.0","id":1,"method":"ping"}\nnot json\n')
        stdout = io.StringIO()
        os.environ["MDU_API_URL"] = "http://127.0.0.1:1"
        os.environ["MDU_API_TOKEN"] = "x"
        self.addCleanup(lambda: (os.environ.pop("MDU_API_URL", None), os.environ.pop("MDU_API_TOKEN", None)))
        mcp_server.mcp_main(stdin, stdout)
        lines = [json.loads(x) for x in stdout.getvalue().splitlines()]
        self.assertEqual(lines[0]["result"], {})
        self.assertEqual(lines[1]["error"]["code"], -32700)
        out = mcp_server.handle_message(
            {"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {"name": "queue_status", "arguments": {}}},
            mcp_server.ApiClient("http://127.0.0.1:1", "x"),
        )
        self.assertIn("not reachable", out["result"]["content"][0]["text"])


class GuiThreadTests(unittest.TestCase):
    def test_invoker_runs_worker_calls_on_the_gui_thread(self):
        import threading
        import time

        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance() or QApplication([])
        from ui.system.tools import GuiInvoker

        inv = GuiInvoker()
        out = []
        t = threading.Thread(
            target=lambda: out.append(inv(lambda: threading.current_thread() is threading.main_thread()))
        )
        t.start()
        end = time.time() + 5
        while t.is_alive() and time.time() < end:
            app.processEvents()
            time.sleep(0.01)
        self.assertEqual(out, [True])


import http.client

from core.net import webconsole  # noqa: E402


class FakeManager_web_console:
    queue_items = {"a1": {"status": "Downloading", "title": "<b>x</b>", "progress": 10}}
    queue_paused = False

    def pause_all(self):
        return 0

    def summary_counts(self):
        return {"Downloading": 1}

    def get_item(self, i):
        return self.queue_items.get(i)


class Backend(ApiBackend):
    def manager(self):
        return FakeManager_web_console()


def request(port, method, path, host=None, headers=None, body=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    h = {"Host": host or f"127.0.0.1:{port}", **(headers or {})}
    conn.request(method, path, body=body, headers=h)
    r = conn.getresponse()
    data = r.read()
    out = (r.status, dict(r.getheaders()), data)
    conn.close()
    return out


class ConsoleTests(unittest.TestCase):
    def start(self, **kw):
        server = ApiServer(ApiService(Backend(), TOKEN, **kw), 0)
        server.start()
        self.addCleanup(server.stop)
        return server.port

    def test_page_served_without_token_with_strict_headers(self):
        port = self.start()
        for path in ("/", "/console"):
            status, headers, body = request(port, "GET", path)
            self.assertEqual(status, 200)
            self.assertIn("text/html", headers["Content-Type"])
            self.assertIn(b"Media Downloader Ultra", body)
            self.assertEqual(headers["Content-Security-Policy"], webconsole.CSP)
            self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertNotIn(TOKEN.encode(), body)

    def test_csp_hashes_match_the_inline_blocks(self):
        page = webconsole.PAGE.decode()
        from html.parser import HTMLParser

        class Blocks(HTMLParser):  # a real parser, so any spelling of the tags a browser accepts is found
            def __init__(self):
                super().__init__(convert_charrefs=False)
                self.open_tag = None
                self.text = {"script": "", "style": ""}

            def handle_starttag(self, tag, attrs):
                self.open_tag = tag if tag in self.text else None

            def handle_endtag(self, tag):
                self.open_tag = None

            def handle_data(self, data):
                if self.open_tag:
                    self.text[self.open_tag] += data

        parser = Blocks()
        parser.feed(page)
        script, style = parser.text["script"], parser.text["style"]
        self.assertTrue(script and style)
        self.assertIn(webconsole._hash(script), webconsole.CSP)
        self.assertIn(webconsole._hash(style), webconsole.CSP)
        self.assertNotIn("unsafe-inline", webconsole.CSP)
        self.assertNotIn("innerHTML", page)

    def test_console_offers_downloads_torrents_and_history_views_read_only(self):
        page = webconsole.PAGE.decode()
        for value in ("downloads", "torrents", "history"):
            self.assertIn(f'<option value="{value}">', page)
        self.assertIn("/history?limit=100", page)
        self.assertIn("'/torrents'", page)
        self.assertNotIn("/torrents/settings", page)  # settings are never edited from the browser page

    def test_unknown_host_is_refused_for_page_and_api(self):
        port = self.start()
        self.assertEqual(request(port, "GET", "/", host="evil.example")[0], 403)
        self.assertEqual(
            request(port, "GET", "/v1/status", host="evil.example", headers={"Authorization": f"Bearer {TOKEN}"})[0],
            403,
        )

    def test_allowed_host_and_wildcard(self):
        port = self.start(allowed_hosts=["nas.lan"])
        self.assertEqual(request(port, "GET", "/", host="nas.lan:8765")[0], 200)
        self.assertEqual(request(port, "GET", "/", host="other.lan")[0], 403)
        port = self.start(allowed_hosts=["*"])
        self.assertEqual(request(port, "GET", "/", host="anything.example")[0], 200)

    def test_api_still_needs_the_token(self):
        port = self.start()
        self.assertEqual(request(port, "GET", "/v1/status")[0], 401)
        status, _, body = request(port, "GET", "/v1/downloads", headers={"Authorization": f"Bearer {TOKEN}"})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["items"][0]["id"], "a1")

    def test_same_origin_browser_post_is_accepted_cross_origin_is_not(self):
        port = self.start()
        auth = {"Authorization": f"Bearer {TOKEN}"}
        same = request(port, "POST", "/v1/queue/pause", headers={**auth, "Origin": f"http://127.0.0.1:{port}"})
        self.assertNotEqual(same[0], 403)
        cross = request(port, "POST", "/v1/queue/pause", headers={**auth, "Origin": "http://evil.example"})
        self.assertEqual(cross[0], 403)

    def test_other_paths_stay_404(self):
        port = self.start()
        self.assertEqual(request(port, "GET", "/etc/passwd")[0], 404)


sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))


from core.system import integration  # noqa: E402

DOWN = RuntimeError("Media Downloader is not reachable. Open the app and enable Local API in Settings. (refused)")


class FakeApi:
    def __init__(self, up_after=0, error=None):
        self.calls = 0
        self.up_after = up_after
        self.error = error

    def request(self, method, path, body=None):
        self.calls += 1
        if self.error:
            raise self.error
        if self.calls <= self.up_after:
            raise DOWN
        return {"ok": True, "items": [{"id": "1", "status": "Queued"}]}


class EnsureRunningTests(unittest.TestCase):
    def test_running_app_needs_nothing(self):
        started = []
        self.assertTrue(integration.ensure_running(FakeApi(), starter=lambda: started.append(1) or True, enabled=True))
        self.assertEqual(started, [])

    def test_closed_app_stays_closed_without_the_opt_in(self):
        started = []
        self.assertFalse(
            integration.ensure_running(FakeApi(up_after=99), starter=lambda: started.append(1) or True, enabled=False)
        )
        self.assertEqual(started, [])

    def test_opt_in_starts_the_service_and_waits_for_it(self):
        started = []
        api = FakeApi(up_after=4)
        ok = integration.ensure_running(
            api, starter=lambda: started.append(1) or True, enabled=True, sleep=lambda s: None
        )
        self.assertTrue(ok)
        self.assertEqual(started, [1])

    def test_gives_up_when_it_never_comes_up_or_cannot_start(self):
        self.assertFalse(
            integration.ensure_running(
                FakeApi(up_after=999), starter=lambda: True, enabled=True, wait=2.0, sleep=lambda s: None
            )
        )
        self.assertFalse(integration.ensure_running(FakeApi(up_after=999), starter=lambda: False, enabled=True))

    def test_an_api_error_is_not_mistaken_for_a_closed_app(self):
        started = []
        api = FakeApi(error=RuntimeError("API returned 401: bad token"))
        self.assertTrue(integration.ensure_running(api, starter=lambda: started.append(1) or True, enabled=True))
        self.assertEqual(started, [])

    def test_handle_add_explains_when_the_app_is_closed(self):
        with patch.object(integration, "start_on_demand_enabled", return_value=False):
            reply = integration.handle({"type": "add", "urls": ["https://example.com/a"]}, FakeApi(up_after=99))
        self.assertFalse(reply["ok"])
        self.assertIn("not running", reply["error"])

    def test_token_created_by_the_new_service_is_picked_up(self):
        class Api(FakeApi):
            token = ""

            def request(self, method, path, body=None):
                self.calls += 1
                if self.calls == 1:
                    raise DOWN
                if self.token != "fresh":
                    raise RuntimeError("API returned 401: Missing or wrong API token")
                return {"ok": True}

        api = Api()
        with patch.object(integration, "_read_token", return_value="fresh"):
            ok = integration.ensure_running(api, starter=lambda: True, enabled=True, sleep=lambda s: None)
        self.assertTrue(ok)
        self.assertEqual(api.token, "fresh")

    def test_start_commands(self):
        command = integration.start_command()
        self.assertEqual(command[-1], "serve")
        self.assertTrue(integration.start_service(command=[sys.executable, "-c", "pass"]))


DRIVER = r"""
import runpy, sys
from pathlib import Path
src = Path(sys.argv[1]) / "src"
sys.path.insert(0, str(src))
from core.base import save_settings, validate_settings           # an existing config skips the first-run wizard
save_settings(validate_settings({}))
from PySide6.QtWidgets import QApplication
seen = {}
def fake_exec(self):
    from PySide6.QtWidgets import QApplication as A
    seen["windows"] = [type(w).__name__ for w in A.topLevelWidgets() if w.isVisible()]
    return 0
QApplication.exec = fake_exec
sys.argv = [str(src / "ui" / "main.py")]
try:
    runpy.run_path(sys.argv[0], run_name="__main__")
except SystemExit:
    pass
print("VISIBLE:" + ",".join(seen.get("windows", [])))
"""


class LaunchTests(unittest.TestCase):
    def test_main_window_appears(self):
        with tempfile.TemporaryDirectory() as home:
            env = dict(
                os.environ,
                HOME=home,
                USERPROFILE=home,
                XDG_CONFIG_HOME=str(Path(home) / "cfg"),
                APPDATA=home,
                LOCALAPPDATA=home,
                QT_QPA_PLATFORM="offscreen",
            )
            out = subprocess.run(
                [sys.executable, "-c", DRIVER, str(ROOT_extension_package)],
                capture_output=True,
                text=True,
                env=env,
                timeout=120,
                cwd=home,
            )
        self.assertIn("VISIBLE:", out.stdout, out.stderr[-2000:])
        self.assertIn("DownloaderWindow", out.stdout.split("VISIBLE:")[-1], out.stderr[-2000:])
        self.assertNotIn("Traceback", out.stderr)


class NoHiddenHeadlessModeTests(unittest.TestCase):
    """Importing the app must never switch Qt to the invisible 'offscreen' platform: the window would never appear."""

    def test_importing_every_ui_module_leaves_the_platform_alone(self):
        code = (
            "import os, sys\n"
            f"sys.path[:0] = [{str(ROOT_extension_package / 'src')!r}]\n"
            "import ui.main, ui.system.tools, ui.pages.panels, ui.queue_view.lists, ui.dialogs.dialogs, ui.window.main_parts, ui.toolkit.kit\n"
            "print('PLATFORM=' + repr(os.environ.get('QT_QPA_PLATFORM')))\n"
        )
        env = {k: v for k, v in os.environ.items() if k != "QT_QPA_PLATFORM"}
        with tempfile.TemporaryDirectory() as home:
            env.update(HOME=home, USERPROFILE=home, APPDATA=home, LOCALAPPDATA=home)
            out = subprocess.run(
                [sys.executable, "-c", code], capture_output=True, text=True, env=env, timeout=120, cwd=home
            )
        self.assertIn("PLATFORM=None", out.stdout, out.stderr[-2000:])


_DATA_PATCH = None


def setUpModule():
    global _DATA_PATCH
    from PySide6.QtWidgets import QApplication

    from ui.toolkit import kit

    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(kit.build_stylesheet("light"))
    kit.set_theme("light")
    # Requests that say they come from the extension record a sighting in the app's data folder: keep it out of the real one.
    import shutil
    import tempfile
    from unittest.mock import patch

    folder = tempfile.mkdtemp(prefix="mdu-test-data-")
    _DATA_PATCH = patch("core.base.APP_DATA_DIR", Path(folder))
    _DATA_PATCH.start()
    unittest.addModuleCleanup(shutil.rmtree, folder, True)


def tearDownModule():
    if _DATA_PATCH:
        _DATA_PATCH.stop()


class DuplicateApiTests(unittest.TestCase):
    def test_api_reports_repeats_and_allow_duplicates_is_passed_on(self):
        b = FakeBackend()
        b.dups = [("https://example.com/v", "Already downloaded")]
        s = ApiService(b, TOKEN)
        code, d = s.handle("POST", "/v1/downloads", GOOD, json.dumps({"urls": ["https://example.com/v"]}).encode())
        self.assertEqual(code, 200)
        self.assertEqual(d["items"][-1]["status"], "Rejected")
        self.assertIn("Already downloaded", d["items"][-1]["error"])
        self.assertIn("allow_duplicates", d["items"][-1]["error"])
        s.handle(
            "POST",
            "/v1/downloads",
            GOOD,
            json.dumps({"urls": ["https://example.com/v"], "allow_duplicates": True}).encode(),
        )
        self.assertTrue(b.allow_duplicates)

    def test_headless_core_skips_repeats_unless_allowed(self):
        import shutil as _sh
        import tempfile as _tf
        from unittest.mock import patch as _patch

        from core.downloads.queue_manager import HeadlessCore

        folder = _tf.mkdtemp()
        self.addCleanup(_sh.rmtree, folder, True)
        with _patch("core.base.load_history", return_value=[]):
            core = HeadlessCore(settings={})
        self.addCleanup(core.shutdown)
        core.manager.history_provider = lambda: []
        with _patch.object(core.manager, "_start_worker", lambda item_id: None):
            self.assertEqual(len(core.add_urls(["https://h.test/a.zip"], folder)), 1)
            self.assertEqual(core.add_urls(["https://h.test/a.zip?utm_source=x"], folder), [])
            self.assertEqual(core.last_duplicates[0][1], "Already in the queue")
            self.assertEqual(len(core.add_urls(["https://h.test/a.zip"], folder, allow_duplicates=True)), 1)
            self.assertEqual(core.add_urls(["https://h.test/a.zip"], folder), [])


class RunAsScriptTests(unittest.TestCase):
    """The Docker image and the docs run ``python src/core/system/integration.py serve``: a script, where ``core`` is
    not importable until the file sets the path itself. A top-level ``from core...`` import broke that once."""

    def test_the_file_starts_as_a_script(self):
        import subprocess

        script = Path(__file__).resolve().parents[1] / "src" / "core" / "system" / "integration.py"
        result = subprocess.run(
            [sys.executable, str(script)], capture_output=True, text=True, timeout=60, cwd=tempfile.gettempdir()
        )
        self.assertIn("usage:", result.stdout + result.stderr)
        self.assertNotIn("ModuleNotFoundError", result.stderr)

    def test_status_reports_the_real_version(self):
        from core.constants import __version__
        from core.system.integration import ApiBackend

        self.assertEqual(ApiBackend().version, __version__)


if __name__ == "__main__":
    unittest.main()


import threading


class StopWhileRequestInFlightTests(unittest.TestCase):
    def test_stop_returns_even_if_a_handler_is_stuck(self):
        """A request thread waiting on the GUI (GuiInvoker) must not make the server's stop() wait for it."""
        import http.client

        release = threading.Event()

        class Stuck(Backend):
            def add_urls(self, *args, **kwargs):
                release.wait(30)
                return []

        server = ApiServer(ApiService(Stuck(), TOKEN), port=0)
        server.DRAIN_SECONDS = 1.0  # waits for a running request, but only this long
        server.start()
        conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=5)
        self.addCleanup(conn.close)
        self.addCleanup(release.set)
        threading.Thread(
            target=lambda: conn.request(
                "POST",
                "/v1/downloads",
                body=b'{"urls":["https://example.com/a"]}',
                headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"},
            ),
            daemon=True,
        ).start()
        time.sleep(0.5)
        done = threading.Event()
        threading.Thread(target=lambda: (server.stop(), done.set()), daemon=True).start()
        self.assertTrue(done.wait(5), "stop() blocked on an in-flight request")
        release.set()
        time.sleep(0.3)


class HardeningTests(unittest.TestCase):
    def test_host_header_forms(self):
        for value, host in (
            ("localhost:8765", "localhost"),
            ("127.0.0.1", "127.0.0.1"),
            ("[::1]:8765", "[::1]"),
            ("[::1]", "[::1]"),
            ("::1", "[::1]"),
            ("Example.COM", "example.com"),
        ):
            self.assertEqual(integration._host_only(value), host, value)

    def test_an_https_origin_is_not_same_origin_for_an_http_listener(self):
        service = ApiService(FakeBackend(), TOKEN)
        headers = {"host": "127.0.0.1:8765", "authorization": f"Bearer {TOKEN}"}
        service.check_headers({**headers, "origin": "http://127.0.0.1:8765"})
        with self.assertRaises(integration.ApiError):
            service.check_headers({**headers, "origin": "https://127.0.0.1:8765"})
        service.scheme = "https"
        service.check_headers({**headers, "origin": "https://127.0.0.1:8765"})
        with self.assertRaises(integration.ApiError):
            service.check_headers({**headers, "origin": "http://127.0.0.1:8765"})

    def test_environment_flags_accept_only_real_true_values(self):
        from unittest.mock import patch

        for value, expected in (
            ("1", True),
            ("true", True),
            ("YES", True),
            ("on", True),
            ("0", False),
            ("false", False),
            ("no", False),
            ("", False),
            ("off", False),
        ):
            with patch.dict(os.environ, {"MDU_NO_RESTORE": value}):
                self.assertEqual(integration._env_flag("MDU_NO_RESTORE"), expected, value)
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MDU_NO_RESTORE", None)
            self.assertFalse(integration._env_flag("MDU_NO_RESTORE"))

    def test_a_new_token_replaces_a_broken_file_in_one_step(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        path = tmp / "token"
        path.write_text("short", encoding="utf-8")  # an unusable old token
        token = integration.load_or_create_token(path)
        self.assertGreaterEqual(len(token), 24)
        self.assertEqual(path.read_text(encoding="utf-8"), token)
        self.assertEqual(list(tmp.glob("*.tmp")), [], "the temporary file is gone")
        if os.name != "nt":
            self.assertEqual(path.stat().st_mode & 0o077, 0)

    def test_a_failed_write_keeps_the_existing_token_file(self):
        from unittest.mock import patch

        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        path = tmp / "token"
        path.write_text("old-but-short", encoding="utf-8")
        with patch.object(integration.os, "replace", side_effect=OSError("disk full")):
            integration.load_or_create_token(path)
        self.assertEqual(path.read_text(encoding="utf-8"), "old-but-short")
        self.assertEqual(list(tmp.glob("*.tmp")), [])

    def test_staged_update_files_are_private_from_the_first_byte(self):
        from core.system import app_update

        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        with app_update._open_private(tmp / "app.update_staged") as handle:
            if os.name != "nt":
                self.assertEqual(os.fstat(handle.fileno()).st_mode & 0o077, 0)
            handle.write(b"x")
        self.assertEqual((tmp / "app.update_staged").read_bytes(), b"x")


class TokenFileAclTests(unittest.TestCase):
    def test_windows_runs_icacls_on_the_new_token_file(self):
        from unittest.mock import patch

        from core.system import integration

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(integration.sys, "platform", "win32"),
            patch.dict(os.environ, {"USERNAME": "me", "USERDOMAIN": "PC"}),
            patch.object(integration.subprocess, "run") as run,
        ):
            integration.load_or_create_token(Path(tmp) / "token")
        args = run.call_args[0][0]
        self.assertEqual(args[0], "icacls")
        self.assertIn("/inheritance:r", args)
        self.assertIn("PC\\me:(F)", args)

    def test_an_existing_token_gets_its_permissions_applied_once_and_failures_are_reported(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        from core.system import integration

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(integration.sys, "platform", "win32"),
            patch.dict(os.environ, {"USERNAME": "me", "USERDOMAIN": "PC"}),
            patch.object(integration.subprocess, "run", return_value=SimpleNamespace(returncode=0)) as run,
        ):
            path = Path(tmp) / "token"
            path.write_text("x" * 40, encoding="utf-8")
            integration._ACL_DONE.clear()
            self.assertEqual(integration.load_or_create_token(path), "x" * 40)
            integration.load_or_create_token(path)
            self.assertEqual(run.call_count, 1)  # once per run, not per call
            integration._ACL_DONE.clear()
            run.return_value = SimpleNamespace(returncode=5)
            with self.assertLogs(integration.LOG, "WARNING") as logs:
                integration.load_or_create_token(path)
            self.assertIn("exit code 5", logs.output[0])
            run.reset_mock()
            integration.load_or_create_token(path)  # a failed attempt is tried again
            self.assertEqual(run.call_count, 1)
        integration._ACL_DONE.clear()


class ApiShutdownTests(unittest.TestCase):
    """Stopping the server waits for the request being handled, and a full server says 503 instead of just hanging up."""

    class SlowBackend(FakeBackend):
        started = threading.Event()

        def history(self, query, limit):
            self.started.set()
            time.sleep(0.6)
            return super().history(query, limit)

    def test_stop_waits_for_a_request_that_is_running(self):
        backend = self.SlowBackend()
        backend.started = threading.Event()
        server = ApiServer(ApiService(backend, TOKEN), 0)
        port = server.start()
        result = {}

        def ask():
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/v1/history?q=x", headers={"Authorization": f"Bearer {TOKEN}"}
            )
            try:
                with urllib.request.urlopen(req, timeout=10) as response:
                    result["status"] = response.status
            except OSError as exc:
                result["error"] = exc

        thread = threading.Thread(target=ask)
        thread.start()
        self.assertTrue(backend.started.wait(5))
        began = time.monotonic()
        server.stop()
        waited = time.monotonic() - began
        thread.join(5)
        self.assertEqual(result.get("status"), 200, result)
        self.assertGreater(waited, 0.2, "stop returned while the request was still being handled")
        self.assertFalse(server.running)

    def test_a_server_with_no_free_slot_answers_503_with_retry_after(self):
        import socket

        server = ApiServer(ApiService(FakeBackend(), TOKEN), 0)
        port = server.start()
        self.addCleanup(server.stop)
        server._httpd.MAX_CLIENTS = 1
        server._httpd._slots = threading.BoundedSemaphore(1)
        hold = socket.create_connection(("127.0.0.1", port))  # takes the only slot and sends nothing
        self.addCleanup(hold.close)
        time.sleep(0.3)
        probe = socket.create_connection(("127.0.0.1", port), timeout=5)
        self.addCleanup(probe.close)
        data = probe.recv(200)
        self.assertTrue(data.startswith(b"HTTP/1.1 503"), data)
        self.assertIn(b"Retry-After: 1", data)
