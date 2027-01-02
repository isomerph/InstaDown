"""project_structure.txt lists every tracked file; it is made by tools/make_project_structure.py."""

import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import make_project_structure as tool


@unittest.skipUnless(shutil.which("git") and (ROOT / ".git").exists(), "needs a git checkout")
class ProjectStructureTests(unittest.TestCase):
    def test_file_is_current(self):
        self.assertEqual(
            tool.OUT.read_text(encoding="utf-8"), tool.render(), "run: python tools/make_project_structure.py"
        )

    def test_every_tracked_file_is_listed_or_inside_a_collapsed_folder(self):
        text = tool.render()
        for path in tool.tracked():
            if any(path.startswith(folder + "/") for folder in tool.COLLAPSED):
                continue
            self.assertIn("+-- " + path.rsplit("/", 1)[-1], text, path)

    def test_check_flag_reports_state(self):
        done = subprocess.run(
            [sys.executable, str(ROOT / "tools" / "make_project_structure.py"), "--check"], capture_output=True
        )
        self.assertEqual(done.returncode, 0, done.stdout.decode())


if __name__ == "__main__":
    unittest.main()
