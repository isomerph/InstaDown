"""Audit of corner radii, margins and gaps in `src/ui` against the design scale (`core/theme/design_tokens.py`).

    python tools/audit_shapes.py          list every value that is not on the scale
    python tools/audit_shapes.py --check  exit 1 if there is one (the test suite runs this)

Margins and gaps must be on the 4-point scale (`SPACE`); a fixed corner radius must be one of the `RADIUS` or
`QSS_PILL` values. A radius worked out from the size (`h / 2`) is not a literal and is not listed."""

from __future__ import annotations

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from core.theme.design_tokens import QSS_PILL, RADIUS, SPACE  # noqa: E402

GAPS = {0, 1, *SPACE.values()}  # 1 is a hairline between rows that must touch visually
RADII = {v for v in (*RADIUS.values(), *QSS_PILL.values()) if v < 100} | {2, 3}  # 2 and 3: thin tracks and bars
SPACING_CALLS = {"setSpacing", "setHorizontalSpacing", "setVerticalSpacing", "addSpacing"}
RADIUS_CALLS = {"drawRoundedRect", "rounded"}
CSS_RADIUS = __import__("re").compile(r"border-radius:\s*(\d+)px")


def _number(node: ast.AST) -> float | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, int | float) and not isinstance(node.value, bool):
        return node.value
    return None


def audit(root: Path = ROOT / "src" / "ui") -> list[tuple[str, int, str]]:
    found: list[tuple[str, int, str]] = []
    for path in sorted(root.rglob("*.py")):
        rel = str(path.relative_to(ROOT))
        source = path.read_text(encoding="utf-8")
        try:
            tree = ast.parse(source)
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
                if name == "setContentsMargins":
                    for arg in node.args:
                        value = _number(arg)
                        if value is not None and value not in GAPS:
                            found.append((rel, node.lineno, f"margin {value:g}"))
                elif name in SPACING_CALLS and node.args:
                    value = _number(node.args[-1])
                    if value is not None and value not in GAPS:
                        found.append((rel, node.lineno, f"gap {value:g}"))
                elif name in RADIUS_CALLS:
                    for arg in node.args[-2:] if name == "drawRoundedRect" else node.args[1:2]:
                        value = _number(arg)
                        if value is not None and value not in RADII:
                            found.append((rel, node.lineno, f"radius {value:g}"))
        if path.name == "theme.py" and path.parent.name == "toolkit":  # (its style sheet is built from the tokens)
            continue
        for number, line in enumerate(source.splitlines(), 1):
            for match in CSS_RADIUS.finditer(line):
                if int(match.group(1)) not in RADII:
                    found.append((rel, number, f"radius {match.group(1)}px"))
    return found


def main(argv: list[str]) -> int:
    found = audit()
    for rel, line, what in found:
        print(f"{rel}:{line}: {what}")
    print(f"{len(found)} value(s) off the scale")
    return 1 if found and "--check" in argv else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
