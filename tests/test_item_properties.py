"""U5: the inspector's Settings and Advanced tabs read saved item data and never show a secret."""

import unittest

import _testkit  # noqa: F401
from core.downloads import item_properties as P

SECRET_ITEM = {
    "url": "https://user:hunter2@site.test/watch?v=1&token=abc123",
    "title": "T",
    "folder": "/downloads",
    "priority": "High",
    "options": {
        "format": "bv*+ba/b",
        "proxy": "http://u:pw@proxy.test:8080",
        "merge_output_format": "mkv",
        "postprocessors": [{"key": "FFmpegMetadata"}],
        "ratelimit": 1024 * 1024,
    },
    "_pool_proxy": "http://u:pw@proxy.test:8080",
    "_route": {"proxy": "http://u:pw@proxy.test:8080", "policy": "required"},
    "download_settings": {
        "panel": {
            "media_type": "video",
            "preferred_quality": "1080p",
            "container": "MKV",
            "download_subs": True,
            "sub_lang": "en,  de",
            "sub_format": "SRT",
            "audio_language": "en",
            "embed_metadata": True,
        }
    },
    "retry_policy": {"max_retries": 3},
    "retry_count": 1,
    "error_category": "network",
}


class PropertiesTests(unittest.TestCase):
    def test_settings_are_plain_and_complete(self):
        rows = dict(P.settings_lines(SECRET_ITEM))
        self.assertEqual(rows["Quality"], "1080p")
        self.assertEqual(rows["Container"], "MKV")
        self.assertEqual(rows["Subtitles"], "en, de (SRT)")
        self.assertEqual(rows["Audio language"], "en")
        self.assertEqual(rows["Embed metadata"], "yes")
        self.assertEqual(rows["Speed limit"], "1.0 MB/s")
        self.assertEqual(rows["Automatic retries"], "3")

    def test_advanced_lists_the_technical_side(self):
        rows = dict(P.advanced_lines(SECRET_ITEM))
        self.assertEqual(rows["Engine"], "yt-dlp")
        self.assertEqual(rows["Format selector"], "bv*+ba/b")
        self.assertEqual(rows["Processing steps"], "FFmpegMetadata")
        self.assertEqual(rows["Route policy"], "required")
        self.assertEqual(rows["Error code"], "network")

    def test_no_secret_reaches_either_tab(self):
        text = P.as_text(P.settings_lines(SECRET_ITEM) + P.advanced_lines(SECRET_ITEM), "")
        for secret in ("hunter2", "abc123", "pw@", "u:pw"):
            self.assertNotIn(secret, text)
        self.assertIn("proxy.test", text)
        self.assertIn("site.test/watch", text)

    def test_empty_and_odd_items_do_not_crash(self):
        for item in ({}, {"options": None, "download_settings": "x"}, {"url": None}):
            P.settings_lines(item)
            P.advanced_lines(item)
        self.assertEqual(P.as_text([], "none"), "none")

    def test_subtitles_only_and_direct_jobs_are_named(self):
        item = {
            "url": "http://a.test/f.zip",
            "options": {"_job_kind": "direct", "skip_download": True},
            "download_settings": {"panel": {"download_scope": "subtitles"}},
        }
        self.assertEqual(dict(P.settings_lines(item))["What to download"], "Subtitles only")
        advanced = dict(P.advanced_lines(item))
        self.assertEqual(advanced["Engine"], "Direct download")
        self.assertIn("not downloaded", advanced["Media file"])


if __name__ == "__main__":
    unittest.main()
