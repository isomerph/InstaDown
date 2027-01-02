"""Your own rules for which sub-folder a download goes into, by site, file name, pattern or extension (F37, no Qt).

One rule per line, ``kind pattern = folder``; the first rule that matches wins::

    site example.com = Courses
    name *.pdf = Documents/Papers
    ext zip, rar, 7z = Archives
    regex ^S\\d\\dE\\d\\d = Shows

* ``site``  the site or a parent domain (``example.com`` also covers ``www.example.com``).
* ``name``  a wildcard pattern (``*``, ``?``) on the title or file name.
* ``ext``   one or more file extensions.
* ``regex`` a regular expression searched in the title or file name.

The folder is always *inside* the download folder you chose: relative only, no ``..``, no drive letters, at most four
levels, every part cleaned like a file name. A regular expression is limited in length, may not use back-references or
nested repeats, and only the first 300 characters of the text are searched, so no pattern can hang the app."""

from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass
from urllib.parse import unquote, urlsplit

KINDS = ("site", "name", "ext", "regex")
MAX_RULES = 100
MAX_REGEX_LENGTH = 120
MAX_TEXT_SEARCHED = 300
MAX_LEVELS = 4

_NESTED_REPEAT = re.compile(r"\([^()]*[+*][^()]*\)\s*(?:[+*]|\{\d*,\d*\})")
_BACKREFERENCE = re.compile(r"\\[1-9]|\(\?P=")
_FORBIDDEN_NAME_CHARS = re.compile(r'[<>:"|?*\x00-\x1f]')
_WINDOWS_RESERVED = {"con", "prn", "aux", "nul", *(f"com{n}" for n in range(1, 10)), *(f"lpt{n}" for n in range(1, 10))}


@dataclass(frozen=True)
class DestinationRule:
    kind: str
    pattern: str
    folder: str


def safe_subpath(text) -> str:
    """The folder as a clean relative path ("A/B"), or "" when it is empty or tries to leave the download folder."""
    raw = str(text or "").replace("\\", "/").strip()
    if not raw or raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
        return ""
    parts: list[str] = []
    for part in raw.split("/"):
        if part.strip() == "..":
            return ""
        part = _FORBIDDEN_NAME_CHARS.sub("_", part).strip(" .")
        if not part:
            continue
        if part.split(".")[0].lower() in _WINDOWS_RESERVED:
            part = "_" + part
        parts.append(part[:60])
    return "/".join(parts) if 0 < len(parts) <= MAX_LEVELS else ""


def regex_problem(pattern: str) -> str:
    """Why a pattern is not accepted ("" when it is fine)."""
    if not pattern or len(pattern) > MAX_REGEX_LENGTH:
        return f"a pattern must be 1 to {MAX_REGEX_LENGTH} characters"
    if _BACKREFERENCE.search(pattern):
        return "back-references are not allowed"
    if _NESTED_REPEAT.search(pattern):
        return "a repeat inside a repeat is not allowed"
    if len(re.findall(r"\.[*+]", pattern)) > 2:
        return "too many open-ended wildcards"
    try:
        re.compile(pattern)
    except re.error as error:
        return f"not a valid pattern ({error})"
    return ""


def parse_rules(text) -> tuple[list[DestinationRule], list[str]]:
    """(usable rules, rejected lines with the reason)."""
    if not isinstance(text, str):
        return [], []
    rules: list[DestinationRule] = []
    bad: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        left, sep, folder_text = line.rpartition("=")
        kind, _, pattern = left.strip().partition(" ")
        kind, pattern = kind.lower(), pattern.strip()
        folder = safe_subpath(folder_text)
        if not sep or kind not in KINDS or not pattern or not folder:
            bad.append(f"{line}  (use: kind pattern = folder, kind is one of {', '.join(KINDS)})")
            continue
        if kind == "regex" and (problem := regex_problem(pattern)):
            bad.append(f"{line}  ({problem})")
            continue
        if kind == "site":
            pattern = pattern.lower().lstrip(".")
        if kind == "ext":
            pattern = ",".join(e.strip().lstrip(".").lower() for e in pattern.split(",") if e.strip())
            if not pattern:
                bad.append(f"{line}  (no extension)")
                continue
        if len(rules) >= MAX_RULES:
            bad.append(f"{line}  (only {MAX_RULES} rules are used)")
            continue
        rules.append(DestinationRule(kind, pattern, folder))
    return rules, bad


def _host(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


def _extension(name: str) -> str:
    base = name.replace("\\", "/").rsplit("/", 1)[-1]
    return base.rsplit(".", 1)[-1].lower() if "." in base else ""


def match_folder(rules: list[DestinationRule], *, url: str = "", title: str = "", filename: str = "") -> str:
    """The folder of the first matching rule ("A/B"), or "" when none matches."""
    text = (title or filename or "")[:MAX_TEXT_SEARCHED]
    name_text = (filename or title or "")[:MAX_TEXT_SEARCHED]
    host = _host(url)
    ext = _extension(unquote(urlsplit(url).path)) if url and not filename else _extension(filename or title or "")
    for rule in rules:
        if rule.kind == "site":
            if host and (host == rule.pattern or host.endswith("." + rule.pattern)):
                return rule.folder
        elif rule.kind == "ext":
            if ext and ext in rule.pattern.split(","):
                return rule.folder
        elif rule.kind == "name":
            if fnmatch.fnmatch(name_text.lower(), rule.pattern.lower()) or fnmatch.fnmatch(
                text.lower(), rule.pattern.lower()
            ):
                return rule.folder
        elif rule.kind == "regex" and re.search(rule.pattern, text, re.IGNORECASE):
            return rule.folder
    return ""
