"""A folder that is watched for new ``.torrent`` files (F36, no Qt).

``due_files`` lists the files worth adding, ``finish`` renames or deletes one afterwards. A watched file is untrusted
data: it must be a plain file (no link), not empty, not larger than the torrent size cap, look like a bencoded
dictionary with an ``info`` entry, and be a couple of seconds old so a file that is still being copied is not read half
written. The engine's own torrent-path rules still apply when the file is added."""

from __future__ import annotations

import os
import time
from pathlib import Path

MAX_TORRENT_FILE = 10 * 1024 * 1024  # same cap as the engine's
SETTLE_SECONDS = 2.0
MAX_PER_SCAN = 20
AFTER_CHOICES = ("rename", "delete")
SUFFIX_ADDED = ".added"
SUFFIX_FAILED = ".failed"


def looks_like_torrent(path: Path) -> bool:
    try:
        with path.open("rb") as handle:
            head = handle.read(MAX_TORRENT_FILE + 1)
    except OSError:
        return False
    return 0 < len(head) <= MAX_TORRENT_FILE and head.startswith(b"d") and b"4:info" in head


def due_files(folder, *, now: float | None = None, limit: int = MAX_PER_SCAN) -> list[Path]:
    """New ``.torrent`` files directly inside ``folder`` (sub-folders are not read), oldest first."""
    now = time.time() if now is None else now
    try:
        root = Path(folder)
        if not str(folder).strip() or not root.is_dir():
            return []
        names = os.listdir(root)
    except (OSError, ValueError):
        return []
    found: list[tuple[float, Path]] = []
    for name in names:
        if not name.lower().endswith(".torrent"):
            continue
        path = root / name
        try:
            if path.is_symlink() or not path.is_file():
                continue
            stat = path.stat()
        except OSError:
            continue
        if not 0 < stat.st_size <= MAX_TORRENT_FILE or now - stat.st_mtime < SETTLE_SECONDS:
            continue
        found.append((stat.st_mtime, path))
    found.sort(key=lambda pair: (pair[0], pair[1].name))
    return [path for _mtime, path in found[:limit] if looks_like_torrent(path)] if found else []


def finish(path: Path, ok: bool, after: str = "rename") -> Path | None:
    """After a file was added (``ok``) rename it to ``name.added`` or delete it; one that could not be added becomes
    ``name.failed`` so it is not tried again every few seconds. Returns the new path (None when deleted or kept)."""
    try:
        if ok and after == "delete":
            path.unlink()
            return None
        target = path.with_name(path.name + (SUFFIX_ADDED if ok else SUFFIX_FAILED))
        n = 1
        while target.exists():
            n += 1
            target = path.with_name(f"{path.name}{SUFFIX_ADDED if ok else SUFFIX_FAILED}{n}")
        path.rename(target)
        return target
    except OSError:
        return None
