"""Documents that say which version or which name the app has must not fall behind the code."""

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from core.constants import APP_NAME, APP_UPDATE_REPO, __version__

OLD_NAME = re.compile(r"media[ _-]?downloader(?:[ _-]?ultra)?", re.I)

# Where the old name may still appear: history, the rename notes and the migration code that looks for old entries.
ALLOWED = {
    "Changelog.md",
    "ROADMAP.md",
    "README.md",
    "docs/INSTALL.md",
    "docs/releasing.md",
    "src/core/constants.py",
    "src/core/system/autostart.py",
    "src/core/system/associations.py",
    "packaging/installer.iss",
    "tests/test_default_manager.py",
    "tests/test_docs_drift.py",
    "tests/test_release_signature.py",
}
TEXT_SUFFIXES = {".py", ".md", ".txt", ".toml", ".yml", ".yaml", ".json", ".js", ".html", ".spec", ".iss", ".service"}


def _files():
    for path in ROOT.rglob("*"):
        rel = path.relative_to(ROOT).as_posix()
        if not path.is_file() or path.suffix not in TEXT_SUFFIXES:
            continue
        if rel.startswith((".git/", ".venv/", "node_modules/", "tests/screenshot_baselines/")) or rel == "uv.lock":
            continue
        yield rel, path


class NameDriftTests(unittest.TestCase):
    def test_the_old_name_only_appears_where_it_is_meant_to(self):
        if not (ROOT / ".git").exists():
            self.skipTest("needs a checkout")
        found = []
        for rel, path in _files():
            if rel in ALLOWED:
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            if OLD_NAME.search(text):
                found.append(rel)
        self.assertEqual(found, [], "still uses the old name Media Downloader (Ultra)")

    def test_the_app_and_repo_names(self):
        self.assertEqual(APP_NAME, "InstaDown")
        self.assertEqual(APP_UPDATE_REPO, "isomerph/InstaDown")

    def test_project_name_in_pyproject_and_lock_agree(self):
        toml = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        lock = (ROOT / "uv.lock").read_text(encoding="utf-8")
        name = re.search(r'^name = "([^"]+)"', toml, re.M).group(1)
        self.assertEqual(name, "instadown")
        self.assertIn(f'name = "{name}"\nversion = "{__version__}"\nsource = {{ virtual = "." }}', lock)


class VersionDriftTests(unittest.TestCase):
    def test_version_agrees_in_code_and_pyproject(self):
        toml = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn(f'version = "{__version__}"', toml)

    def test_roadmap_status_names_the_current_version(self):
        text = (ROOT / "ROADMAP.md").read_text(encoding="utf-8")
        status = text.split("## Where the project stands", 1)[1].split("## Do next", 1)[0]
        self.assertIn(__version__, status, "update 'Where the project stands' in ROADMAP.md")

    def test_readme_and_docs_use_the_current_clone_url(self):
        for name in ("README.md", "CONTRIBUTING.md"):
            text = (ROOT / name).read_text(encoding="utf-8")
            self.assertIn("github.com/isomerph/InstaDown.git", text, name)
            self.assertNotIn("isomerph/Media-Downloader", text, name)


if __name__ == "__main__":
    unittest.main()
