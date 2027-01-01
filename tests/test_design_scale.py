"""Margins, gaps and fixed corner radii in `src/ui` stay on the design scale (`core/theme/design_tokens.py`):
gaps on the 4-point scale, radii from RADIUS / QSS_PILL. `tools/audit_shapes.py` lists offenders."""

import sys
import unittest
from pathlib import Path

import _testkit  # noqa: F401

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import audit_shapes  # noqa: E402


class DesignScaleTests(unittest.TestCase):
    def test_no_margin_gap_or_radius_is_off_the_scale(self):
        offenders = [f"{rel}:{line}: {what}" for rel, line, what in audit_shapes.audit()]
        self.assertEqual(offenders, [], "use a SPACE step or a RADIUS / QSS_PILL value (see tools/audit_shapes.py)")

    def test_the_audit_catches_a_stray_value(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "bad.py").write_text(
                "w.setContentsMargins(18, 0, 0, 0)\nw.setSpacing(10)\np.drawRoundedRect(r, 11, 11)\n"
            )
            (root / "ok.py").write_text(
                "w.setContentsMargins(16, 0, 0, 0)\nw.setSpacing(8)\np.drawRoundedRect(r, 12, 12)\n"
            )
            old = audit_shapes.ROOT
            audit_shapes.ROOT = root
            try:
                found = audit_shapes.audit(root)
            finally:
                audit_shapes.ROOT = old
        self.assertEqual(sorted({w for _r, _l, w in found}), ["gap 10", "margin 18", "radius 11"])


if __name__ == "__main__":
    unittest.main()
