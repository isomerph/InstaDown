import os
import unittest

import _testkit  # noqa: F401

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication

_app = QApplication.instance() or QApplication([])

from ui.toolkit import motion
from ui.toolkit.shape_spinner import SHAPES, ShapeSpinner, blob_points


class LivelyMotionTests(unittest.TestCase):
    def setUp(self):
        os.environ["MD_REDUCED_MOTION"] = "0"
        motion.reset_cache()
        self.addCleanup(self._restore)

    def _restore(self):
        os.environ.pop("MD_REDUCED_MOTION", None)
        motion.set_lively(False)
        motion.reset_cache()

    def test_off_by_default_and_reduced_motion_wins(self):
        motion.set_lively(False)
        self.assertFalse(motion.lively())
        motion.set_lively(True)
        self.assertTrue(motion.lively())
        os.environ["MD_REDUCED_MOTION"] = "1"
        motion.reset_cache()
        self.assertFalse(motion.lively())

    def test_spring_overshoots_then_settles(self):
        x, v, peak = 0.0, 0.0, 0.0
        for _ in range(300):
            x, v = motion.spring_step(x, v, 1.0, 0.016)
            peak = max(peak, x)
        self.assertGreater(peak, 1.0, "a bouncy spring overshoots")
        self.assertTrue(motion.spring_settled(x, v, 1.0))

    def test_spring_object_jumps_when_off_and_runs_when_on(self):
        seen = []
        s = motion.Spring(None, 0.0, lambda: seen.append(1))
        motion.set_lively(False)
        s.to(1.0)
        self.assertEqual(s.value, 1.0)
        self.assertFalse(s.running)
        motion.set_lively(True)
        s.to(0.0)
        self.assertTrue(s.running)
        self.assertEqual(s.value, 1.0, "starts moving from where it is")
        s.jump(0.0)
        self.assertFalse(s.running)

    def test_blob_outline_changes_between_shapes(self):
        circle = blob_points(0.0)
        square = blob_points(1.0)
        self.assertEqual(len(circle), len(square))
        radii = {round(max(abs(x) for x, _ in blob_points(float(i))), 2) for i in range(len(SHAPES))}
        self.assertGreater(len(radii), 1)
        self.assertNotEqual(circle, square)

    def test_spinner_runs_only_when_lively_and_visible(self):
        spinner = ShapeSpinner(32)
        self.addCleanup(spinner.deleteLater)
        motion.set_lively(False)
        spinner.show()
        self.assertFalse(spinner.animating())
        spinner.hide()
        motion.set_lively(True)
        spinner.show()
        self.assertTrue(spinner.animating())
        spinner.hide()
        self.assertFalse(spinner.animating())
        self.assertTrue(spinner.grab().width() > 0)


if __name__ == "__main__":
    unittest.main()
