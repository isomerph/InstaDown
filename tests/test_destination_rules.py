"""F37: the user's own folder rules (site / name / ext / regex)."""

import time
import unittest

import _testkit  # noqa: F401
from core.downloads.destination_rules import match_folder, parse_rules, regex_problem, safe_subpath

TEXT = """
# comment
site example.com = Courses
name *.pdf = Documents/Papers
ext zip, .RAR = Archives
regex ^S\\d\\dE\\d\\d = Shows
"""


class DestinationRulesTests(unittest.TestCase):
    def test_parse_and_match_first_wins(self):
        rules, bad = parse_rules(TEXT)
        self.assertEqual((len(rules), bad), (4, []))
        self.assertEqual(match_folder(rules, url="https://www.example.com/v"), "Courses")
        self.assertEqual(match_folder(rules, url="https://notexample.com/v"), "")
        self.assertEqual(match_folder(rules, filename="paper.PDF"), "Documents/Papers")
        self.assertEqual(match_folder(rules, url="https://x.org/a/b.rar"), "Archives")
        self.assertEqual(match_folder(rules, title="S01E02 Pilot"), "Shows")
        self.assertEqual(match_folder(rules, title="Nothing"), "")

    def test_bad_lines_are_reported_not_used(self):
        rules, bad = parse_rules(
            "foo x = A\nsite = B\nsite a.com =\nregex (a+)+ = C\nregex (a)\\1 = D\nname *.x = ../out"
        )
        self.assertEqual(rules, [])
        self.assertEqual(len(bad), 6)

    def test_paths_cannot_escape(self):
        for text in ("..", "../x", "a/../b", "/abs", "C:\\x", "\\\\server\\share", "", "a/b/c/d/e"):
            self.assertEqual(safe_subpath(text), "", text)
        self.assertEqual(safe_subpath("a\\b/ c? "), "a/b/c_")
        self.assertEqual(safe_subpath("CON"), "_CON")

    def test_regex_limits(self):
        self.assertTrue(regex_problem("x" * 500))
        self.assertTrue(regex_problem("".join(["(", "a+", ")+$"])))  # a repeat inside a repeat, built apart on purpose
        self.assertTrue(regex_problem(".*.*.*x"))
        self.assertTrue(regex_problem("("))
        self.assertEqual(regex_problem(r"^S\d\dE\d\d"), "")

    def test_long_text_is_bounded(self):
        rules, _ = parse_rules("regex ^(a|b)*c = X")
        started = time.monotonic()
        match_folder(rules, title="a" * 100000)
        self.assertLess(time.monotonic() - started, 1)

    def test_folder_resolver_takes_levels(self):
        from pathlib import Path

        from core.utils import resolve_download_folder

        out = resolve_download_folder(Path("/dl"), "", "", "", category_folder="Documents/Papers")
        self.assertEqual(out, Path("/dl/Documents/Papers"))


if __name__ == "__main__":
    unittest.main()
