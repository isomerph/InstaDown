"""The cloud folder picker walks a remote's folders (the lister and runner are faked, no rclone needed)."""

import unittest

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

import _testkit  # noqa: F401
from core.system.rclone import RcloneError

app = QApplication.instance() or QApplication([])

TREE = {"gd:": ["Media", "Docs"], "gd:Media": ["Music", "Video"], "gd:Media/Music": []}


def now(fn, on_done=None, on_error=None, **_kw):
    try:
        result = fn()
    except RcloneError as exc:
        on_error(str(exc))
    else:
        on_done(result)


def lister(where):
    if where not in TREE:
        raise RcloneError("directory not found")
    return TREE[where]


class CloudFolderDialogTests(unittest.TestCase):
    def make(self, start="gd:"):
        from ui.dialogs.cloud_folder_dialog import CloudFolderDialog

        dialog = CloudFolderDialog(start, lister=lister, runner=now)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def names(self, dialog):
        return [dialog.list.item(i).data(Qt.UserRole) for i in range(dialog.list.count())]

    def test_it_lists_the_start_folder_and_walks_in_and_out(self):
        dialog = self.make()
        self.assertEqual(self.names(dialog), ["Media", "Docs"])
        self.assertFalse(dialog.up_btn.isEnabled())
        dialog.list.itemActivated.emit(dialog.list.item(0))
        self.assertEqual((dialog.chosen(), self.names(dialog)), ("gd:Media", ["Music", "Video"]))
        dialog.list.itemActivated.emit(dialog.list.item(0))
        self.assertEqual(dialog.chosen(), "gd:Media/Music")
        self.assertEqual(dialog.message.text(), "No folders in here.")
        dialog.go_up()
        dialog.go_up()
        self.assertEqual((dialog.chosen(), dialog.up_btn.isEnabled()), ("gd:", False))
        dialog.go_up()  # already at the top: nothing happens
        self.assertEqual(dialog.chosen(), "gd:")

    def test_it_starts_inside_the_folder_from_the_setting(self):
        dialog = self.make("gd:Media/")
        self.assertEqual((dialog.chosen(), self.names(dialog)), ("gd:Media", ["Music", "Video"]))

    def test_a_failure_is_shown_and_the_list_stays_empty(self):
        dialog = self.make("gd:Missing")
        self.assertEqual(self.names(dialog), [])
        self.assertIn("not found", dialog.message.text())

    def test_an_answer_for_a_folder_the_user_already_left_is_ignored(self):
        held = []
        from ui.dialogs.cloud_folder_dialog import CloudFolderDialog

        dialog = CloudFolderDialog(
            "gd:", lister=lister, runner=lambda fn, on_done, on_error: held.append((fn, on_done))
        )
        self.addCleanup(dialog.deleteLater)
        dialog._parts.append("Media")
        dialog._load()
        (_, first_done), (second_fn, second_done) = held
        second_done(second_fn())
        first_done(["stale"])  # the slow first answer arrives last
        self.assertEqual(self.names(dialog), ["Music", "Video"])


if __name__ == "__main__":
    unittest.main()
