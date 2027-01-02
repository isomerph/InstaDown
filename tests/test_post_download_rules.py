"""Post-download rules: archive extraction, rename, command and preview (split out of test_media_processing, E8)."""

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
from _testkit import FFMPEG, FFPROBE, need_ffmpeg, requires_ffmpeg, requires_ffmpeg_and_ffprobe  # noqa: F401

_testkit.install_quiet_qt_handler()  # quiet Qt messages; imports also put src/ and src/ui on sys.path

import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import unittest.mock
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

from core import base as persistence
from ui.toolkit import kit as motion
from ui.toolkit import kit as theme
from ui.toolkit import kit as ui_kit

app = None


def setUpModule():
    global app
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(theme.build_stylesheet("light"))
    ui_kit.set_theme("light")
    motion.reset_cache()


def _make_audio(path, seconds=2):
    subprocess.run(
        [
            FFMPEG,
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:duration={seconds}",
            "-c:a",
            "flac",
            str(path),
        ],
        check=True,
    )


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


_MEDIA_PARTS = (
    "media",
    "audio_processing",
    "video_processing",
    "media_probe",
    "media_verify",
    "media_metadata",
    "media_duplicates",
    "post_rules",
    "format_choice",
    "playlist_selection",
    "raw_options",
    "queue_report",
)


_PKG = {name: "processing" if name in _MEDIA_PARTS[:8] else "downloads" for name in _MEDIA_PARTS}


def inspect_source(mod):
    """The module's source; core.processing.media is split across several files, so its source is all of them together."""
    import importlib

    if mod == "core.processing.media":
        return "\n".join(
            Path(importlib.import_module(f"core.{_PKG[name]}.{name}").__file__).read_text(encoding="utf-8")
            for name in _MEDIA_PARTS
        )
    return Path(importlib.import_module(mod).__file__).read_text(encoding="utf-8")


def _src(module):
    return inspect_source(module)


class ExtractArchiveRuleTests(unittest.TestCase):
    """The "Extract archive" after-download action (no FFmpeg needed)."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def _rule(self, **kw):
        from core.processing.media import normalize_rule

        rule = {"name": "unpack", "kind": "archive", "action": "extract"}
        rule.update(kw)
        return normalize_rule(rule)

    def _zip(self, name, members):
        import zipfile

        path = os.path.join(self.tmp, name)
        with zipfile.ZipFile(path, "w") as zf:
            for member, data in members.items():
                zf.writestr(member, data)
        return path

    def test_zip_is_extracted_next_to_itself_and_removed(self):
        from core.processing.media import run_rules

        src = self._zip("pack.zip", {"a.txt": "one", "sub/b.txt": "two"})
        out = run_rules([self._rule()], src)
        folder = os.path.join(self.tmp, "pack")
        self.assertEqual(out["final_path"], folder, out)
        self.assertEqual(Path(folder, "sub", "b.txt").read_text(), "two")
        self.assertFalse(os.path.exists(src))

    def test_keep_original_and_destination_folder(self):
        from core.processing.media import run_rules

        src = self._zip("pack.zip", {"a.txt": "one"})
        dest = os.path.join(self.tmp, "Unpacked")
        out = run_rules([self._rule(keep_original=True, dest_folder=dest)], src)
        self.assertTrue(os.path.exists(src))
        self.assertEqual(Path(dest, "pack", "a.txt").read_text(), "one")
        self.assertTrue(out["steps"][0]["ok"])

    def test_tar_gz_uses_the_name_without_both_suffixes(self):
        import tarfile

        from core.processing.media import run_rules

        path = os.path.join(self.tmp, "data.tar.gz")
        payload = os.path.join(self.tmp, "x.txt")
        Path(payload).write_text("hi")
        with tarfile.open(path, "w:gz") as tf:
            tf.add(payload, arcname="x.txt")
        out = run_rules([self._rule()], path)
        self.assertEqual(out["final_path"], os.path.join(self.tmp, "data"))
        self.assertEqual(Path(self.tmp, "data", "x.txt").read_text(), "hi")

    def test_archive_that_escapes_its_folder_is_refused_and_leaves_nothing(self):
        from core.processing.media import run_rules

        src = self._zip("evil.zip", {"../escaped.txt": "boo"})
        out = run_rules([self._rule()], src)
        self.assertFalse(out["steps"][0]["ok"])
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "escaped.txt")))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "evil")))
        self.assertTrue(os.path.exists(src))

    def test_broken_archive_fails_without_deleting_it(self):
        from core.processing.media import run_rules

        bad = os.path.join(self.tmp, "bad.zip")
        Path(bad).write_bytes(b"not a zip")
        out = run_rules([self._rule()], bad)
        self.assertFalse(out["steps"][0]["ok"])
        self.assertTrue(os.path.exists(bad))

    def test_any_rule_never_touches_archives_and_kind_archive_matches_them(self):
        from core.processing.media import rule_matches

        zip_path = os.path.join(self.tmp, "a.zip")
        self.assertFalse(rule_matches(self._rule(kind="any"), zip_path))
        self.assertTrue(rule_matches(self._rule(kind="archive"), zip_path))
        self.assertFalse(rule_matches(self._rule(kind="archive"), os.path.join(self.tmp, "a.mp3")))


class RenameAndCommandRuleTests(unittest.TestCase):
    """The "Rename (template)" and "Run a command" after-download actions (no FFmpeg needed)."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.file = os.path.join(self.tmp, "clip.mp4")
        Path(self.file).write_bytes(b"data")

    def _rule(self, **kw):
        from core.processing.media import normalize_rule

        rule = {"name": "r", "kind": "video", "action": "rename"}
        rule.update(kw)
        return normalize_rule(rule)

    def test_rename_template_keeps_the_extension_and_cleans_bad_characters(self):
        from core.processing.media import rename_target

        self.assertEqual(
            rename_target("{date} - {name}", self.file, "Site", today="2026-11-18"), "2026-11-18 - clip.mp4"
        )
        self.assertEqual(rename_target('{site}: "{name}"?', self.file, "a/b"), "a_b_ _clip__.mp4")
        self.assertEqual(rename_target("{nope}", self.file), "clip.mp4")  # unknown tag: unchanged
        self.assertEqual(rename_target("...", self.file), "clip.mp4")  # empty after cleaning

    def test_rename_rule_renames_and_never_overwrites(self):
        from core.processing.media import run_rules

        Path(self.tmp, "[Vimeo] clip.mp4").write_bytes(b"other")
        out = run_rules([self._rule(name_template="[{site}] {name}")], self.file, "Vimeo")
        self.assertEqual(os.path.basename(out["final_path"]), "[Vimeo] clip (1).mp4")
        self.assertEqual(Path(self.tmp, "[Vimeo] clip.mp4").read_bytes(), b"other")
        self.assertFalse(os.path.exists(self.file))

    def test_command_runs_with_the_file_as_one_argument(self):
        from core.processing.media import run_rules

        marker = os.path.join(self.tmp, "seen name.txt")
        script = os.path.join(self.tmp, "w.py")
        Path(script).write_text("import sys; open(sys.argv[1], 'w').write(sys.argv[2])")
        spaced = os.path.join(self.tmp, "my clip; echo hi.mp4")
        shutil.move(self.file, spaced)
        command = f'"{sys.executable}" "{script}" "{marker}" {{file}}'
        out = run_rules([self._rule(action="command", command=command)], spaced)
        self.assertTrue(out["steps"][0]["ok"], out)
        self.assertEqual(Path(marker).read_text(), spaced)  # one argument, no shell splitting
        self.assertEqual(out["final_path"], spaced)

    def test_command_failure_stops_the_chain_and_reports_the_exit_code(self):
        from core.processing.media import run_rules

        command = f'"{sys.executable}" -c "import sys; sys.exit(3)"'
        out = run_rules(
            [
                self._rule(action="command", command=command),
                self._rule(name="later", action="rename", name_template="x"),
            ],
            self.file,
        )
        self.assertEqual(len(out["steps"]), 1)
        self.assertFalse(out["steps"][0]["ok"])
        self.assertIn("code 3", out["steps"][0]["error"])
        self.assertTrue(os.path.exists(self.file))

    def test_missing_program_and_empty_command_fail_cleanly(self):
        from core.processing.media import run_rules

        for command in ("definitely-not-a-program-xyz {file}", ""):
            out = run_rules([self._rule(action="command", command=command)], self.file)
            self.assertFalse(out["steps"][0]["ok"], command)


class MediaProcessingFixTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_notes_in_every_pass2_return(self):
        src = inspect_source("core.processing.media")
        self.assertIn("return _aborted_result(output_p, notes)", src)
        self.assertIn('return _failed_result(output_p, result["error"], notes)', src)
        self.assertRegex(src, r'Could not finalize output: \{e\}",\s*notes,')

    def test_channel_map(self):
        from core.processing import audio_processing as ap

        for ok in ("stereo|c0=FL|c1=FR", "mono|c0=0.5*FL+0.5*FR", "5.1|c0=FL"):
            self.assertTrue(ap.is_valid_channel_map(ok), ok)
        for bad in ("stereo,volume=100", "stereo;x", "a'b", "[x]", "", "stereo|c0=FL,afade"):
            self.assertFalse(ap.is_valid_channel_map(bad), bad)
        src = self.dir / "a.mp3"
        src.write_bytes(b"x")
        r = ap.run_audio_processing(
            ap.AudioProcessingOptions(channel_map="stereo,volume=100"), str(src), str(self.dir / "b.mp3")
        )
        self.assertFalse(r["ok"])
        self.assertIn("channel map", r["error"].lower())

    def test_ambiguous_extensions_pass_both_scopes(self):
        from core.processing.media import should_auto_verify

        for scope in ("Audio only", "Video only"):
            ok, _ = should_auto_verify({"enabled": True, "scope": scope, "max_size_mb": 0}, "a.webm", 1)
            self.assertTrue(ok, scope)
        ok, _ = should_auto_verify({"enabled": True, "scope": "Audio only", "max_size_mb": 0}, "a.mp4", 1)
        self.assertFalse(ok)

    def test_unguessable_temp_names(self):
        for mod in ("core.processing.media", "core.processing.media"):
            src = _src(mod)
            self.assertNotIn('output_p.name + ".tmp"', src)
            self.assertIn("uuid.uuid4()", src)
        self.assertNotIn('".trim_tmp"', _src("core.processing.media").replace('.trim_tmp" + output_p.suffix', ""))

    def test_duplicate_scan_can_be_cancelled(self):
        from core.processing.media import find_duplicate_files

        (self.dir / "a.bin").write_bytes(b"x" * 10)
        (self.dir / "b.bin").write_bytes(b"x" * 10)
        ev = threading.Event()
        self.assertEqual(len(find_duplicate_files(str(self.dir), True, ev)["groups"]), 1)
        ev.set()
        self.assertTrue(find_duplicate_files(str(self.dir), True, ev).get("aborted"))


class FilenamePreviewTests(unittest.TestCase):
    def test_preview_matches_ytdlp_naming(self):
        from core.utils import preview_filename, token_text

        name, warns = preview_filename("%(title)s [%(id)s].%(ext)s")
        self.assertEqual(name, "Sample Video\uff1a Part 1 [dQw4w9WgXcQ].mp4")  # yt-dlp swaps ':' for a safe look-alike
        self.assertEqual(warns, [])
        name, _ = preview_filename(token_text("playlist_index") + " - %(title)s.%(ext)s")
        self.assertTrue(name.startswith("003 - "))
        name, _ = preview_filename("%(upload_date>%Y-%m-%d)s %(title)s.%(ext)s")
        self.assertTrue(name.startswith("2026-01-31 "))

    def test_preview_flags_problems(self):
        from core.utils import preview_filename

        name, warns = preview_filename("%(title")
        self.assertIsNone(name)
        self.assertIn("isn't valid", warns[0])
        self.assertIsNone(preview_filename("   ")[0])
        _, warns = preview_filename("%(title)s")
        self.assertTrue(any("extension" in w for w in warns))
        _, warns = preview_filename("%(nope)s.%(ext)s")
        self.assertTrue(any("nope" in w for w in warns))
        _, warns = preview_filename("%(uploader)s/%(title)s.%(ext)s")
        self.assertTrue(any("subfolders" in w for w in warns))
        name, warns = preview_filename("%(title)s.%(ext)s", {"title": "Mine"})
        self.assertEqual((name, warns), ("Mine.mp4", []))

    def test_panel_shows_preview_and_inserts_fields(self):
        from ui.pages.panels import OptionsPanel

        panel = OptionsPanel()
        self.addCleanup(panel.deleteLater)
        self.assertIn("Example: Sample Video", panel.filename_preview_label.text())
        self.assertFalse(panel.filename_insert_btn.isEnabled())
        panel.filename_format_combo.setCurrentText("Custom")
        self.assertTrue(panel.filename_insert_btn.isEnabled())
        panel.custom_filename_edit.setText("")
        panel._insert_filename_field("%(id)s")
        panel._insert_filename_field(".%(ext)s")
        self.assertEqual(panel.custom_filename_edit.text(), "%(id)s.%(ext)s")
        self.assertIn("dQw4w9WgXcQ.mp4", panel.filename_preview_label.text())
        panel.custom_filename_edit.setText("%(broken")
        self.assertIn("isn't valid", panel.filename_preview_label.text())
        panel.filename_format_combo.setCurrentText("Title + ID")
        self.assertIn("[dQw4w9WgXcQ]", panel.filename_preview_label.text())


class PostRulesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def _make(self, name, *extra):
        path = os.path.join(self.tmp, name)
        cmd = [FFMPEG, "-y", "-loglevel", "error", *extra, path]
        try:
            failed = subprocess.run(cmd, capture_output=True).returncode
        except FileNotFoundError:
            need_ffmpeg(self)
            raise
        if failed:
            self.skipTest("this ffmpeg can't build the test file")
        return path

    def _tone(self, name, codec="libopus"):
        return self._make(name, "-f", "lavfi", "-i", "sine=frequency=440:duration=1", "-c:a", codec)

    def _rule(self, **kw):
        from core.processing.media import default_rule, normalize_rule

        rule = default_rule()
        rule.update(kw)
        return normalize_rule(rule)

    def test_normalize_rejects_bad_values(self):
        from core.processing.media import MAX_RULES, normalize_rule, normalize_rules

        r = normalize_rule(
            {
                "name": " x ",
                "action": "rm -rf",
                "kind": "nope",
                "bitrate_kbps": 99999,
                "min_mb": "abc",
                "audio_format": "wav",
            }
        )
        self.assertEqual(
            (r["name"], r["action"], r["kind"], r["bitrate_kbps"], r["min_mb"], r["audio_format"]),
            ("x", "convert_audio", "audio", 320, 0, "mp3"),
        )
        self.assertIsNone(normalize_rule("text"))
        self.assertEqual(normalize_rules("nope"), [])
        self.assertEqual(len(normalize_rules([{}] * 50)), MAX_RULES)

    def test_matching_by_kind_site_extension_and_size(self):
        from core.processing.media import rule_matches

        f = os.path.join(self.tmp, "a.m4a")
        Path(f).write_bytes(b"x" * 2048)
        self.assertTrue(rule_matches(self._rule(), f))
        self.assertFalse(rule_matches(self._rule(kind="video"), f))
        self.assertFalse(rule_matches(self._rule(enabled=False), f))
        self.assertTrue(rule_matches(self._rule(sites="youtube, vimeo"), f, "www.YouTube.com"))
        self.assertFalse(rule_matches(self._rule(sites="vimeo"), f, "youtube.com"))
        self.assertTrue(rule_matches(self._rule(extensions="m4a, .mp3"), f))
        self.assertFalse(rule_matches(self._rule(extensions="webm"), f))
        self.assertFalse(rule_matches(self._rule(min_mb=1), f))
        self.assertTrue(rule_matches(self._rule(min_mb=1), f, size_bytes=5 * 1024 * 1024))
        self.assertFalse(rule_matches(self._rule(kind="any"), os.path.join(self.tmp, "notes.txt")))

    def test_audio_only_webm_counts_as_audio(self):
        from core.processing.media import detect_kind

        self.assertEqual(detect_kind(self._tone("a.webm")), "audio")
        video = self._make("v.mkv", "-f", "lavfi", "-i", "testsrc=duration=1:size=64x64:rate=10", "-c:v", "mpeg4")
        self.assertEqual(detect_kind(video), "video")

    def test_convert_audio_replaces_original(self):
        from core.processing.media import run_rules

        src = self._tone("a.webm")
        out = run_rules([self._rule(audio_format="mp3", bitrate_kbps=128)], src, "youtube.com")
        self.assertTrue(out["changed"])
        self.assertTrue(out["final_path"].endswith(".mp3"))
        self.assertTrue(os.path.getsize(out["final_path"]) > 0)
        self.assertFalse(os.path.exists(src))
        self.assertEqual([x for x in os.listdir(self.tmp) if "converting" in x], [])

    def test_keep_original_and_no_overwrite(self):
        from core.processing.media import run_rules

        src = self._tone("a.webm")
        existing = os.path.join(self.tmp, "a.mp3")
        Path(existing).write_bytes(b"keep me")
        out = run_rules([self._rule(keep_original=True)], src)
        self.assertTrue(os.path.exists(src))
        self.assertEqual(Path(existing).read_bytes(), b"keep me")
        self.assertTrue(out["final_path"].endswith("a (1).mp3"))

    def test_same_format_is_skipped(self):
        from core.processing.media import run_rules

        src = self._tone("a.mp3", "libmp3lame")
        out = run_rules([self._rule(audio_format="mp3")], src)
        self.assertFalse(out["changed"])
        self.assertTrue(out["steps"][0]["skipped"])

    def test_remux_container(self):
        from core.processing.media import run_rules

        src = self._make("v.mkv", "-f", "lavfi", "-i", "testsrc=duration=1:size=64x64:rate=10", "-c:v", "mpeg4")
        out = run_rules([self._rule(kind="video", action="remux", container="mp4")], src)
        self.assertTrue(out["final_path"].endswith("v.mp4"), out)
        self.assertFalse(os.path.exists(src))

    def test_move_and_chain(self):
        from core.processing.media import run_rules

        src = self._tone("a.webm")
        dest = os.path.join(self.tmp, "Music")
        rules = [self._rule(name="to mp3"), self._rule(name="file it", action="move", kind="audio", dest_folder=dest)]
        out = run_rules(rules, src)
        self.assertEqual(os.path.dirname(out["final_path"]), dest)
        self.assertTrue(out["final_path"].endswith(".mp3"))
        self.assertEqual([s["ok"] for s in out["steps"]], [True, True])
        # moving a second file with the same name never overwrites
        shutil.copy(out["final_path"], os.path.join(self.tmp, "a2.mp3"))
        out2 = run_rules(
            [self._rule(action="move", kind="audio", dest_folder=dest, extensions="mp3")],
            os.path.join(self.tmp, "a2.mp3"),
        )
        self.assertNotEqual(out2["final_path"], out["final_path"])
        self.assertTrue(os.path.exists(out["final_path"]))
        self.assertEqual(len(os.listdir(dest)), 2)

    def test_failure_keeps_original_and_stops_chain(self):
        from core.processing.media import run_rules

        bad = os.path.join(self.tmp, "broken.m4a")
        Path(bad).write_bytes(b"not audio at all")
        dest = os.path.join(self.tmp, "Out")
        out = run_rules([self._rule(), self._rule(action="move", dest_folder=dest)], bad)
        self.assertEqual(len(out["steps"]), 1)
        self.assertFalse(out["steps"][0]["ok"])
        self.assertTrue(os.path.exists(bad))
        self.assertFalse(os.path.exists(dest))
        self.assertEqual([x for x in os.listdir(self.tmp) if "converting" in x], [])
        self.assertFalse(out["changed"])


if __name__ == "__main__":
    unittest.main()
