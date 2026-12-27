"""The outside things the main window needs, passed in instead of patched (E5).

``DownloaderWindow(services=...)`` takes a ``WindowServices``; a test hands in fakes and nothing on disk is read or
written, no dialog opens and no disk is asked. A field left empty means the real thing, found when it is first used
(so importing this module stays cheap and free of cycles)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class WindowServices:
    load_settings: Callable[[], dict] | None = None
    save_settings: Callable[[dict], bool] | None = None
    backup_config: Callable[[], Any] | None = None
    confirm: Callable[..., bool] | None = None  # (parent, title, text) -> True when the person agreed
    free_disk_bytes: Callable[[str], int | None] | None = None
    run_palette: Callable[..., Any] | None = None
    advanced_dialog: Callable[..., Any] | None = None  # the Advanced options dialog class
    max_url_file_bytes: int | None = None  # most text an imported links file may contribute

    def load(self) -> dict:
        if self.load_settings is not None:
            return self.load_settings()
        from core.base import load_settings

        return load_settings()

    def save(self, settings: dict) -> bool:
        if self.save_settings is not None:
            return bool(self.save_settings(settings))
        from core.base import save_settings

        return bool(save_settings(settings))

    def backup(self) -> Any:
        if self.backup_config is not None:
            return self.backup_config()
        from core.base import backup_config

        return backup_config()

    def ask(self, parent, title: str, text: str) -> bool:
        if self.confirm is not None:
            return bool(self.confirm(parent, title, text))
        from ui.queue_view.lists_queue_cards import _confirm_plain

        return bool(_confirm_plain(parent, title, text))

    def free_bytes(self, folder: str) -> int | None:
        if self.free_disk_bytes is not None:
            return self.free_disk_bytes(folder)
        from core.utils import free_disk_bytes

        return free_disk_bytes(folder)

    def palette(self, *args, **kwargs) -> Any:
        if self.run_palette is not None:
            return self.run_palette(*args, **kwargs)
        from ui.pages.command_palette import run_palette

        return run_palette(*args, **kwargs)

    def advanced_options_dialog(self, *args, **kwargs) -> Any:
        if self.advanced_dialog is not None:
            return self.advanced_dialog(*args, **kwargs)
        from ui.dialogs.advanced_options_dialog import AdvancedOptionsDialog

        return AdvancedOptionsDialog(*args, **kwargs)

    def url_file_limit(self) -> int:
        if self.max_url_file_bytes is not None:
            return self.max_url_file_bytes
        from ui.window.main_support import _MAX_URL_FILE_BYTES

        return _MAX_URL_FILE_BYTES

    @classmethod
    def quiet(cls, settings: dict | None = None) -> WindowServices:
        """Fakes for tests: nothing is read from or written to the person's files."""
        return cls(lambda: dict(settings or {}), lambda _s: True, lambda: None)
