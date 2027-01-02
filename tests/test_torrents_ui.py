"""Torrents page, dialogs and main-window wiring (offscreen)."""

import os
import shutil
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path
from unittest.mock import patch

import _testkit  # noqa: F401
from core.downloads import torrent as T
from torrent_support import RSS_SAMPLE, LOCAL_torrent_api  # noqa: F401
from ui.window.services import WindowServices

_testkit.install_quiet_qt_handler()


from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QMessageBox, QSplitter  # noqa: E402

from ui.pages import torrents as ui  # noqa: E402
from ui.toolkit import kit  # noqa: E402


def dispose(test, widget):
    """Close and delete a top-level widget when the test ends, so none are left for interpreter shutdown to destroy."""

    def _go():
        widget.close()
        widget.deleteLater()
        QApplication.sendPostedEvents(None, 0)
        QApplication.processEvents()

    test.addCleanup(_go)
    return widget


def _setup_torrents_ui():
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(kit.build_stylesheet("light"))
    kit.set_theme("light")


class SettingsDialogTests(unittest.TestCase):
    def test_every_setting_has_a_label_and_a_tab(self):
        keys = {row[0] for row in T.SETTINGS_TABLE}
        self.assertEqual(keys, set(ui.SETTING_UI), "settings table and dialog labels are out of step")
        for key, (tab, label, _tip, _suffix) in ui.SETTING_UI.items():
            self.assertIn(tab, ui.TAB_ORDER, key)
            self.assertTrue(label, key)

    def test_unchanged_dialog_returns_the_same_settings(self):
        initial = T.normalize_settings(
            {
                "save_path": "C:/dl",
                "download_limit": 250,
                "encryption": "require",
                "extra_trackers": "udp://a/announce\nudp://b/announce",
                "proxy_type": "socks5",
                "ratio_limit": 1.5,
                "alt_speed_days": "weekdays",
                "alt_speed_start": "08:00",
            }
        )
        dlg = dispose(self, ui.TorrentSettingsDialog(initial))
        self.assertEqual(dlg.values(), initial)

    def test_edits_come_back_clamped_and_restore_defaults_keeps_the_save_folder(self):
        dlg = dispose(self, ui.TorrentSettingsDialog({"save_path": "D:/keep"}))
        dlg._widgets["listen_port"].setValue(7000)
        dlg._widgets["dht"].setChecked(False)
        dlg._widgets["encryption"].setCurrentIndex(dlg._widgets["encryption"].findData("disable"))
        values = dlg.values()
        self.assertEqual((values["listen_port"], values["dht"], values["encryption"]), (7000, False, "disable"))
        dlg._restore_defaults()
        values = dlg.values()
        self.assertEqual((values["listen_port"], values["dht"], values["save_path"]), (6881, True, "D:/keep"))

    def test_every_control_has_an_accessible_name(self):
        dlg = dispose(self, ui.TorrentSettingsDialog({}))
        self.assertEqual([k for k, w in dlg._widgets.items() if not w.accessibleName()], [])


class PageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        src = self.tmp / "share"
        src.mkdir()
        (src / "one.bin").write_bytes(os.urandom(300_000))
        (src / "two.bin").write_bytes(os.urandom(100_000))
        self.torrent = self.tmp / "t.torrent"
        self.info = T.create_torrent(str(src), str(self.torrent))
        self.hub = T.TorrentHub(self.tmp / "eng", {**LOCAL_torrent_api, "save_path": str(self.tmp / "dl")})
        self.page = ui.TorrentsPage(self.hub, lambda: str(self.tmp / "dl"))
        self.page.show()
        self.addCleanup(self.hub.shutdown)
        self.addCleanup(self.page.timer.stop)
        dispose(self, self.page)
        warn = patch.object(QMessageBox, "warning", return_value=QMessageBox.Ok)
        warn.start()
        self.addCleanup(warn.stop)

    def add(self, **kw):
        ids = self.page.add_sources([str(self.torrent)], paused=True, **kw)
        self.assertEqual(ids, [self.info["info_hash"]])
        return ids[0]

    def select(self, row=0):
        self.page.table.selectRow(row)
        QApplication.processEvents()

    def test_the_details_divider_resizes_smoothly_and_the_details_close_when_pulled_too_low(self):
        self.page.resize(1000, 700)
        self.page.show()
        QApplication.processEvents()
        split = self.page.findChild(QSplitter, "torrentSplit")
        self.assertFalse(split.isCollapsible(0))  # the list never collapses
        for position in (100, 200, 250):
            split.moveSplitter(position, 1)
            top, bottom = split.sizes()
            self.assertGreaterEqual(top, 100)
            self.assertGreaterEqual(bottom, 100)
        split.moveSplitter(250, 1)
        self.assertAlmostEqual(split.sizes()[0], 250, delta=2)
        split.moveSplitter(690, 1)  # dragged to the bottom edge
        self.assertEqual(split.sizes()[1], 0)
        self.assertGreaterEqual(split.sizes()[0], 100)
        split.moveSplitter(300, 1)  # and back up
        self.assertGreater(split.sizes()[1], 100)

    def test_filter_chips_drive_the_filter_and_follow_it(self):
        self.add(label="docs")
        self.page.filter_chips.setValue("Seeding")
        self.assertEqual(self.page.filter_combo.currentData(), "Seeding")
        self.assertTrue(self.page.table.isRowHidden(0))
        self.page.filter_combo.setCurrentIndex(self.page.filter_combo.findData("Paused"))
        self.assertEqual(self.page.filter_chips.value(), "Paused")
        self.assertFalse(self.page.table.isRowHidden(0))

    def test_added_torrent_shows_in_the_list_and_filters(self):
        self.add(label="docs")
        self.assertEqual(self.page.table.rowCount(), 1)
        self.assertEqual(self.page.table.item(0, 11).text(), "docs")
        self.assertEqual(self.page.table.item(0, 4).text(), "Paused")
        self.page.filter_combo.setCurrentIndex(self.page.filter_combo.findData("Seeding"))
        self.assertTrue(self.page.table.isRowHidden(0))
        self.page.filter_combo.setCurrentIndex(self.page.filter_combo.findData("Paused"))
        self.assertFalse(self.page.table.isRowHidden(0))
        self.page.search_edit.setText("nomatch")
        self.assertTrue(self.page.table.isRowHidden(0))
        self.page.search_edit.setText("")
        self.assertFalse(self.page.table.isRowHidden(0))

    def test_choosing_files_for_a_magnet_applies_the_choice_and_starts_it(self):
        ident = self.add()
        engine = self.page.engine()
        engine._meta[ident]["await_files"] = True  # what add(choose_files=True) leaves once the list arrived
        engine._meta[ident]["start_paused"] = False
        shown = {}

        def fake_exec(dialog):
            shown["files"] = sorted(dialog._leaves)
            two = next(i for i, leaf in dialog._leaves.items() if leaf.text(0) == "two.bin")
            dialog._leaves[two].setCheckState(0, Qt.Unchecked)
            return QDialog.Accepted

        with patch.object(ui.ChooseFilesDialog, "exec", fake_exec):
            self.page.refresh()
            QApplication.processEvents()
        self.assertEqual(len(shown["files"]), 2)
        files = {f["path"].replace("\\", "/").split("/")[-1]: f for f in engine.detail(ident)["files"]}
        self.assertEqual(files["two.bin"]["priority_name"], "skip")
        self.assertEqual(files["one.bin"]["priority_name"], "normal")
        self.assertNotIn("await_files", engine._meta[ident])
        self.assertFalse(next(t for t in engine.torrents() if t["id"] == ident)["awaiting_files"])

    def test_cancelling_the_file_choice_removes_the_torrent(self):
        ident = self.add()
        engine = self.page.engine()
        engine._meta[ident]["await_files"] = True

        def remove_it(dialog):  # Esc only defers; the explicit remove button removes
            dialog.remove_requested = True
            return QDialog.Rejected

        with patch.object(ui.ChooseFilesDialog, "exec", remove_it):
            self.page.refresh()
            QApplication.processEvents()
        self.assertEqual(engine.ids(), [])

    def test_escaping_the_file_choice_keeps_the_torrent_for_later(self):
        ident = self.add()
        engine = self.page.engine()
        engine._meta[ident]["await_files"] = True
        with patch.object(ui.ChooseFilesDialog, "exec", lambda dialog: QDialog.Rejected):
            self.page.refresh()
            QApplication.processEvents()
        self.assertEqual(engine.ids(), [ident])

    def test_the_choose_files_dialog_needs_at_least_one_file(self):
        files = [{"index": 0, "path": "a/x.bin", "size": 10}, {"index": 1, "path": "a/y.bin", "size": 20}]
        dlg = dispose(self, ui.ChooseFilesDialog("t", files))
        self.assertTrue(dlg.buttons.button(QDialogButtonBox.Ok).isEnabled())
        dlg.set_all(False)
        self.assertFalse(dlg.buttons.button(QDialogButtonBox.Ok).isEnabled())
        self.assertEqual(dlg.priorities(), {0: 0, 1: 0})
        dlg._leaves[1].setCheckState(0, Qt.Checked)
        self.assertEqual(dlg.priorities(), {0: 0, 1: 4})

    def test_choose_files_menu_changes_an_existing_torrent(self):
        ident = self.add()
        self.select()
        seen = {}

        def fake_exec(dialog):
            seen["checked"] = sorted(i for i, leaf in dialog._leaves.items() if leaf.checkState(0) == Qt.Checked)
            seen["folder_size"] = dialog.tree.topLevelItem(0).text(1)
            two = next(i for i, leaf in dialog._leaves.items() if leaf.text(0) == "two.bin")
            dialog._leaves[two].setCheckState(0, Qt.Unchecked)
            return QDialog.Accepted

        with patch.object(ui.ChooseFilesDialog, "exec", fake_exec):
            self.page._choose_files()
        self.assertEqual(len(seen["checked"]), 2)
        self.assertEqual(seen["folder_size"], "390.6 KB")  # the folder row adds up its files
        files = {f["path"].replace("\\", "/").split("/")[-1]: f for f in self.page.engine().detail(ident)["files"]}
        self.assertEqual(files["two.bin"]["priority_name"], "skip")

    def test_add_dialog_remembers_its_ticks(self):
        from PySide6.QtCore import QSettings

        QSettings.setPath(QSettings.NativeFormat, QSettings.UserScope, str(self.tmp / "prefs"))
        QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(self.tmp / "prefs"))
        first = dispose(self, ui.AddTorrentDialog(str(self.tmp)))
        first.sequential_check.setChecked(True)
        first.choose_check.setChecked(False)
        first.accept()
        second = dispose(self, ui.AddTorrentDialog(str(self.tmp)))
        self.assertTrue(second.sequential_check.isChecked())
        self.assertFalse(second.choose_check.isChecked())
        self.assertFalse(second.paused_check.isChecked())

    def test_chooser_filter_narrows_select_all_and_skip_patterns_start_unticked(self):
        files = [
            {"index": 0, "path": "G/Data/English.pak", "size": 10},
            {"index": 1, "path": "G/Data/French.pak", "size": 20},
            {"index": 2, "path": "G/setup.exe", "size": 5},
        ]
        dlg = dispose(self, ui.ChooseFilesDialog("g", files, skip_patterns="*.exe"))
        self.assertEqual(dlg.priorities(), {0: 4, 1: 4, 2: 0})
        dlg.set_all(False)
        dlg.filter_edit.setText("english")
        self.assertTrue(dlg._leaves[1].isHidden())
        dlg.set_all(True)
        self.assertEqual(dlg.priorities(), {0: 4, 1: 0, 2: 0})
        dlg.filter_edit.setText("")
        self.assertFalse(dlg._leaves[1].isHidden())

    def test_add_dialog_uses_the_label_folder_only_when_the_folder_was_left_alone(self):
        dlg = dispose(self, ui.AddTorrentDialog("C:/dl", None, None, "Games = D:/Games"))
        dlg.label_edit.setText("games")
        self.assertEqual(dlg.options()["folder"], "D:/Games")
        dlg.folder_edit.setText("E:/mine")
        self.assertEqual(dlg.options()["folder"], "E:/mine")

    def test_watch_check_adds_a_watched_file_then_renames_it_and_respects_the_switch(self):
        watch = self.tmp / "watch"
        watch.mkdir()
        shutil.copy(self.torrent, watch / "w.torrent")
        os.utime(watch / "w.torrent", (1_000_000, 1_000_000))
        self.hub.update_settings({**self.hub.settings(), "watch_enabled": True, "watch_folder": str(watch)})
        self.hub.update_settings({**self.hub.settings(), "intake_enabled": False})
        self.page.watch_check()
        self.assertTrue((watch / "w.torrent").exists())  # intake switched off: nothing is touched
        self.hub.update_settings({**self.hub.settings(), "intake_enabled": True})
        self.page.watch_check()
        QApplication.processEvents()
        self.assertTrue((watch / "w.torrent.added").exists())
        self.assertIn(self.info["info_hash"], self.page.engine().ids())

    def test_rss_check_adds_new_matching_torrents_from_a_background_thread(self):
        from core.net import rss

        path = self.tmp / "rss.json"
        rss.save_feeds(
            [
                {
                    "id": "f1",
                    "url": "https://f.example/rss",
                    "name": "Shows",
                    "label": "tv",
                    "include": "1080p",
                    "add_existing": True,
                }
            ],
            path,
        )
        added = []
        self.page.add_sources_later = lambda links, **kw: (
            added.append((links, {k: v for k, v in kw.items() if k != "done"})) or True
        )
        self.page.rss_check(True, fetch=lambda url: RSS_SAMPLE, path=path)
        deadline = time.time() + 10
        while self.page._rss_busy and time.time() < deadline:
            QApplication.processEvents()
            time.sleep(0.02)
        self.assertEqual(added, [(["https://x.example/a.torrent"], {"label": "tv", "folder": ""})])
        self.assertTrue(rss.load_feeds(path)[0]["seen"])  # remembered, so it is not added again

    def test_rss_dialog_adds_edits_and_removes_feeds(self):
        from core.net import rss

        path = self.tmp / "dialog.json"
        dlg = dispose(self, ui.RssDialog(None, None, path))

        def accept_with(values):
            def fake_exec(editor):
                editor.url_edit.setText(values["url"])
                editor.name_edit.setText(values["name"])
                return QDialog.Accepted

            return patch.object(ui.FeedEditDialog, "exec", fake_exec)

        with accept_with({"url": "https://a.example/rss", "name": "A"}):
            dlg.add_feed()
        self.assertEqual([f["name"] for f in rss.load_feeds(path)], ["A"])
        dlg.table.selectRow(0)
        with accept_with({"url": "https://b.example/rss", "name": "B"}):
            dlg.edit_feed()
        self.assertEqual([f["url"] for f in rss.load_feeds(path)], ["https://b.example/rss"])
        dlg.remove_feed()
        self.assertEqual(rss.load_feeds(path), [])

    def test_finished_torrents_are_counted_in_the_statistics(self):
        calls = []
        self.page.record_stats = lambda *args: calls.append(args)
        ident = self.add()
        self.page.engine()._event("finished", ident, "x")
        self.page.refresh()
        self.assertEqual(len(calls), 1)
        success, size, seconds, site, fmt = calls[0]
        self.assertTrue(success)
        self.assertGreater(size, 0)
        self.assertEqual((site, fmt), ("BitTorrent", "Torrent"))

    def test_finished_torrents_go_to_history_and_buttons_follow_the_state(self):
        entries = []
        self.page.history_entry.connect(entries.append)
        ident = self.add()
        self.select()
        self.page.engine()._event("finished", ident, "x")
        self.page.refresh()
        self.assertEqual(len(entries), 1)
        self.assertEqual(
            (entries[0]["status"], entries[0]["format"], entries[0]["website"]), ("Completed", "Torrent", "BitTorrent")
        )
        flags = self.page._action_flags
        fake = lambda **kw: dict({"id": "a", "paused": False, "is_finished": True, "state": "Seeding"}, **kw)  # noqa: E731
        self.page._row_info = {
            "a": fake(),
            "b": fake(id="b", paused=True, state="Completed"),
            "c": fake(id="c", is_finished=False, state="Downloading"),
        }
        self.assertEqual(
            flags(["b"]),
            {"resume": True, "pause": False, "stopseed": False, "force": True, "retry": False, "finished": True},
        )  # stopped: only Resume
        self.assertEqual(
            flags(["a"]),
            {"resume": False, "pause": True, "stopseed": True, "force": False, "retry": False, "finished": True},
        )  # seeding
        self.assertEqual(
            flags(["c"]),
            {"resume": False, "pause": True, "stopseed": False, "force": False, "retry": False, "finished": False},
        )  # downloading

    def test_status_counts_completed_and_retry_and_backfill_work(self):
        ident = self.add()
        self.select()
        self.page.refresh()
        self.page._row_info[ident]["state"] = "Completed"
        self.page._refresh_status(self.page.engine())
        self.assertIn("1 completed", self.page.status_label.text())
        entries, shown = [], []
        self.page.history_entry.connect(entries.append)
        self.page.show_in_history.connect(shown.append)
        self.page._row_info[ident].update(is_finished=True)
        self.page._add_selected_to_history()
        self.page._show_in_history()
        self.assertEqual(len(entries), 1)
        self.assertEqual(shown, [self.page._row_info[ident]["name"]])
        self.page._row_info[ident].update(state="Error")
        self.assertTrue(self.page._action_flags([ident])["retry"])
        self.page._retry()  # must not raise on a paused torrent
        self.assertFalse(next(x for x in self.hub.engine().torrents() if x["id"] == ident)["paused"])

    def test_filling_the_detail_tables_twice_makes_no_qt_warnings(self):
        from PySide6.QtCore import qInstallMessageHandler

        seen = []
        qInstallMessageHandler(lambda mode, ctx, msg: seen.append(msg))
        try:
            tr = [{"url": "udp://t", "tier": 0, "status": "ok", "seeds": 1, "peers": 2, "message": ""}]
            pe = [
                {
                    "address": "1.2.3.4",
                    "client": "c",
                    "progress": 50,
                    "down_rate": 0,
                    "up_rate": 0,
                    "connection": "",
                    "flags": "",
                    "country": "",
                }
            ]
            for _ in range(2):
                self.page._fill_trackers(tr)
                self.page._fill_peers(pe)
        finally:
            qInstallMessageHandler(None)
        self.assertEqual([m for m in seen if "already owned" in m], [])

    def test_toolbar_has_one_primary_action_and_a_more_menu(self):
        visible = [k for k, b in self.page.buttons.items() if not b.isHidden()]
        self.assertEqual(visible, ["add", "resume", "pause", "remove"])
        self.assertEqual(self.page.buttons["add"].property("variant"), "accent")
        self.assertLessEqual(len(visible) + 1, 5)  # plus the More button
        names = [a.text() for a in self.page.more_btn.menu().actions() if a.text()]
        for text in ("Force start", "Stop seeding", "Recheck", "Create...", "Alt speed", "RSS...", "Settings..."):
            self.assertIn(text, names)

    def test_empty_list_shows_the_first_run_state(self):
        self.page.refresh()
        self.assertFalse(self.page.empty_state.isHidden())
        self.assertTrue(self.page.split.isHidden())
        self.assertFalse(self.page.empty_state.action_button.isHidden())
        self.assertFalse(self.page.open_file_btn.isHidden())
        self.add()
        self.page.refresh()
        self.assertTrue(self.page.empty_state.isHidden())
        self.assertFalse(self.page.split.isHidden())

    def test_selection_buttons_are_disabled_until_something_is_selected(self):
        self.add()
        self.page.refresh()
        self.page.table.clearSelection()
        self.page._update_actions()
        for key in ("resume", "pause", "force", "remove"):
            self.assertFalse(self.page.buttons[key].isEnabled(), key)
        self.select()
        self.assertTrue(self.page.buttons["remove"].isEnabled())

    def test_alt_speed_menu_entry_follows_the_button(self):
        self.page.buttons["alt"].setChecked(True)
        self.assertTrue(self.page.more_actions["alt"].isChecked())
        self.page.buttons["alt"].setChecked(False)
        self.assertFalse(self.page.more_actions["alt"].isChecked())

    def test_buttons_act_on_the_selected_torrent(self):
        ident = self.add()
        self.select()
        engine = self.hub.engine()
        row = lambda: next(t for t in engine.torrents() if t["id"] == ident)  # noqa: E731
        self.page.buttons["resume"].click()
        self.assertFalse(row()["paused"])
        self.page.buttons["pause"].click()
        self.assertTrue(row()["paused"])
        self.page.buttons["force"].click()
        self.assertTrue(row()["force_start"])
        self.page.buttons["recheck"].click()

    def test_general_tab_reads_cleanly(self):
        self.assertFalse(self.page.general_hint.isHidden())  # nothing selected yet
        self.assertTrue(self.page.general_body.isHidden())
        self.add()
        self.select()
        self.page._refresh_detail(force=True)
        self.assertTrue(self.page.general_hint.isHidden())
        g = self.page.general
        self.assertEqual(g["done"].text(), "0 B (0.0%)")  # not "Unknown"
        self.assertEqual(g["uploaded"].text(), "0 B")
        for key in ("comment", "error", "completed"):  # empty rows are hidden, not blank gaps
            caption, value = self.page._general_rows[key]
            self.assertTrue(caption.isHidden() and value.isHidden(), key)
        self.assertFalse(self.page._general_rows["added"][1].isHidden())
        self.assertEqual(self.page.general_progress.value(), 0)
        self.page.piece_bar.set_buckets([1.0, 0.5, 0.0])
        self.assertTrue(self.page.piece_bar.grab().toImage().pixelColor(2, 9).alpha() > 0)
        self.page.table.clearSelection()
        self.page._refresh_detail(force=True)
        self.assertTrue(self.page.general_body.isHidden())

    def test_details_fill_in_and_content_priorities_apply(self):
        ident = self.add()
        self.select()
        self.page._refresh_detail(force=True)
        self.assertEqual(self.page.general["hash"].text(), ident)
        self.assertEqual(self.page.files_tree.topLevelItemCount(), 2)
        self.page.files_tree.topLevelItem(1).setSelected(True)
        self.page.priority_combo.setCurrentIndex(self.page.priority_combo.findData("skip"))
        self.page._apply_priority()
        self.assertEqual(self.page.files_tree.topLevelItem(1).text(3), "skip")
        self.assertEqual(self.page.files_tree.topLevelItem(0).text(3), "normal")

    def test_options_tab_applies_limits_and_label(self):
        ident = self.add()
        self.select()
        self.page._refresh_detail(force=True)
        self.page.opt_down.setValue(120)
        self.page.opt_up.setValue(30)
        self.page.opt_label.setText("linux")
        self.page.opt_seq.setChecked(True)
        self.page.opt_ratio.setValue(2.0)
        self.page._apply_options()
        row = next(t for t in self.hub.engine().torrents() if t["id"] == ident)
        self.assertEqual(
            (row["download_limit"], row["upload_limit"], row["label"], row["sequential"], row["ratio_limit"]),
            (120 * 1024, 30 * 1024, "linux", True, 2.0),
        )

    def test_remove_asks_and_removes(self):
        self.add()
        self.select()
        with patch.object(QMessageBox, "exec", return_value=QMessageBox.Yes):
            self.page.remove_selected()
        self.assertEqual(self.page.table.rowCount(), 0)
        self.assertEqual(self.hub.engine().torrents(), [])

    def test_bad_source_is_reported_once_not_raised(self):
        self.assertEqual(self.page.add_sources(["magnet:?dn=bad", "nothing.torrent"]), [])

    def test_alt_speed_button_changes_the_limits(self):
        self.add()
        self.page.buttons["alt"].setChecked(True)
        self.page.buttons["alt"].click()  # click toggles checked back to False, then handler reads it
        self.page.buttons["alt"].setChecked(True)
        self.page._toggle_alt()
        self.assertTrue(self.hub.settings()["alt_speed_enabled"])
        self.assertTrue(self.hub.engine()._alt_active)

    def test_sorting_orders_numbers_as_numbers(self):
        a = ui._SortItem("10")
        b = ui._SortItem("9")
        a.setData(ui.SORT_ROLE, 10)
        b.setData(ui.SORT_ROLE, 9)
        self.assertTrue(b < a)

    def test_status_line_and_finish_signal(self):
        self.add()
        self.page.refresh()
        self.assertIn("DHT", self.page.status_label.text())

    def test_add_dialog_lists_files_and_returns_priorities(self):
        dlg = dispose(self, ui.AddTorrentDialog(str(self.tmp / "dl"), sources=[str(self.torrent)]))
        self.assertEqual(dlg.tree.topLevelItemCount(), 2)
        self.assertIsNone(dlg.file_priorities())  # everything wanted -> no list
        dlg.tree.topLevelItem(1).setCheckState(0, Qt.Unchecked)
        self.assertEqual(dlg.file_priorities(), [4, 0])
        dlg.sources_edit.setPlainText(str(self.torrent) + "\nmagnet:?xt=urn:btih:" + "a" * 40)
        dlg._refresh_timer.stop()
        dlg._refresh_files()  # the list refresh is debounced; run it now
        self.assertTrue(dlg.tree.isHidden())  # several sources: no per-file choice
        self.assertEqual(len(dlg.sources()), 2)
        dlg.sources_edit.setPlainText(str(self.torrent) + "\n" + str(self.torrent))
        self.assertEqual(len(dlg.sources()), 1)  # duplicates dropped

    def test_create_dialog_builds_a_torrent_and_can_seed_it(self):
        dlg = dispose(self, ui.CreateTorrentDialog())
        out = self.tmp / "made.torrent"
        got = []
        dlg.created.connect(lambda info, seed: got.append((info, seed)))
        dlg.path_edit.setText(str(self.tmp / "share"))
        dlg.version_combo.setCurrentIndex(dlg.version_combo.findData("v1"))
        with patch("ui.pages.torrents.QFileDialog.getSaveFileName", return_value=(str(out), "")):
            dlg._create()
            deadline = time.time() + 20
            while not got and time.time() < deadline:
                QApplication.processEvents()
                time.sleep(0.05)
        self.assertTrue(got, dlg.status.text())
        self.assertTrue(out.exists())
        self.page._on_created(got[0][0], True)
        self.assertEqual(len(self.hub.engine().torrents()), 1)


class MainWindowWiringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from ui import main

        kit.ButtonEffects.install(QApplication.instance())
        kit.install_menu_style(QApplication.instance())
        cls.tmp = Path(tempfile.mkdtemp())
        cls.hub = T.TorrentHub(cls.tmp / "eng", {**LOCAL_torrent_api, "save_path": str(cls.tmp / "dl")})
        cls.patchers = [
            patch("ui.queue_view.lists_history.save_history", return_value=True),
            patch("core.downloads.state_store.save_queue_state", return_value=True),
            patch("core.downloads.torrent.hub", return_value=cls.hub),
            patch.object(QMessageBox, "question", return_value=QMessageBox.Yes),
        ]
        for p in cls.patchers:
            p.start()
        cls.win = main.DownloaderWindow(services=WindowServices.quiet())

    @classmethod
    def tearDownClass(cls):
        cls.win._force_exit = True
        for p in cls.patchers:
            p.stop()
        cls.win.close()
        cls.hub.shutdown()
        shutil.rmtree(cls.tmp, True)

    def test_a_finished_torrent_is_added_to_history_only_once(self):
        history = self.win.history_widget
        before = len(history.history)
        self.addCleanup(lambda: setattr(history, "history", [e for e in history.history if e.get("title") != "Dup"]))
        entry = {"title": "Dup", "folder": "/x", "format": "Torrent", "status": "Completed", "website": "BitTorrent"}
        self.win._add_torrent_history(dict(entry))
        self.win._add_torrent_history(dict(entry))
        self.assertEqual(len(self.win.history_widget.history), before + 1)
        self.win._show_torrent_in_history("Dup")
        self.assertEqual(self.win.history_widget.search_edit.text(), "Dup")

    def test_torrents_has_its_own_page_in_the_rail(self):
        self.assertIn("torrents", self.win._nav_rows)
        self.win._show_page("torrents")
        self.assertIs(self.win.pages.currentWidget(), self.win.torrents_page)
        self.win._show_page("download")

    def test_pasted_magnet_links_offer_the_torrents_page_and_make_no_video_card(self):
        magnet = "magnet:?xt=urn:btih:" + "ab" * 20 + "&dn=Example"
        link = "https://x.test/files/a.torrent"
        self.win.url_text.setPlainText(magnet + "\n" + link)
        self.win._scan_urls()  # no video link here, so nothing is fetched from the network
        self.assertFalse(self.win._torrent_links_btn.isHidden())
        self.assertIn("2", self.win._torrent_links_btn.text())
        self.assertNotIn(magnet, self.win.video_tabs)
        self.assertNotIn(link, self.win.video_tabs)  # a .torrent link is not a file-download card
        self.win.url_text.setPlainText("")
        self.win._scan_urls()
        self.assertTrue(self.win._torrent_links_btn.isHidden())

    def test_sending_links_adds_them_and_clears_them_from_the_box(self):
        magnet = "magnet:?xt=urn:btih:" + "cd" * 20 + "&dn=Other"
        self.win.url_text.setPlainText(magnet)
        self.win._scan_urls()
        with patch.object(
            self.win.torrents_page,
            "add_dialog",
            side_effect=lambda links: bool(self.win.torrents_page.add_sources(links, paused=True)),
        ):
            self.win._send_torrent_links()
        self.assertEqual(self.win.url_text.toPlainText().strip(), "")
        self.assertEqual([t["id"] for t in self.hub.engine().torrents()], ["cd" * 20])


class LinkExtractionTests(unittest.TestCase):
    def test_links_in_pasted_text(self):
        text = (
            "see magnet:?xt=urn:btih:" + "a" * 40 + "&dn=x, and https://x.test/a.torrent?z=1.\n"
            "also https://x.test/video.mp4 and (https://y.test/b.torrent)"
        )
        links = T.torrent_links_from_text(text)
        self.assertEqual(len(links), 3)
        self.assertTrue(links[0].startswith("magnet:?xt=urn:btih:"))
        self.assertIn("https://x.test/a.torrent?z=1", links)
        self.assertIn("https://y.test/b.torrent", links)
        self.assertEqual(T.torrent_links_from_text("nothing here"), [])


def setUpModule():
    _setup_torrents_ui()


if __name__ == "__main__":
    unittest.main()
