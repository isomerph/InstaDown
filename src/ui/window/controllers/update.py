"""App self-update checks (yt-dlp is updated by hand with the other dependencies, so there is no check for it).

Split out of main_parts.py; everything here is still importable from main_parts."""

from collections.abc import Callable
from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QActionGroup
from PySide6.QtWidgets import (
    QMessageBox,
)

from core.base import (
    APP_NAME,
    APP_UPDATE_CHANNELS,
    APP_UPDATE_CHECK_INTERVAL_SECONDS,
    __version__,
    tr,
)
from core.downloads.workers import quick_pool
from core.safe import ascii_digits
from core.utils import (
    app_update_repo_configured,
)
from ui.system.tools import run_in_background

_ascii_digits = ascii_digits  # shared helper in core/safe.py


class UpdateController:
    """UpdateCheckMixin turned into a controller."""

    def __init__(self, window):
        self._w = window

    def _build_update_actions(self) -> None:
        """Phase 2: construct every update-related QAction and keep them
        on self.

        Split out of _build_update_menu so a future Settings page (Phase
        5) can add the *same* QAction objects to a different container
        without rebuilding them. Must be called once from
        DownloaderWindow.__init__ *before* _build_menu, otherwise
        _build_update_menu has nothing to add."""
        self._w._check_app_update_action = QAction(
            f"Check for {APP_NAME} Update...",
            self._w,
            triggered=lambda: self._check_app_update(silent=False),
        )
        self._w._auto_app_update_action = QAction(
            f"Auto-check for {APP_NAME} updates daily",
            self._w,
            checkable=True,
        )
        self._w._auto_app_update_action.setChecked(self._w.settings.get("auto_check_app_updates", True))
        self._w._auto_app_update_action.toggled.connect(self._on_auto_app_update_toggled)

        self._w._restore_version_action = QAction(
            tr("Go back to the previous version...", "MenuBar"),
            self._w,
            triggered=self._restore_previous_version,
        )
        self._w._app_update_channel_group = QActionGroup(self._w)
        self._w._app_update_channel_group.setExclusive(True)
        self._w._app_update_channel_actions = {}
        for channel in APP_UPDATE_CHANNELS:
            action = QAction(channel, self._w, checkable=True)
            action.setChecked(self._w.settings.get("app_update_channel", "Stable") == channel)
            action.triggered.connect(lambda _checked, c=channel: self._on_app_update_channel_changed(c))
            self._w._app_update_channel_group.addAction(action)
            self._w._app_update_channel_actions[channel] = action

    def _build_update_menu(self, help_menu) -> None:
        """Populate Help with the pre-built update actions. Called from
        DownloaderWindow._build_menu(), which runs *after*
        _build_update_actions()."""
        help_menu.addAction(self._w._check_app_update_action)
        help_menu.addAction(self._w._auto_app_update_action)
        help_menu.addAction(self._w._restore_version_action)
        channel_menu = help_menu.addMenu("Update Channel")
        for action in self._w._app_update_channel_actions.values():
            channel_menu.addAction(action)

    def _busy(self, silent: bool, on: bool) -> None:
        """The loader badge while a check the person asked for is running."""
        badge = getattr(self._w, "busy_badge", None)
        if badge is None or (silent and on):
            return
        badge.show_busy(tr("Checking for updates...", "MainWindow")) if on else badge.hide_busy()

    def _on_auto_app_update_toggled(self, checked: bool) -> None:
        self._w.settings["auto_check_app_updates"] = checked

    def _on_app_update_channel_changed(self, channel: str) -> None:
        """Single handler for both the Help-menu radio group and the
        Settings → General combo. Writes the setting once and then
        syncs both UI representations, so picking "Beta" in either
        place is reflected in the other.

        Before this, the two controls were each wired to write to
        settings but nothing told the *other* control that the value
        had changed - flipping the radio button left the combo showing
        the old channel until Settings was reopened, and vice versa.
        Both signals are guarded with blockSignals during the sync so
        the second handler doesn't re-fire this one."""
        self._w.settings["app_update_channel"] = channel
        if hasattr(self._w, "_general_channel_combo"):
            combo = self._w._general_channel_combo
            if combo.currentText() != channel:
                combo.blockSignals(True)
                combo.setCurrentText(channel)
                combo.blockSignals(False)
        if hasattr(self._w, "_app_update_channel_actions"):
            for name, action in self._w._app_update_channel_actions.items():
                wanted = name == channel
                if action.isChecked() != wanted:
                    action.blockSignals(True)
                    action.setChecked(wanted)
                    action.blockSignals(False)

    def _maybe_auto_check_app_update(self) -> None:
        if not app_update_repo_configured():
            return
        if not self._w._auto_app_update_action.isChecked():
            return
        last = self._w.settings.get("last_app_update_check", "")
        try:
            last_dt = datetime.fromisoformat(last) if last else None
        except ValueError:
            last_dt = None
        if last_dt is not None and last_dt.tzinfo is not None:
            # An offset-bearing stamp (hand-edited or imported) cannot be
            # subtracted from the naive datetime.now(); use local time.
            last_dt = last_dt.astimezone().replace(tzinfo=None)
        if last_dt and (datetime.now() - last_dt).total_seconds() < APP_UPDATE_CHECK_INTERVAL_SECONDS:
            return
        # L26: DO NOT stamp the timestamp here. The old code did, and
        # the consequence was that any failure to actually reach
        # GitHub — offline startup, corporate proxy blocking the API,
        # PyPI/CDN outage, malformed response — still marked the check
        # as "done for today". The next startup saw a timestamp less
        # than 24 hours old and skipped the check, so the user's app
        # silently stopped updating until the day after the outage.
        #
        # Stamp only after a completed check (the on_success callback)
        # and mirror that shape here — _check_app_update now takes an on_success
        # callable, fired only when check_app_update returns a
        # completed status ("up_to_date" or "update_available"), not
        # when it returns "error".
        self._check_app_update(
            silent=True,
            on_success=self._record_app_check_timestamp,
        )

    def _record_app_check_timestamp(self) -> None:
        """L26: stamp a successful app update check, so the 24-hour
        auto-check window starts from a real check rather than an
        attempted one. Called from _check_app_update's on_done handler
        via the on_success callback; not called on the manual menu
        path, so a manual "Check now" doesn't reset the daily cadence.

        """
        self._w.settings["last_app_update_check"] = datetime.now().isoformat()

    def _check_app_update(self, silent: bool = False, on_success: Callable[[], None] | None = None) -> None:
        from core.utils import check_app_update

        if not app_update_repo_configured():
            if not silent:
                QMessageBox.information(
                    self._w,
                    tr("Update Check", "MainWindow"),
                    tr("{app} update checking isn't configured yet (no release repo set).", "MainWindow").format(
                        app=APP_NAME
                    ),
                )
            return

        channel = self._w.settings.get("app_update_channel", "Stable")
        current = __version__
        proxy = self._w.options_panel.proxy()  # read on the GUI thread; the worker must not touch widgets

        def worker():
            # check_app_update returns a typed result dict instead of
            # Optional[dict] (M4) - the run_in_background on_error path
            # is reserved for genuinely unexpected exceptions.
            return check_app_update(current, channel, proxy=proxy)

        self._busy(silent, True)

        def on_done(result):
            self._busy(silent, False)
            # L26: fire on_success only when the check actually
            # completed. "error" means we couldn't tell — network down,
            # GitHub API unreachable, malformed response — and the
            # 24-hour window must not start. A non-dict result (which
            # shouldn't happen but is possible if the worker returns
            # garbage) is treated the same as an error: don't stamp.
            if (
                on_success is not None
                and isinstance(result, dict)
                and result.get("status") in ("up_to_date", "update_available")
            ):
                try:
                    on_success()
                except Exception as e:  # noqa: BLE001
                    self._w.log(f"{APP_NAME} update check: on_success callback failed: {e}")
            self._show_app_update_result(current, result, silent)

        def on_error(err):
            self._busy(silent, False)
            self._w.log(f"{APP_NAME} update check failed unexpectedly: {err}")
            if not silent:
                QMessageBox.critical(
                    self._w,
                    tr("Update Check", "MainWindow"),
                    tr("Couldn't check for updates:\n{err}", "MainWindow").format(err=err),
                )

        run_in_background(worker, on_done=on_done, on_error=on_error, pool=quick_pool)

    def _show_app_update_result(self, current: str, result: dict | None, silent: bool = False) -> None:
        from core.utils import parse_version

        if not isinstance(result, dict):
            self._w.log(f"{APP_NAME} update check returned an unexpected result: {result!r}")
            if not silent:
                QMessageBox.critical(
                    self._w,
                    tr("Update Check", "MainWindow"),
                    tr("Couldn't check for updates.", "MainWindow"),
                )
            return

        status = result.get("status")

        if status == "error":
            message = result.get("error") or tr("Unknown error", "MainWindow")
            self._w.log(f"{APP_NAME} update check failed: {message}")
            if not silent:
                QMessageBox.critical(
                    self._w,
                    tr("Update Check", "MainWindow"),
                    tr("Couldn't check for updates:\n{err}", "MainWindow").format(err=message),
                )
            return

        if status == "up_to_date":
            if not silent:
                QMessageBox.information(
                    self._w,
                    tr("Update Check", "MainWindow"),
                    tr("{app} is up to date ({version}).", "MainWindow").format(app=APP_NAME, version=current),
                )
            return

        if status == "update_available":
            release = result.get("release") or {}
            if parse_version(release.get("version", "")) <= parse_version(current):
                if not silent:
                    QMessageBox.information(
                        self._w,
                        tr("Update Check", "MainWindow"),
                        tr("{app} is up to date ({version}).", "MainWindow").format(app=APP_NAME, version=current),
                    )
                return

            self._w.log(f"{APP_NAME} {release.get('version')} is available (you have {current}).")
            if silent:
                self._show_update_banner(current, release)
                self._w._show_notification(
                    tr("App Update Available", "MainWindow"),
                    tr("{app} {version} is available.", "MainWindow").format(
                        app=APP_NAME,
                        version=release.get("version", ""),
                    ),
                    True,
                )
                return
            self._offer_app_update(current, release)
            return

        self._w.log(f"{APP_NAME} update check returned an unexpected status: {status!r}")
        if not silent:
            QMessageBox.critical(
                self._w,
                tr("Update Check", "MainWindow"),
                tr("Couldn't check for updates.", "MainWindow"),
            )

    def _restart_app(self) -> None:
        """Start the app again after the window has closed, then quit. The new process waits a moment so the
        single-instance lock is free, and settings are saved by the normal exit."""
        import subprocess
        import sys

        cmd = [sys.executable, *sys.argv[1:]] if getattr(sys, "frozen", False) else list(sys.orig_argv)
        launcher = "import subprocess, sys, time; time.sleep(2); subprocess.Popen(sys.argv[1:])"
        flags = 0x00000008 | 0x00000200 if sys.platform == "win32" else 0  # detached, own process group
        try:
            subprocess.Popen([sys.executable, "-c", launcher, *cmd], creationflags=flags, close_fds=True)
        except OSError as exc:
            QMessageBox.warning(self._w, tr("Restart", "MainWindow"), str(exc))
            return
        self._w._exit_application()

    def _show_update_banner(self, current: str, release: dict) -> None:
        """Show the banner under the top bar: What's new opens the release page, Update now starts the verified
        download and install the update dialog also offers."""
        banner = getattr(self._w, "update_banner", None)
        if banner is None:
            return
        for signal in (banner.whatsNew, banner.updateNow, banner.restartNow):
            try:
                signal.disconnect()
            except (RuntimeError, TypeError):
                pass  # nothing connected yet
        asset = release.get("asset_url")
        banner.whatsNew.connect(
            lambda: self._w._open_url_in_browser(release["html_url"]) if release.get("html_url") else None
        )
        banner.restartNow.connect(self._restart_app)
        if asset:
            banner.updateNow.connect(
                lambda: self._run_app_update(asset, release.get("expected_sha256"), release.get("signature", ""))
            )
        banner.offer(str(release.get("version", "?")), bool(asset))

    def _offer_app_update(self, current: str, release: dict) -> None:
        """Show the update-available dialog and, if the user picks
        "Download & Install", hand the asset URL and (optional) expected
        checksum to _run_app_update."""
        notes = release.get("notes", "") or ""
        if len(notes) > 600:
            notes = notes[:600] + "..."
        box = QMessageBox(self._w)
        box.setTextFormat(Qt.PlainText)
        box.setWindowTitle(tr("Update Available", "MainWindow"))
        box.setText(
            tr("{app} {version} is available (you have {current}).", "MainWindow").format(
                app=APP_NAME,
                version=release.get("version", "?"),
                current=current,
            )
        )
        if notes:
            box.setDetailedText(notes)
        view_btn = box.addButton(tr("View Release", "MainWindow"), QMessageBox.ActionRole)
        install_btn = None
        if release.get("asset_url"):
            install_btn = box.addButton(tr("Download && Install", "MainWindow"), QMessageBox.AcceptRole)
        box.addButton(tr("Skip", "MainWindow"), QMessageBox.RejectRole)
        box.exec()

        clicked = box.clickedButton()
        if clicked is view_btn:
            if release.get("html_url"):
                self._w._open_url_in_browser(release["html_url"])  # only http(s) addresses reach the system
        elif install_btn is not None and clicked is install_btn:
            self._run_app_update(release["asset_url"], release.get("expected_sha256"), release.get("signature", ""))

    def _restore_previous_version(self) -> None:
        from core.utils import get_app_install_dir, list_app_backups, restore_app_backup

        app_dir = get_app_install_dir()
        backups = list_app_backups(app_dir)
        if not backups:
            QMessageBox.information(
                self._w,
                tr("Previous version", "MainWindow"),
                tr("No earlier version is saved. A copy is kept each time the app updates itself.", "MainWindow"),
            )
            return
        newest = backups[0]
        reply = QMessageBox.question(
            self._w,
            tr("Previous version", "MainWindow"),
            tr(
                "Go back to the version from before the update of {when}?\n\n"
                "Your downloads and settings are not touched. The files being replaced are saved first, so you can "
                "switch forward again the same way. The app must be restarted afterwards.",
                "MainWindow",
            ).format(when=newest["when"]),
        )
        if reply != QMessageBox.Yes:
            return
        ok, message = restore_app_backup(app_dir, newest["name"])
        (QMessageBox.information if ok else QMessageBox.critical)(
            self._w, tr("Previous version", "MainWindow"), message
        )

    def _run_app_update(self, asset_url: str, expected_sha256: str | None = None, signature: str = "") -> None:
        from core.utils import download_and_apply_app_update, get_app_install_dir

        if expected_sha256 and signature == "verified":
            verification_note = tr(
                "The release's checksums carry a valid signature from this project's release workflow, and the "
                "download will be checked against them before anything is installed.",
                "MainWindow",
            )
        elif expected_sha256:
            verification_note = tr(
                "Its checksum will be verified against the one the release published before anything is installed.",
                "MainWindow",
            )
        else:
            verification_note = tr(
                "This release didn't publish a checksum, so its contents can't be "
                "verified before installing - only proceed if you trust this update source.",
                "MainWindow",
            )
        reply = QMessageBox.question(
            self._w,
            tr("Install Update", "MainWindow"),
            tr(
                "This will download the update and overwrite the app's files "
                "(a backup of what's replaced is kept in a 'backups' folder next "
                "to the app). {note}\n\n"
                "The app will need to be restarted afterward.\n\nContinue?",
                "MainWindow",
            ).format(note=verification_note),
        )
        if reply != QMessageBox.Yes:
            return

        # get_app_install_dir, not get_base_path: an update written
        # into _MEIPASS on a one-file build would vanish with the
        # temp extraction directory before the user reopened the app.
        app_dir = get_app_install_dir()
        proxy = self._w.options_panel.proxy()  # read on the GUI thread; the worker must not touch widgets

        banner = getattr(self._w, "update_banner", None)
        if banner is not None:
            banner.show_progress()

        def report(done: int, total: int | None) -> None:
            if banner is not None:  # a queued signal: this runs on the worker thread
                banner.progressChanged.emit(int(done * 100 / total) if total else -1)

        def worker():
            return download_and_apply_app_update(
                asset_url,
                app_dir,
                expected_sha256,
                proxy=proxy,
                progress=report,
            )

        def on_done(result):
            ok, msg = result
            if banner is not None:
                if ok:
                    banner.show_installed()
                else:
                    banner.show_failed(msg)
                return
            if ok:
                QMessageBox.information(
                    self._w,
                    tr("Update Installed", "MainWindow"),
                    tr("{msg}\n\nPlease restart {app}.", "MainWindow").format(msg=msg, app=APP_NAME),
                )
            else:
                QMessageBox.critical(self._w, tr("Update Failed", "MainWindow"), msg)

        run_in_background(worker, on_done=on_done)
