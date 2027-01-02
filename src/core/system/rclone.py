"""Send finished files to a cloud service through rclone. Qt-free.

rclone is a separate program that already speaks to Google Drive, OneDrive, Dropbox, S3 and many more, and keeps its own
logins in its own config file (set up once with ``rclone config``). This app never sees a password or token: it only
runs ``rclone copyto`` (or ``moveto``) with an argument list, never through a shell, and only to a remote name that
``rclone listremotes`` reports, so a settings value cannot turn into an option or point at a remote you did not set up.
"""

from __future__ import annotations

import json
import os
import posixpath
import shutil
import subprocess
import sys
import threading
from collections.abc import Callable
from pathlib import Path

LIST_TIMEOUT = 20.0
UPLOAD_TIMEOUT = 6 * 3600.0
MODES = ("copy", "move")


class RcloneError(Exception):
    pass


def find_rclone(which: Callable[[str], str | None] = shutil.which, env: dict | None = None) -> str:
    """Path of rclone, or an empty string. Looks on PATH first, then where winget puts it."""
    found = which("rclone")
    if found:
        return found
    if sys.platform.startswith("win"):
        env_map = os.environ if env is None else env
        local = env_map.get("LocalAppData", "")
        if local:
            link = Path(local) / "Microsoft" / "WinGet" / "Links" / "rclone.exe"
            if link.is_file():
                return str(link)
            packages = Path(local) / "Microsoft" / "WinGet" / "Packages"
            if packages.is_dir():
                for hit in sorted(packages.glob("Rclone.Rclone*/**/rclone.exe")):
                    return str(hit)
    return ""


def _flags() -> dict:
    if sys.platform.startswith("win"):
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
    return {}


def _quiet_env() -> dict:
    env = dict(os.environ)
    # An encrypted config must fail, not wait for a prompt nobody can see.
    env["RCLONE_ASK_PASSWORD"] = "false"  # noqa: S105 - turns a prompt off; it is not a password
    return env


def list_remotes(binary: str | None = None, run: Callable | None = None) -> list[str]:
    """The remote names set up in rclone, without the trailing colon. Raises RcloneError."""
    binary = binary if binary is not None else find_rclone()
    if not binary:
        raise RcloneError("rclone is not installed.")
    run = run or subprocess.run
    try:
        done = run(
            [binary, "listremotes"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=LIST_TIMEOUT,
            stdin=subprocess.DEVNULL,
            env=_quiet_env(),
            check=False,
            **_flags(),
        )
    except subprocess.TimeoutExpired:
        raise RcloneError("rclone took too long to answer.") from None
    except OSError as exc:
        raise RcloneError(f"Could not start rclone: {exc}") from exc
    if done.returncode != 0:
        raise RcloneError(_first_line(done.stderr) or "rclone could not read its config.")
    return [line.strip().rstrip(":") for line in (done.stdout or "").splitlines() if line.strip().endswith(":")]


def _first_line(text: str | None) -> str:
    for line in (text or "").splitlines():
        if line.strip():
            return line.strip()[:300]
    return ""


def parse_destination(text: str, remotes: list[str]) -> tuple[str, str]:
    """Split ``name:folder/sub`` into (remote name, folder). The name must be one of ``remotes``. Raises RcloneError."""
    text = (text or "").strip()
    if ":" not in text:
        raise RcloneError("Choose a cloud destination such as  mydrive:Downloads")
    name, _, folder = text.partition(":")
    if name not in remotes:
        raise RcloneError(f"'{name}' is not a remote set up in rclone. Run rclone config to add it.")
    folder = folder.replace("\\", "/").strip("/")
    if "\x00" in folder or any(part == ".." for part in folder.split("/")):
        raise RcloneError("The folder cannot contain '..'.")
    return name, folder


def parse_site_folders(text: str) -> dict[str, str]:
    """``site=folder`` lines to ``{site: folder}``. A site is a host name (``example.com``; it also covers its
    sub-domains), lower case and without ``www.``. Blank lines, ``#`` comments, lines without ``=``, an empty site or
    folder and any folder containing ``..`` are ignored."""
    found: dict[str, str] = {}
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        site, _, folder = line.partition("=")
        site = site.strip().lower().removeprefix("www.")
        folder = folder.replace("\\", "/").strip().strip("/")
        if not site or not folder or "\x00" in folder or any(part == ".." for part in folder.split("/")):
            continue
        found[site] = folder
    return found


def site_destination(destination: str, host: str, site_folders: dict[str, str]) -> str:
    """``destination`` with the folder chosen for this site added at the end (``mydrive:Downloads`` plus
    ``example.com=Videos`` gives ``mydrive:Downloads/Videos``). The most specific match wins; no match keeps it as is."""
    host = (host or "").strip().lower().removeprefix("www.")
    best = ""
    for site in site_folders:
        if (host == site or host.endswith("." + site)) and len(site) > len(best):
            best = site
    if not best or not destination:
        return destination
    sep = "" if destination.endswith((":", "/")) else "/"
    return destination + sep + site_folders[best]


def build_upload_command(
    binary: str, file_path: str, remote: str, folder: str, mode: str = "copy", progress: bool = False
) -> list[str]:
    """The argument list for one upload. The destination always starts with the remote name, never with a dash.
    With ``progress`` rclone logs JSON lines (one statistics line per second) that ``parse_progress_line`` reads."""
    verb = "moveto" if mode == "move" else "copyto"
    target = posixpath.join(folder, os.path.basename(file_path)) if folder else os.path.basename(file_path)
    flags = ["--use-json-log", "--stats", "1s"] if progress else []
    return [binary, verb, *flags, "--retries", "3", "--low-level-retries", "10", file_path, f"{remote}:{target}"]


def parse_progress_line(line: str) -> tuple[int, int, float] | None:
    """(bytes done, bytes in total, bytes per second) from one line of rclone's JSON log, or None for any other line.
    Never raises: the log also carries notices, errors and lines from other versions of rclone."""
    line = (line or "").strip()
    if not line.startswith("{"):
        return None
    try:
        stats = json.loads(line).get("stats")
    except (ValueError, AttributeError):
        return None
    if not isinstance(stats, dict):
        return None
    done, total, speed = stats.get("bytes"), stats.get("totalBytes"), stats.get("speed")
    if not isinstance(done, (int, float)) or not isinstance(total, (int, float)) or isinstance(done, bool):
        return None
    if total <= 0 or done < 0:
        return None
    return int(done), int(total), float(speed) if isinstance(speed, (int, float)) else 0.0


def _json_error_text(line: str) -> str:
    """The message of an error line of rclone's JSON log ("" for anything else)."""
    try:
        entry = json.loads(line)
    except ValueError:
        return ""
    if isinstance(entry, dict) and entry.get("level") == "error" and isinstance(entry.get("msg"), str):
        return entry["msg"].strip()
    return ""


def _run_reporting(command: list[str], progress: Callable[[int, int, float], None]) -> tuple[int, str]:
    """Run rclone and hand every statistics line to ``progress``. Returns (exit code, last error message)."""
    proc = subprocess.Popen(
        command,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        stdin=subprocess.DEVNULL,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=_quiet_env(),
        **_flags(),
    )
    timer = threading.Timer(UPLOAD_TIMEOUT, proc.kill)
    timer.start()
    last_error = ""
    try:
        for line in proc.stderr:  # type: ignore[union-attr]
            seen = parse_progress_line(line)
            if seen is not None:
                progress(*seen)
                continue
            last_error = _json_error_text(line) or last_error
        code = proc.wait()
    finally:
        timer.cancel()
        if proc.poll() is None:
            proc.kill()
    if code < 0 and not last_error:
        raise subprocess.TimeoutExpired(command, UPLOAD_TIMEOUT)
    return code, last_error


CHECK_TIMEOUT = 20.0


def check_remote(
    destination: str,
    binary: str | None = None,
    run: Callable | None = None,
    remotes: list[str] | None = None,
    timeout: float = CHECK_TIMEOUT,
) -> tuple[bool, str]:
    """Really talk to the remote: ``rclone lsd <remote>: --max-depth 0``. Returns ``(ok, one short line)``; never raises.

    Only the remote itself is tested, not the folder (an upload creates a missing folder). A failure is reported as
    a failure: a remote that is merely listed in the rclone config does not count as reachable."""
    try:
        binary = binary if binary is not None else find_rclone()
        if not binary:
            return False, "rclone is not installed."
        known = remotes if remotes is not None else list_remotes(binary, run)
        remote, _folder = parse_destination(destination if ":" in destination else destination + ":", known)
        done = (run or subprocess.run)(
            [binary, "lsd", f"{remote}:", "--max-depth", "0"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            stdin=subprocess.DEVNULL,
            env=_quiet_env(),
            check=False,
            **_flags(),
        )
    except RcloneError as exc:
        return False, str(exc)
    except subprocess.TimeoutExpired:
        return False, f"No answer from '{destination.split(':')[0]}' after {timeout:g} seconds."
    except OSError as exc:
        return False, f"Could not start rclone: {exc}"
    if done.returncode != 0:
        from core.system.diagnostics_bundle import redact_log_text

        line = redact_log_text(_first_line(done.stderr)) or f"rclone stopped with code {done.returncode}."
        return False, line
    return True, f"Reachable: {remote}"


def upload_file(
    file_path: str,
    destination: str,
    mode: str = "copy",
    binary: str | None = None,
    run: Callable | None = None,
    remotes: list[str] | None = None,
    progress: Callable[[int, int, float], None] | None = None,
) -> tuple[bool, str]:
    """Upload one finished file. Returns (ok, message); never raises. ``progress(done, total, speed)`` is called about
    once a second while rclone sends bytes (only when rclone is started here, not with an injected ``run``)."""
    try:
        binary = binary if binary is not None else find_rclone()
        if not binary:
            return False, "rclone is not installed."
        if not file_path or not os.path.isfile(file_path):
            return False, "The finished file is not there any more."
        known = remotes if remotes is not None else list_remotes(binary, run)
        remote, folder = parse_destination(destination, known)
        reporting = progress is not None and run is None
        command = build_upload_command(binary, file_path, remote, folder, mode if mode in MODES else "copy", reporting)
        if reporting:
            code, error = _run_reporting(command, progress)  # type: ignore[arg-type]
            if code != 0:
                return False, error or f"rclone stopped with code {code}."
            return True, f"{remote}:{folder}" if folder else remote
        done = (run or subprocess.run)(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=UPLOAD_TIMEOUT,
            stdin=subprocess.DEVNULL,
            env=_quiet_env(),
            check=False,
            **_flags(),
        )
    except RcloneError as exc:
        return False, str(exc)
    except subprocess.TimeoutExpired:
        return False, "The upload took too long and was stopped."
    except OSError as exc:
        return False, f"Could not start rclone: {exc}"
    if done.returncode != 0:
        return False, _first_line(done.stderr) or f"rclone stopped with code {done.returncode}."
    return True, f"{remote}:{folder}".rstrip(":") if not folder else f"{remote}:{folder}"


def list_folders(
    destination: str,
    binary: str | None = None,
    run: Callable | None = None,
    remotes: list[str] | None = None,
    timeout: float = 30.0,
) -> list[str]:
    """The folder names directly inside ``remote:folder``, sorted without regard to case. Raises RcloneError.

    Uses ``rclone lsjson --dirs-only`` (no modification times, which some remotes make slow to read)."""
    binary = binary if binary is not None else find_rclone()
    if not binary:
        raise RcloneError("rclone is not installed.")
    known = remotes if remotes is not None else list_remotes(binary, run)
    remote, folder = parse_destination(destination if ":" in destination else destination + ":", known)
    try:
        done = (run or subprocess.run)(
            [binary, "lsjson", "--dirs-only", "--no-modtime", "--no-mimetype", f"{remote}:{folder}"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            stdin=subprocess.DEVNULL,
            env=_quiet_env(),
            check=False,
            **_flags(),
        )
    except subprocess.TimeoutExpired:
        raise RcloneError(f"No answer from '{remote}' after {timeout:g} seconds.") from None
    except OSError as exc:
        raise RcloneError(f"Could not start rclone: {exc}") from exc
    if done.returncode != 0:
        from core.system.diagnostics_bundle import redact_log_text

        raise RcloneError(redact_log_text(_first_line(done.stderr)) or f"rclone stopped with code {done.returncode}.")
    try:
        entries = json.loads(done.stdout or "[]")
    except ValueError:
        raise RcloneError("rclone gave a folder list that could not be read.") from None
    if not isinstance(entries, list):
        raise RcloneError("rclone gave a folder list that could not be read.")
    names = [e["Name"] for e in entries if isinstance(e, dict) and e.get("IsDir") and isinstance(e.get("Name"), str)]
    return sorted((n for n in names if n and "/" not in n and n not in (".", "..")), key=str.casefold)
