"""Write docs/SETTINGS_SCOPES.md: every setting and whether it acts per download, on the whole queue, or app-wide.

python tools/make_settings_scopes.py            # rewrite the file
python tools/make_settings_scopes.py --check    # exit 1 when it is out of date"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
OUT = ROOT / "docs" / "SETTINGS_SCOPES.md"

HEAD = """# Where each setting takes effect

Every saved setting acts in one of three places. This file is made by `python tools/make_settings_scopes.py` from
`src/core/settings_scope.py` and the Settings pages; a test keeps it current.

- **Per download**: copied into each download when you add it. Downloads already in the queue keep what they had.
- **Whole queue**: acts on the queue as a whole, straight away, including downloads that are waiting or running.
- **Whole app**: how the application looks and behaves. No download carries a copy.

"""


def render() -> str:
    from core.settings_scope import SCOPE_NAMES, scope_of
    from ui.window.settings_nav import CATEGORY_KEYS

    parts = [HEAD]
    for category, keys in CATEGORY_KEYS.items():
        parts.append(f"## {category}\n\n| Setting | Acts on |\n|---|---|\n")
        parts.extend(f"| `{key}` | {SCOPE_NAMES[scope_of(key, category)]} |\n" for key in keys)
        parts.append("\n")
    return "".join(parts).rstrip("\n") + "\n"


def main(argv: list[str]) -> int:
    text = render()
    if "--check" in argv:
        return 0 if OUT.exists() and OUT.read_text(encoding="utf-8") == text else 1
    OUT.write_text(text, encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
