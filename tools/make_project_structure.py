"""Write project_structure.txt: the tree of every file git tracks.

python tools/make_project_structure.py            # rewrite the file
python tools/make_project_structure.py --check    # exit 1 when it is out of date"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "project_structure.txt"

# Folders full of pictures are shown as one line with a count instead of one line per file.
COLLAPSED = {
    "tests/screenshot_baselines": "screenshots the UI tests compare against",
    "docs/ux-audit": "screenshots for docs/UI_AUDIT.md",
}

TAIL = """
See docs/DEVELOPMENT.md (Source layout) for what each package holds.
Generated from `git ls-files` by `python tools/make_project_structure.py`; a test keeps it current.
"""


def tracked() -> list[str]:
    done = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True)
    return sorted(line for line in done.stdout.splitlines() if line)


def _tree(paths: list[str]) -> dict:
    root: dict = {}
    for path in paths:
        node = root
        *folders, name = path.split("/")
        for folder in folders:
            node = node.setdefault(folder, {})
        node[name] = None
    return root


def _lines(node: dict, prefix: str, here: str) -> list[str]:
    out: list[str] = []
    folders = sorted((k for k, v in node.items() if v is not None), key=str.casefold)
    files = sorted((k for k, v in node.items() if v is None), key=str.casefold)
    for name in folders + files:
        child = node[name]
        out.append(f"{prefix}+-- {name}")
        if child is None:
            continue
        path = f"{here}{name}"
        if path in COLLAPSED:
            count = sum(1 for _ in _walk(child))
            out.append(f"{prefix}|   +-- ({count} files: {COLLAPSED[path]})")
            continue
        out.extend(_lines(child, prefix + "|   ", path + "/"))
    return out


def _walk(node: dict):
    for value in node.values():
        if value is None:
            yield 1
        else:
            yield from _walk(value)


def render() -> str:
    return "\n".join(_lines(_tree(tracked()), "", "")) + "\n" + TAIL


def main(argv: list[str]) -> int:
    text = render()
    if "--check" in argv:
        if OUT.read_text(encoding="utf-8") != text:
            print("project_structure.txt is out of date: run python tools/make_project_structure.py")
            return 1
        return 0
    OUT.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
