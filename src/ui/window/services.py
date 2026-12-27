"""The outside things the main window needs, passed in instead of patched (E5).

``DownloaderWindow(services=...)`` takes a ``WindowServices``; a test hands in fakes and nothing on disk is read or
written. Left empty, each service falls back to the real function looked up on ``ui.main`` when it is *called*, so the
older tests that still patch those names there through ``tests/main_patch.py`` keep working while they are moved over
area by area."""

from __future__ import annotations

import importlib
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any


def _from_main(name: str) -> Callable[..., Any]:
    return getattr(importlib.import_module("ui.main"), name)  # type: ignore[no-any-return]


@dataclass(frozen=True)
class WindowServices:
    load_settings: Callable[[], dict] | None = None
    save_settings: Callable[[dict], bool] | None = None
    backup_config: Callable[[], Any] | None = None

    def load(self) -> dict:
        return (self.load_settings or _from_main("load_settings"))()

    def save(self, settings: dict) -> bool:
        return bool((self.save_settings or _from_main("save_settings"))(settings))

    def backup(self) -> Any:
        return (self.backup_config or _from_main("backup_config"))()

    @classmethod
    def quiet(cls, settings: dict | None = None) -> WindowServices:
        """Fakes for tests: nothing is read from or written to the person's files."""
        return cls(lambda: dict(settings or {}), lambda _s: True, lambda: None)
