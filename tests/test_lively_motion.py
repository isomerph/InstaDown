import os
import sys
import unittest

import _testkit  # noqa: F401

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

_app = QApplication.instance() or QApplication([])

from ui.toolkit import motion

# The motion tests need animation on whatever the machine's own reduced-motion setting says (a Windows CI runner
# reports it as on), so the whole file pins it; tests that want it off set "1" themselves.
os.environ["MD_REDUCED_MOTION"] = "0"
motion.reset_cache()
from ui.toolkit.shape_spinner import SHAPES, ShapeSpinner, blob_points


class LivelyMotionTests(unittest.TestCase):
    def setUp(self):
        os.environ["MD_REDUCED_MOTION"] = "0"
        motion.reset_cache()
        self.addCleanup(self._restore)

    def _restore(self):
        os.environ.update(MD_REDUCED_MOTION="0")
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


class LivelyWidgetTests(unittest.TestCase):
    def setUp(self):
        os.environ["MD_REDUCED_MOTION"] = "0"
        motion.reset_cache()
        self.addCleanup(self._restore)

    def _restore(self):
        os.environ.update(MD_REDUCED_MOTION="0")
        motion.set_lively(False)
        motion.reset_cache()

    def _shown(self, widget):
        from ui.toolkit.lively import LivelyEffects

        LivelyEffects.install(_app)
        widget.show()
        _app.processEvents()
        self.addCleanup(widget.deleteLater)
        return widget

    def test_every_button_and_check_box_gets_a_helper_but_menu_buttons_do_not(self):
        from PySide6.QtWidgets import QCheckBox, QMenu, QPushButton

        from ui.toolkit.lively import _Morph

        tonal = QPushButton("Pause")
        tonal.setProperty("variant", "tonal")
        plain = QPushButton("Plain")
        with_menu = QPushButton("Menu")
        with_menu.setProperty("variant", "tonal")
        with_menu.setMenu(QMenu(with_menu))
        check = QCheckBox("Option")
        for w in (tonal, plain, with_menu, check):
            self._shown(w)
        has = lambda w: w.findChild(_Morph) is not None  # noqa: E731
        self.assertEqual([has(w) for w in (tonal, plain, with_menu, check)], [True, True, False, True])

    def test_drawing_works_with_the_setting_off_and_on(self):
        from PySide6.QtWidgets import QCheckBox, QPushButton

        button = QPushButton("Pause")
        button.setProperty("variant", "accent")
        button.setCheckable(True)
        check = QCheckBox("Embed thumbnail")
        for w in (button, check):
            self._shown(w)
        for lively in (False, True):
            motion.set_lively(lively)
            for w in (button, check):
                w.setChecked(not w.isChecked())
                self.assertFalse(w.grab().isNull())

    def test_pressed_button_squeezes_and_the_selected_one_changes_shape(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QPushButton

        from ui.toolkit.lively import _Morph

        motion.set_lively(True)
        button = QPushButton("Pause")
        button.setProperty("variant", "tonal")
        button.setCheckable(True)
        self._shown(button)
        morph = button.findChild(_Morph)
        QTest.mousePress(button, Qt.MouseButton.LeftButton)
        self.assertEqual(morph.press.target, 1.0)
        QTest.mouseRelease(button, Qt.MouseButton.LeftButton)
        button.setChecked(True)
        self.assertEqual(morph.on.target, 1.0)

    def test_switch_springs_unless_the_system_asks_for_reduced_motion(self):
        from ui.toolkit.kit_widgets import Switch

        motion.set_lively(False)
        spring = Switch(False)
        spring.setChecked(True)
        self.assertTrue(spring._spring.running)  # the switch's own motion does not need the Lively setting
        os.environ["MD_REDUCED_MOTION"] = "1"
        motion.reset_cache()
        self.addCleanup(os.environ.__setitem__, "MD_REDUCED_MOTION", "0")
        self.addCleanup(motion.reset_cache)
        still = Switch(False)
        still.setChecked(True)
        self.assertFalse(still._spring.running)
        self.assertEqual(still._spring.value, 1.0)


class LivelyRailTests(unittest.TestCase):
    def setUp(self):
        os.environ["MD_REDUCED_MOTION"] = "0"
        motion.reset_cache()
        self.addCleanup(
            lambda: (os.environ.update(MD_REDUCED_MOTION="0"), motion.set_lively(False), motion.reset_cache())
        )

    def _rail(self):
        from ui.toolkit.sidebar_nav import NavRailList

        rail = NavRailList()
        for name in ("Add", "Queue", "History"):
            rail.addItem(name)
        rail.resize(120, 200)
        rail.show()
        rail.setCurrentRow(0)
        _app.processEvents()
        self.addCleanup(rail.deleteLater)
        return rail

    def test_pill_moves_by_spring_and_stretches_only_when_lively(self):
        rail = self._rail()
        motion.set_lively(False)
        rail.setCurrentRow(2)
        self.assertFalse(rail._spring.running or rail._spring.value != 2)
        resting = rail._pill_rect()
        motion.set_lively(True)
        rail.setCurrentRow(0)
        self.assertTrue(rail._spring.running)
        rail._spring.jump(0.5)
        moving = rail._pill_rect()
        rail._spring.jump(0.0)
        still = rail._pill_rect()
        self.assertGreater(moving.height(), still.height())
        self.assertIsNotNone(resting)

    def test_icon_tilt_is_zero_when_motion_is_off(self):
        rail = self._rail()
        rail._tilt_row = 1
        rail._tilt.jump(1.0)
        motion.set_lively(False)
        self.assertEqual(rail.tilt_for(1), 0.0)
        motion.set_lively(True)
        self.assertEqual(rail.tilt_for(1), 1.0)
        self.assertEqual(rail.tilt_for(0), 0.0)


class LivelyCardTests(unittest.TestCase):
    def setUp(self):
        os.environ["MD_REDUCED_MOTION"] = "0"
        motion.reset_cache()
        self.addCleanup(
            lambda: (os.environ.update(MD_REDUCED_MOTION="0"), motion.set_lively(False), motion.reset_cache())
        )

    def test_shape_and_fill_follow_hover_and_selection(self):
        from ui.toolkit.kit_base import pal
        from ui.toolkit.lively import card_fill, card_shape

        self.assertLess(card_shape(0, 0, 90), card_shape(1, 0, 90))
        self.assertLess(card_shape(1, 0, 90), card_shape(1, 1, 90))
        self.assertLessEqual(card_shape(1, 1, 40), 20.0, "never rounder than a pill")
        palette = pal()
        rest, picked = card_fill("downloading", 0, 0, palette), card_fill("downloading", 1, 1, palette)
        self.assertNotEqual(rest.name(), picked.name())
        self.assertNotEqual(card_fill("failed", 0, 0, palette).name(), card_fill("done", 0, 0, palette).name())

    def test_stylesheet_hands_the_background_over_only_while_lively(self):
        from ui.toolkit.lively import lively_qss

        motion.set_lively(False)
        self.assertEqual(lively_qss(), "")
        motion.set_lively(True)
        self.assertIn('QFrame[queueCard="true"][selected="true"]', lively_qss())

    def test_queue_card_paints_in_both_modes_and_selection_moves_the_spring(self):
        from ui.queue_view.lists_queue_cards import QueueItemCard

        card = QueueItemCard("a")
        card.resize(500, 80)
        card.show()
        self.addCleanup(card.deleteLater)
        for lively in (False, True):
            motion.set_lively(lively)
            self.assertFalse(card.grab().isNull())
        card.set_selected(True)
        self.assertEqual(card._open_spring.target, 1.0)
        card.set_selected(False)
        self.assertEqual(card._open_spring.target, 0.0)


class PageEntranceTests(unittest.TestCase):
    def setUp(self):
        os.environ["MD_REDUCED_MOTION"] = "0"
        motion.reset_cache()
        self.addCleanup(
            lambda: (os.environ.update(MD_REDUCED_MOTION="0"), motion.set_lively(False), motion.reset_cache())
        )

    def test_entrance_slides_in_then_removes_its_effect(self):
        from PySide6.QtWidgets import QLabel

        from ui.toolkit.lively import _Slide, play_entrance

        page = QLabel("page")
        page.resize(200, 100)
        page.show()
        self.addCleanup(page.deleteLater)
        motion.set_lively(False)
        play_entrance(page)
        self.assertIsNone(page.graphicsEffect())
        motion.set_lively(True)
        play_entrance(page)
        self.assertIsInstance(page.graphicsEffect(), _Slide)
        self.assertFalse(page.grab().isNull())
        import time

        deadline = time.monotonic() + 5
        while page.graphicsEffect() is not None and time.monotonic() < deadline:
            _app.processEvents()
            time.sleep(0.01)
        self.assertIsNone(page.graphicsEffect(), "the effect is removed once the spring settles")


class SearchPillTests(unittest.TestCase):
    def setUp(self):
        os.environ["MD_REDUCED_MOTION"] = "0"
        motion.reset_cache()
        self.addCleanup(
            lambda: (os.environ.update(MD_REDUCED_MOTION="0"), motion.set_lively(False), motion.reset_cache())
        )

    def test_pill_rests_small_opens_on_text_and_is_untouched_when_off(self):
        from PySide6.QtWidgets import QLineEdit

        from ui.toolkit.lively import SearchPill

        edit = QLineEdit()
        edit.setMinimumWidth(180)
        edit.setPlaceholderText("Filter")
        pill = SearchPill(edit)
        self.addCleanup(edit.deleteLater)
        self.assertEqual(edit.minimumWidth(), 180)
        motion.set_lively(True)
        self.assertEqual(edit.maximumWidth(), SearchPill.CLOSED)
        self.assertEqual(edit.placeholderText(), "")
        edit.setText("abc")
        self.assertTrue(pill._spring.running)
        pill._spring.jump(1.0)
        self.assertEqual(edit.maximumWidth(), SearchPill.OPEN)
        edit.clear()
        pill._spring.jump(0.0)
        motion.set_lively(False)
        self.assertEqual(edit.minimumWidth(), 180)
        self.assertEqual(edit.placeholderText(), "Filter")


class SliderTests(unittest.TestCase):
    def test_slider_gets_a_helper_and_paints_in_both_modes(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QSlider

        from ui.toolkit.lively import LivelyEffects, _SliderMorph

        LivelyEffects.install(_app)
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(0, 10)
        slider.setValue(4)
        slider.resize(240, 30)
        slider.show()
        _app.processEvents()
        self.addCleanup(slider.deleteLater)
        self.assertIsNotNone(slider.findChild(_SliderMorph))
        for lively in (False, True):
            motion.set_lively(lively)
            self.assertFalse(slider.grab().isNull())
        motion.set_lively(False)


class CardEntranceTests(unittest.TestCase):
    def test_entrance_with_delay_starts_hidden_then_settles(self):
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QWidget

        from ui.toolkit.lively import _Slide, play_entrance

        parent = QWidget()
        child = QWidget(parent)
        parent.show()
        self.addCleanup(parent.deleteLater)
        motion.set_lively(False)
        play_entrance(child, delay_ms=20)
        self.assertIsNone(child.graphicsEffect())
        motion.set_lively(True)
        self.addCleanup(motion.set_lively, False)
        play_entrance(child, delay_ms=20)
        self.assertIsInstance(child.graphicsEffect(), _Slide)
        self.assertEqual(child.graphicsEffect().value, 0.0)
        for _ in range(200):
            _app.processEvents()
            QTest.qWait(10)
            if child.graphicsEffect() is None:
                break
        self.assertIsNone(child.graphicsEffect())


class SpeedGraphTests(unittest.TestCase):
    def test_graph_paints_smoothly_and_plainly(self):
        from ui.queue_view.progress_graphs import SpeedGraph

        graph = SpeedGraph()
        graph.resize(300, 80)
        graph.show()
        self.addCleanup(graph.deleteLater)
        graph.set_data([1, 5, 3, 9, 4, 6])
        for lively in (False, True):
            motion.set_lively(lively)
            graph.set_data([1, 5, 3, 9, 4, 6, 7])
            self.assertFalse(graph.grab().isNull())
        motion.set_lively(False)


class PlaygroundControlTests(unittest.TestCase):
    def test_stepper_rating_and_range(self):
        from ui.toolkit.kit import RangeSlider, StarRating, Stepper

        stepper, stars, rng = Stepper(0, 5, 2), StarRating(1), RangeSlider(0, 24, 6, 18)
        seen = []
        stepper.valueChanged.connect(seen.append)
        for w in (stepper, stars, rng):
            w.resize(w.sizeHint().expandedTo(w.minimumSize()))
            self.addCleanup(w.deleteLater)
        for lively in (False, True):
            motion.set_lively(lively)
            stepper.setValue(stepper.value() + 1)
            stars.setValue(3)
            stars.setValue(0)
            rng.setRange(4, 20)
            for w in (stepper, stars, rng):
                self.assertFalse(w.grab().isNull())
        motion.set_lively(False)
        stepper.setValue(99)
        self.assertEqual(stepper.value(), 5)
        self.assertEqual(seen[0], 3)
        rng.setRange(30, 10)
        self.assertEqual(rng.range(), (24, 24))


class BouncinessTests(unittest.TestCase):
    def test_bounciness_changes_damping_and_is_validated(self):
        from core.base import validate_settings

        self.assertEqual(validate_settings({})["lively_bounce"], 50)
        self.assertEqual(validate_settings({"lively_bounce": 400})["lively_bounce"], 50)
        self.assertEqual(validate_settings({"lively_bounce": 80})["lively_bounce"], 80)

        motion.set_bounce(50)
        self.assertAlmostEqual(motion.bounce_damping(), 22.0)
        motion.set_bounce(100)
        firm = motion.bounce_damping()
        motion.set_bounce(0)
        self.assertGreater(motion.bounce_damping(), firm)
        motion.set_bounce(500)
        self.assertEqual(motion.bounce_damping(), firm)
        motion.set_bounce(50)


class SwarmViewTests(unittest.TestCase):
    def test_swarm_draws_and_reports_clicks(self):
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest

        from ui.pages.swarm_view import SwarmView

        view = SwarmView()
        view.resize(400, 200)
        view.show()
        self.addCleanup(view.deleteLater)
        peers = [{"address": f"10.0.0.{i}", "down_rate": 1000 * i, "progress": 100 if i == 2 else 40} for i in range(5)]
        for lively in (False, True):
            motion.set_lively(lively)
            view.set_peers(peers)
            self.assertFalse(view.grab().isNull())
        self.assertTrue(view._timer.isActive())
        motion.set_lively(False)
        view.set_peers(peers)
        self.assertFalse(view._timer.isActive())
        got = []
        view.peerClicked.connect(got.append)
        _c, _r, spots = view._layout()
        QTest.mouseClick(view, Qt.MouseButton.LeftButton, pos=QPoint(round(spots[3].x()), round(spots[3].y())))
        self.assertEqual(got, [3])


class ExtrasTests(unittest.TestCase):
    def test_confetti_only_with_lively_and_stops(self):
        from PySide6.QtWidgets import QWidget

        from ui.toolkit.lively_extras import ConfettiOverlay

        host = QWidget()
        host.resize(400, 300)
        host.show()
        self.addCleanup(host.deleteLater)
        confetti = ConfettiOverlay(host)
        motion.set_lively(False)
        confetti.burst()
        self.assertFalse(confetti.active())
        motion.set_lively(True)
        self.addCleanup(motion.set_lively, False)
        confetti.burst()
        self.assertTrue(confetti.active())
        self.assertFalse(confetti.grab().isNull())
        motion.set_lively(False)
        confetti._tick()
        self.assertFalse(confetti.active())
        self.assertTrue(confetti.isHidden())

    def test_glow_timer_follows_lively_and_visibility(self):
        from PySide6.QtWidgets import QWidget

        from ui.toolkit.lively_extras import DriftGlow

        host = QWidget()
        host.resize(200, 120)
        glow = DriftGlow(host)
        motion.set_lively(True)
        self.addCleanup(motion.set_lively, False)
        glow.sync()
        self.assertFalse(glow._timer.isActive())  # hidden window: nothing runs
        host.show()
        self.addCleanup(host.deleteLater)
        glow.sync()
        self.assertTrue(glow._timer.isActive())
        motion.set_lively(False)
        self.assertFalse(glow._timer.isActive())

    def test_skeleton_and_badge_paint(self):
        from PySide6.QtWidgets import QWidget

        from ui.toolkit.lively_extras import BusyBadge, SkeletonShimmer

        host = QWidget()
        host.resize(400, 200)
        host.show()
        self.addCleanup(host.deleteLater)
        skeleton = SkeletonShimmer(3, host)
        skeleton.resize(300, 70)
        skeleton.show()
        badge = BusyBadge(host)
        for lively in (False, True):
            motion.set_lively(lively)
            self.assertFalse(skeleton.grab().isNull())
            badge.show_busy("Checking for updates...")
            self.assertFalse(badge.grab().isNull())
            self.assertTrue(badge.isVisible())
        badge.hide_busy()
        self.assertFalse(badge.isVisible())
        motion.set_lively(False)


class V6LookTests(unittest.TestCase):
    def test_stat_tiles_show_the_numbers(self):
        from ui.queue_view.stat_tiles import StatTiles

        tiles = StatTiles()
        tiles.resize(600, 84)
        self.addCleanup(tiles.deleteLater)
        for lively in (False, True):
            motion.set_lively(lively)
            tiles.set_values(3, 2_500_000, 12)
            self.assertFalse(tiles.grab().isNull())
        self.assertIn("3 active", tiles.accessibleDescription())
        motion.set_lively(False)

    def test_card_shows_percent_and_status_tile(self):
        from ui.queue_view.lists_queue_cards import QueueItemCard

        card = QueueItemCard("a")
        card.update_from_item({"status": "Downloading", "title": "t", "percentage": 42})
        self.addCleanup(card.deleteLater)
        self.assertEqual(card.pct_label.text(), "42%")
        self.assertFalse(card.pct_label.isHidden())
        card.update_from_item({"status": "Done", "title": "t"})
        self.assertTrue(card.pct_label.isHidden())
        self.assertTrue(card._blob.isVisibleTo(card))  # no thumbnail: the blob tile stands in


class KindBlobTests(unittest.TestCase):
    def test_plain_file_card_shows_the_kind_in_the_blob_and_a_real_thumbnail_hides_it(self):
        from PySide6.QtGui import QColor, QPixmap

        from ui.queue_view.lists_queue_cards import QueueItemCard

        card = QueueItemCard("a")
        self.addCleanup(card.deleteLater)
        card.update_from_item({"status": "Downloading", "title": "distro.iso"})
        card.set_kind_icon("disc")
        self.assertEqual(card._blob._kind, "disc")
        self.assertTrue(card.has_thumbnail)
        card.grab()  # paints without errors
        pm = QPixmap(40, 30)
        pm.fill(QColor("#336699"))
        card._has_thumbnail = False
        card.set_thumbnail(pm)
        self.assertTrue(card._blob.isHidden())

    def test_blob_only_animates_while_lively_and_active(self):
        from PySide6.QtGui import QColor

        from ui.toolkit.kind_blob import KindBlob

        blob = KindBlob()
        self.addCleanup(blob.deleteLater)
        blob.resize(96, 54)
        blob.show()
        motion.set_lively(False)
        blob.set_look(QColor("#ff5c8a"), "disc", "download", True)
        self.assertFalse(blob.animating())
        motion.set_lively(True)
        self.addCleanup(motion.set_lively, False)
        blob.set_look(QColor("#ff5c8a"), "disc", "download", True)
        self.assertTrue(blob.animating())
        blob.set_look(QColor("#ff5c8a"), "disc", "download", False)
        self.assertFalse(blob.animating())


class ActiveButtonLookTests(unittest.TestCase):
    def test_a_checked_toggle_button_is_filled_with_the_accent(self):
        from PySide6.QtWidgets import QToolButton

        from ui.toolkit.theme import build_stylesheet

        qss = build_stylesheet("dark")
        self.assertIn("QToolButton:checked:enabled", qss)
        button = QToolButton()
        button.setCheckable(True)
        self.assertTrue(button.isCheckable())


class StateChipTests(unittest.TestCase):
    def test_limit_and_proxy_chips_are_styled(self):
        from ui.toolkit.theme import build_stylesheet

        qss = build_stylesheet("dark")
        self.assertIn('QToolButton[limitActive="true"]', qss)
        self.assertIn('QLabel[stateChip="on"]', qss)


class BouncinessStoredTests(unittest.TestCase):
    def test_manager_returns_the_number_not_a_bool(self):
        from PySide6.QtWidgets import QWidget

        from ui.toolkit.appearance import AppearanceManager

        window = QWidget()
        window.settings = {}
        window.dark_mode = True
        self.addCleanup(window.deleteLater)
        manager = AppearanceManager(window)
        self.assertEqual(manager.get("lively_bounce"), 50)
        manager.set("lively_bounce", 80)
        self.assertEqual(manager.get("lively_bounce"), 80)
        manager.set("lively_bounce", 400)
        self.assertEqual(manager.get("lively_bounce"), 100)
        manager.set("lively_bounce", "junk")
        self.assertEqual(manager.get("lively_bounce"), 50)


class UpdateBannerTests(unittest.TestCase):
    def test_banner_offers_and_signals(self):
        from ui.window.update_banner import UpdateBanner

        banner = UpdateBanner()
        self.addCleanup(banner.deleteLater)
        self.assertTrue(banner.isHidden())
        got = []
        banner.updateNow.connect(lambda: got.append("go"))
        banner.whatsNew.connect(lambda: got.append("notes"))
        banner.offer("1.2.3", True)
        self.assertFalse(banner.isHidden())
        self.assertIn("1.2.3", banner.label.text())
        banner.install_btn.click()
        banner.notes_btn.click()
        self.assertEqual(got, ["go", "notes"])
        banner.offer("1.2.3", False)
        self.assertTrue(banner.install_btn.isHidden())
        banner.close_btn.click()
        self.assertTrue(banner.isHidden())


class PageSlideTests(unittest.TestCase):
    def test_pages_slide_in_the_direction_of_travel(self):
        from PySide6.QtWidgets import QLabel

        from ui.toolkit import surfaces

        stack = surfaces.FadeStack()
        for text in ("one", "two", "three"):
            stack.addWidget(QLabel(text))
        stack.resize(300, 100)
        stack.show()
        self.addCleanup(stack.deleteLater)
        _app.processEvents()
        stack.setCurrentIndex(2)
        veil = stack.findChildren(surfaces._Veil)[0]
        self.assertEqual(veil._direction, 1)
        veil.set_progress(0.5)
        self.assertFalse(veil.grab().isNull())
        stack._finish()
        stack.setCurrentIndex(0)
        self.assertEqual(stack.findChildren(surfaces._Veil)[-1]._direction, -1)
        stack._finish()


class SupportedSitesLoaderTests(unittest.TestCase):
    def test_loader_shows_until_the_list_arrives(self):
        from unittest import mock

        from ui.dialogs.dialogs_deps_sites import SupportedSitesDialog

        with mock.patch.object(SupportedSitesDialog, "_load_extractors_async"):
            dlg = SupportedSitesDialog()
        self.addCleanup(dlg.deleteLater)
        dlg.show()
        self.assertTrue(dlg.skeleton.isVisible())
        self.assertTrue(dlg.busy_spinner.isVisible())
        self.assertFalse(dlg.list_widget.isVisible())
        dlg._on_extractors_loaded([])
        self.assertTrue(dlg.skeleton.isHidden())
        self.assertTrue(dlg.busy_spinner.isHidden())
        self.assertTrue(dlg.list_widget.isVisible())


class BrokenListenerTests(unittest.TestCase):
    def test_a_failing_listener_does_not_stop_the_setting_from_applying(self):
        class Broken:
            def fire(self):
                raise ValueError("boom")

        broken = Broken()
        motion.on_lively_changed(broken.fire)
        self.addCleanup(motion.set_lively, False)
        motion.set_lively(False)
        motion.set_lively(True)  # must not raise
        before = os.environ.get("MD_REDUCED_MOTION")
        self.addCleanup(
            os.environ.pop if before is None else os.environ.__setitem__,
            *(("MD_REDUCED_MOTION",) if before is None else ("MD_REDUCED_MOTION", before)),
        )
        self.addCleanup(motion.reset_cache)
        os.environ["MD_REDUCED_MOTION"] = "0"
        motion.reset_cache()
        self.assertTrue(motion.lively())


class SwatchChipTests(unittest.TestCase):
    def test_appearance_colour_choices_are_swatches_not_names(self):
        from ui.toolkit.kit import ChipGroup
        from ui.toolkit.kit_widgets import SwatchChip

        group = ChipGroup(exclusive=True)
        self.addCleanup(group.deleteLater)
        group.addChip("#7C4DFF", "Violet", swatch="#7C4DFF")
        group.resize(300, 60)
        group.show()
        chip = group.chip("#7C4DFF")
        self.assertIsInstance(chip, SwatchChip)
        self.assertEqual(chip.toolTip(), "Violet")
        self.assertEqual(chip.accessibleName(), "Violet")
        group.setValue("#7C4DFF")
        self.assertTrue(chip.isChecked())
        chip.grab()


class PrototypeControlTests(unittest.TestCase):
    def test_plain_tool_buttons_get_the_pill_but_menu_buttons_do_not(self):
        from PySide6.QtWidgets import QMenu, QToolButton

        from ui.toolkit.lively import LivelyEffects, _Morph

        LivelyEffects.install(QApplication.instance())
        plain = QToolButton()
        plain.setText("Details")
        plain.setCheckable(True)
        menu_button = QToolButton()
        menu_button.setText("More")
        menu_button.setMenu(QMenu(menu_button))
        for button in (plain, menu_button):
            self.addCleanup(button.deleteLater)
            button.show()
        self.assertIsNotNone(plain.findChild(_Morph))
        self.assertIsNone(menu_button.findChild(_Morph))
        plain.grab()  # painted by the pill, without errors
        plain.setChecked(True)
        plain.grab()

    def test_switch_is_the_prototype_size_and_paints_both_states(self):
        from ui.toolkit.kit_widgets import Switch

        switch = Switch(False)
        self.addCleanup(switch.deleteLater)
        self.assertEqual((switch.sizeHint().width(), switch.sizeHint().height()), (62, 34))
        switch.show()
        switch.grab()
        switch.setChecked(True)
        switch.grab()


class ButtonFocusAndShapeTests(unittest.TestCase):
    def test_a_click_does_not_leave_a_push_button_focused(self):
        from PySide6.QtWidgets import QPushButton

        from ui.toolkit.lively import LivelyEffects

        LivelyEffects.install(QApplication.instance())
        button = QPushButton("Pause all")
        self.addCleanup(button.deleteLater)
        button.show()
        self.assertEqual(button.focusPolicy(), Qt.FocusPolicy.TabFocus)

    def test_push_and_tool_buttons_are_the_same_height(self):
        from PySide6.QtWidgets import QPushButton, QToolButton

        push, tool = QPushButton("Details"), QToolButton()
        tool.setText("Details")
        for b in (push, tool):
            self.addCleanup(b.deleteLater)
            b.ensurePolished()
        # macOS lays text out a little differently (its font metrics), so allow a few pixels there
        allowed = 4 if sys.platform == "darwin" else 1
        self.assertLessEqual(abs(push.sizeHint().height() - tool.sizeHint().height()), allowed)


class SharedSpringClockTests(unittest.TestCase):
    def setUp(self):
        before = os.environ.get("MD_REDUCED_MOTION")
        self.addCleanup(
            lambda: (
                os.environ.update(MD_REDUCED_MOTION="0")
                if before is None
                else os.environ.update(MD_REDUCED_MOTION=before),
                motion.reset_cache(),
            )
        )
        os.environ["MD_REDUCED_MOTION"] = "0"
        motion.reset_cache()

    def test_many_moving_springs_share_one_timer(self):
        from PySide6.QtCore import QObject

        owner = QObject()
        self.addCleanup(owner.deleteLater)
        clock = motion._SpringClock.get()
        already = len(clock._springs)
        springs = [motion.Spring(owner, 0.0, always=True) for _ in range(50)]
        for spring in springs:
            spring.to(1.0)
        self.assertTrue(all(spring.running for spring in springs))
        self.assertEqual(len(clock._springs) - already, len(springs))
        self.assertTrue(motion._SpringClock.get()._timer.isActive())
        for spring in springs:
            spring.jump(1.0)
        self.assertEqual(len(clock._springs), already)

    def test_a_spring_redrawing_a_deleted_widget_stops_quietly(self):
        import shiboken6
        from PySide6.QtWidgets import QPushButton

        button = QPushButton("x")
        spring = motion.Spring(None, 0.0, button.update, always=True)
        spring.to(1.0)
        shiboken6.delete(button)
        motion._SpringClock.get()._tick()  # must not raise
        self.assertFalse(spring.running)
