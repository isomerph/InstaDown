"""E12: the supported-sites helpers (host guess, host lookup, the failure hints)."""

import io
import unittest
from contextlib import redirect_stderr
from unittest.mock import patch

import _testkit  # noqa: F401
from core.history import extractor_info as E


class HostGuessTests(unittest.TestCase):
    def test_longest_host_wins_and_escapes_are_removed(self):
        self.assertEqual(E._extractor_hostname(r"https?://(?:www\.)?example\.com/watch"), "example.com")
        self.assertEqual(
            E._extractor_hostname(r"https?://(?:m\.|www\.)?video\.Example\.org/(?P<id>\d+)"), "video.example.org"
        )

    def test_patterns_without_a_host_give_nothing(self):
        self.assertEqual(E._extractor_hostname(""), "")
        self.assertEqual(E._extractor_hostname(r"(?P<id>\d+)"), "")


class LookupTests(unittest.TestCase):
    LIST = [
        {"name": "a", "hostname": "example.com"},
        {"name": "b", "hostname": ""},
        {"name": "c", "hostname": "other.org"},
    ]

    def test_host_and_subdomains_match(self):
        names = lambda host: [e["name"] for e in E.extractors_for_host(host, self.LIST)]  # noqa: E731
        self.assertEqual(names("example.com"), ["a"])
        self.assertEqual(names("WWW.Example.com."), ["a"])
        self.assertEqual(names("cdn.example.com"), ["a"])
        self.assertEqual(names("notexample.com"), [])
        self.assertEqual(names(""), [])

    def test_without_a_list_the_cached_list_is_used(self):
        with patch.object(E, "list_yt_dlp_extractors", return_value=self.LIST) as listed:
            self.assertEqual(len(E.extractors_for_host("other.org")), 1)
        listed.assert_called_once()


class ListTests(unittest.TestCase):
    def tearDown(self):
        E._EXTRACTOR_CACHE = None

    def test_the_walk_skips_broken_extractors_sorts_and_caches(self):
        class Good:
            IE_NAME = "Zed"
            IE_DESC = "desc"
            _VALID_URL = r"https?://zed\.example\.com/\d+"

        class Broken:
            IE_NAME = "broken"
            WORKING = False

        class Multi:
            IE_NAME = "alpha"
            IE_DESC = None
            _VALID_URL = (r"https?://a\.example\.net/x", r"https?://b\.example\.net/y")

        E._EXTRACTOR_CACHE = None
        err = io.StringIO()
        with patch("yt_dlp.extractor.gen_extractor_classes", return_value=[Good, Broken, Multi]):
            with redirect_stderr(err):
                found = E.list_yt_dlp_extractors(force_refresh=True)
        self.assertEqual([e["name"] for e in found], ["alpha", "Zed"])
        self.assertEqual(found[0]["description"], "")
        self.assertIn(" | ", found[0]["url_pattern"])
        self.assertEqual(found[1]["hostname"], "zed.example.com")
        self.assertIs(E.list_yt_dlp_extractors(), found)  # cached: no second walk


class HintTests(unittest.TestCase):
    def test_unsupported_names_the_host(self):
        hint = E.site_support_hint(
            "https://www.nowhere.example/v", "ERROR: Unsupported URL: https://www.nowhere.example/v"
        )
        self.assertIn("nowhere.example", hint)
        self.assertNotIn("www.", hint)

    def test_other_actionable_categories_have_hints(self):
        self.assertIn(
            "login", E.site_support_hint("https://x.example/v", "ERROR: Sign in to confirm, login required").lower()
        )

    def test_unknown_failures_give_no_hint(self):
        self.assertEqual(E.site_support_hint("https://x.example/v", "something odd"), "")
        self.assertEqual(E.site_support_hint("", ""), "")


if __name__ == "__main__":
    unittest.main()
