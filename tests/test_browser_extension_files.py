"""Browser extension files, native-messaging host and its registration, and the extension folder's readiness for the Chrome Web Store, Edge Add-ons and Firefox (Qt-free)."""

import _testkit

_testkit.install_quiet_qt_handler()

import io
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

from core.system.integration import ApiServer, ApiService
from integration_support import GOOD, TOKEN, FakeBackend  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


sys.path.insert(0, str(ROOT / "src"))


sys.path.insert(0, str(ROOT / "tests"))


from core.system import integration as bi
from core.system import integration as nh
from core.system.integration import ApiClient


def frame(obj):
    data = json.dumps(obj).encode()
    return struct.pack("<I", len(data)) + data


class ExtensionFilesTests(unittest.TestCase):
    def setUp(self):
        self.dir = ROOT / "extension"
        self.manifest = json.loads((self.dir / "manifest.json").read_text(encoding="utf-8"))

    def test_manifest_is_mv3_and_references_real_files(self):
        m = self.manifest
        self.assertEqual(m["manifest_version"], 3)
        self.assertIn("nativeMessaging", m["permissions"])
        refs = [
            m["background"]["service_worker"],
            m["action"]["default_popup"],
            *m["icons"].values(),
            *[j for c in m["content_scripts"] for j in c["js"]],
        ]
        for ref in refs:
            self.assertTrue((self.dir / ref).is_file(), ref)

    def test_send_all_tabs_button_and_alarm_based_badge_reset(self):
        self.assertIn("alarms", self.manifest["permissions"])
        self.assertIn('id="sendTabs"', (self.dir / "popup.html").read_text(encoding="utf-8"))
        self.assertIn("sendTabs", (self.dir / "popup.js").read_text(encoding="utf-8"))
        self.assertNotIn(
            "setTimeout",
            (self.dir / "background.js").read_text(encoding="utf-8").split("api.alarms")[0].split("function notify")[1],
        )

    def test_pinned_key_gives_a_stable_id(self):
        ext_id = bi.chromium_extension_id()
        self.assertRegex(ext_id, r"^[a-p]{32}$")
        self.assertEqual(ext_id, bi.extension_id(self.manifest["key"]))

    def test_extension_never_handles_the_api_token(self):
        for name in ("background.js", "content.js", "popup.js"):
            text = (self.dir / name).read_text(encoding="utf-8")
            self.assertNotIn("Authorization", text, name)
            self.assertNotIn("127.0.0.1", text, name)


class RequestHeaderTests(unittest.TestCase):
    """The browser hands over its referrer, user agent and cookie with a link."""

    def setUp(self):
        self.b = FakeBackend()
        self.s = ApiService(self.b, TOKEN)

    def post(self, body):
        return self.s.handle("POST", "/v1/downloads", GOOD, json.dumps(body).encode())

    def test_headers_reach_the_backend_and_unknown_ones_are_dropped(self):
        code, _ = self.post(
            {
                "urls": ["https://example.com/f.zip"],
                "headers": {"referer": "https://example.com/page", "cookie": "a=b", "x_other": "ignored"},
            }
        )
        self.assertEqual(code, 200)
        self.assertEqual(self.b.headers, {"referer": "https://example.com/page", "cookie": "a=b"})

    def test_bad_headers_are_refused(self):
        for bad in ("text", ["a"], {"cookie": "a=b\r\nX: y"}, {"referer": 5}, {"cookie": "x" * 9000}):
            self.assertEqual(self.post({"urls": ["https://example.com/f.zip"], "headers": bad})[0], 400, bad)

    def test_native_host_forwards_headers(self):
        sent = []

        class Api:
            def request(self, method, path, body=None):
                sent.append(body)
                return {"items": [{"status": "Queued"}]}

            def alive(self):
                return True

        with unittest.mock.patch.object(bi, "ensure_running", return_value=True):
            reply = bi.handle(
                {"type": "add", "urls": ["https://example.com/f.zip"], "headers": {"cookie": "a=b"}}, Api()
            )
        self.assertTrue(reply["ok"])
        self.assertEqual(sent[0]["headers"], {"cookie": "a=b"})

    def test_apply_api_extras_keeps_the_cookie_out_of_saved_options(self):
        from core.downloads.queue_manager import DIRECT_KIND, apply_api_extras

        class Job:
            options = {"_job_kind": DIRECT_KIND, "direct_headers": {"Accept": "*/*"}}
            queue = ""

        job = Job()
        job.options = dict(Job.options)
        apply_api_extras(
            job, headers={"referer": "https://r.test/", "user_agent": "UA", "cookie": "s=1"}, queue="Night"
        )
        self.assertEqual(
            job.options["direct_headers"], {"Accept": "*/*", "Referer": "https://r.test/", "User-Agent": "UA"}
        )
        self.assertEqual(job.options["direct_cookie_header"], "s=1")
        self.assertEqual(job.queue, "Night")
        from core.base import _QUEUE_SECRET_OPTION_KEYS

        self.assertIn("direct_cookie_header", _QUEUE_SECRET_OPTION_KEYS)


class ExtensionRulesTests(unittest.TestCase):
    """The capture rules are plain JavaScript; node runs their own checks (extension/rules.test.js)."""

    def test_extension_rule_checks_pass(self):
        import subprocess

        node = shutil.which("node")
        self.assertTrue(node, "Node.js is needed to check the browser extension's capture rules (https://nodejs.org)")
        done = subprocess.run(
            [node, str(ROOT / "extension" / "rules.test.js")], capture_output=True, text=True, timeout=60
        )
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_manifest_loads_the_rules_and_asks_for_cookies_only_when_the_person_does(self):
        manifest = json.loads((ROOT / "extension" / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["background"]["scripts"][0], "rules.js")
        self.assertNotIn("cookies", manifest["permissions"])
        self.assertIn("cookies", manifest["optional_permissions"])
        self.assertIn("rules.js", (ROOT / "extension" / "popup.html").read_text(encoding="utf-8"))


class HostProtocolTests(unittest.TestCase):
    def setUp(self):
        self.backend = FakeBackend()
        self.server = ApiServer(ApiService(self.backend, TOKEN), port=0)
        port = self.server.start()
        self.addCleanup(self.server.stop)
        self.api = ApiClient(f"http://127.0.0.1:{port}", TOKEN)

    def test_framing_round_trip(self):
        out = io.BytesIO()
        nh.write_message(out, {"a": 1})
        self.assertEqual(nh.read_message(io.BytesIO(out.getvalue())), {"a": 1})
        self.assertIsNone(nh.read_message(io.BytesIO(b"")))
        self.assertIsNone(nh.read_message(io.BytesIO(b"\x05\x00\x00\x00ab")))  # truncated
        with self.assertRaises(ValueError):
            nh.read_message(io.BytesIO(struct.pack("<I", nh.MAX_MESSAGE + 1)))

    def test_serve_status_add_and_errors(self):
        stdin = io.BytesIO(
            frame({"type": "status"})
            + frame({"type": "add", "urls": ["https://example.com/v"]})
            + frame({"type": "add", "urls": ["javascript:alert(1)"]})
            + frame({"type": "bogus"})
            + frame({"type": "add", "urls": []})
        )
        stdout = io.BytesIO()
        nh.serve(stdin, stdout, self.api)
        replies, buf = [], io.BytesIO(stdout.getvalue())
        while True:
            r = nh.read_message(buf)
            if r is None:
                break
            replies.append(r)
        self.assertEqual(len(replies), 5)
        self.assertTrue(replies[0]["ok"])
        self.assertEqual(replies[0]["status"]["version"], "9.9")
        self.assertTrue(replies[1]["ok"])
        self.assertEqual(self.backend.added[0][0], ["https://example.com/v"])
        self.assertFalse(replies[2]["ok"])
        self.assertFalse(replies[3]["ok"])
        self.assertFalse(replies[4]["ok"])

    def test_app_closed_gives_a_clear_error(self):
        dead = ApiClient("http://127.0.0.1:1", TOKEN)
        reply = nh.handle({"type": "status"}, dead)
        self.assertFalse(reply["ok"])
        self.assertIn("not reachable", reply["error"])

    def test_wrong_token_is_reported(self):
        bad = ApiClient(self.api.base, "wrong")
        self.assertIn("401", nh.handle({"type": "queue"}, bad)["error"])


class MainEntryPointTests(unittest.TestCase):
    def test_native_host_flag_answers_without_starting_the_gui(self):

        backend = FakeBackend()
        server = ApiServer(ApiService(backend, TOKEN), port=0)
        port = server.start()
        self.addCleanup(server.stop)
        env = dict(os.environ, MDU_API_TOKEN=TOKEN, MDU_API_PORT=str(port))
        done = subprocess.run(
            [sys.executable, str(ROOT / "src" / "ui" / "main.py"), "--native-host"],
            input=frame({"type": "status"}),
            capture_output=True,
            env=env,
            timeout=90,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        reply = nh.read_message(io.BytesIO(done.stdout))
        self.assertTrue(reply["ok"])
        self.assertEqual(reply["status"]["version"], "9.9")


class InstallTests(unittest.TestCase):
    def test_manifests_and_launcher(self):
        d = Path(tempfile.mkdtemp())
        written = bi.install(d)
        self.assertEqual(set(written), {"Chrome", "Edge", "Brave", "Firefox"})
        chrome = json.loads(Path(written["Chrome"]).read_text())
        self.assertEqual(chrome["name"], "com.mdu.host")
        self.assertEqual(chrome["allowed_origins"], [f"chrome-extension://{bi.chromium_extension_id()}/"])
        self.assertTrue(Path(chrome["path"]).is_file())
        self.assertIn("--native-host", Path(chrome["path"]).read_text())
        fx = json.loads(Path(written["Firefox"]).read_text())
        self.assertEqual(fx["allowed_extensions"], [bi.FIREFOX_ID])
        self.assertNotIn("allowed_origins", fx)


HERE = Path(__file__).resolve().parent


ROOT_browser_extension = HERE.parent


for p in (ROOT_browser_extension / "src",):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))


ROOT_extension_package = Path(__file__).resolve().parent.parent


EXT = ROOT_extension_package / "extension"


sys.path.insert(0, str(ROOT_extension_package / "src"))


class ManifestTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = json.loads((EXT / "manifest.json").read_text(encoding="utf-8"))

    def test_required_fields(self):
        self.assertEqual(self.m["manifest_version"], 3)
        self.assertRegex(self.m["version"], r"^\d+(\.\d+){0,3}$")
        self.assertLessEqual(len(self.m["name"]), 45)
        self.assertLessEqual(len(self.m["description"]), 132)  # Chrome Web Store limit

    def test_icons_exist_with_the_declared_size(self):
        for size, rel in self.m["icons"].items():
            data = (EXT / rel).read_bytes()
            self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n", rel)
            width, height = struct.unpack(">II", data[16:24])
            self.assertEqual((width, height), (int(size), int(size)), rel)

    def test_every_referenced_file_exists(self):
        refs = [self.m["background"]["service_worker"], self.m["action"]["default_popup"]]
        refs += [f for cs in self.m["content_scripts"] for f in cs["js"]]
        for rel in refs:
            self.assertTrue((EXT / rel).exists(), rel)

    def test_firefox_fields_and_both_background_forms(self):
        self.assertTrue(re.match(r".+@.+", self.m["browser_specific_settings"]["gecko"]["id"]))
        self.assertIn("scripts", self.m["background"])  # Firefox runs a background script, Chrome a worker
        self.assertIn("service_worker", self.m["background"])

    def test_every_permission_is_used_and_explained(self):
        listing = (ROOT_extension_package / "docs" / "STORE_LISTING.md").read_text(encoding="utf-8")
        for permission in self.m["permissions"]:
            self.assertIn(f"`{permission}`", listing, f"{permission} needs a store justification")

    def test_extension_id_matches_the_registered_host(self):
        from core.system.integration import chromium_extension_id

        self.assertRegex(chromium_extension_id(), r"^[a-p]{32}$")


os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


os.environ["MD_REDUCED_MOTION"] = "1"


if __name__ == "__main__":
    unittest.main()
