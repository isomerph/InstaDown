"""Plain-words lists of one download's settings and technical details for the queue inspector (U5, no Qt).

Both read only what is already saved on the queue item (`download_settings` has its secrets removed when the item is
created), and pass every address and proxy through a mask, so the tabs are safe to look at on a shared screen."""

from __future__ import annotations

import re
from urllib.parse import urlsplit, urlunsplit

from core.net.proxy_pool import mask_proxy

_YES = "yes"
_NO = "no"


def mask_address(url) -> str:
    """The link without a user name, password or query string (those can hold tokens)."""
    text = str(url or "")
    try:
        parts = urlsplit(text)
    except ValueError:
        return "(address)"
    if not parts.scheme or not parts.netloc:
        return text[:200]
    host = parts.hostname or ""
    if ":" in host:
        host = f"[{host}]"
    netloc = host + (f":{parts.port}" if parts.port else "")
    return urlunsplit((parts.scheme, netloc, parts.path, "", ""))[:300]


def _panel(item: dict) -> dict:
    settings = item.get("download_settings")
    panel = settings.get("panel") if isinstance(settings, dict) else None
    return panel if isinstance(panel, dict) else {}


def _yes_no(value) -> str:
    return _YES if value else _NO


def _langs(text) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip() or "default"


def settings_lines(item: dict) -> list[tuple[str, str]]:
    """(label, value) pairs: what this download was asked to do, in plain words. Only what differs from "nothing
    special" is listed, so the tab stays short."""
    panel = _panel(item)
    options = item.get("options") or {}
    rows: list[tuple[str, str]] = []

    def add(label: str, value) -> None:
        if value not in (None, "", [], {}):
            rows.append((label, str(value)))

    scope = panel.get("download_scope") or "media"
    add(
        "What to download",
        {"media": "The media file", "subtitles": "Subtitles only", "thumbnail": "Thumbnail only"}.get(scope, scope),
    )
    add("Type", "Audio only" if panel.get("media_type") == "audio" else "Video")
    add("Quality", panel.get("preferred_quality"))
    add("Container", panel.get("container") if panel.get("container") not in (None, "Auto") else "")
    if panel.get("media_type") == "audio":
        add("Audio format", panel.get("audio_format"))
        add("Audio quality", panel.get("mp3_quality"))
    add("Audio language", panel.get("audio_language"))
    if panel.get("download_subs") or scope == "subtitles":
        add("Subtitles", f"{_langs(panel.get('sub_lang'))} ({panel.get('sub_format') or 'original format'})")
    if panel.get("download_thumb") or scope == "thumbnail":
        add("Thumbnail", panel.get("thumbnail_format") or "yes")
    for key, label in (
        ("embed_metadata", "Embed metadata"),
        ("embed_chapters", "Embed chapters"),
        ("embed_thumb_in_file", "Embed thumbnail"),
        ("split_chapters", "Split by chapters"),
        ("sponsorblock", "Remove sponsor segments"),
    ):
        if panel.get(key):
            add(label, _YES)
    add("Folder", item.get("folder"))
    add("Speed limit", _speed_limit(options, panel))
    proxy = item.get("_pool_proxy") or options.get("proxy")
    add("Proxy", mask_proxy(proxy) if proxy else "")
    if item.get("proxy_policy"):
        from core.net.proxy_policy import POLICY_LABELS

        add("Proxy policy", POLICY_LABELS.get(str(item["proxy_policy"]), ""))
    add("Priority", item.get("priority"))
    add("Queue", item.get("queue"))
    add("Private", _YES if item.get("private") else "")
    policy = item.get("retry_policy") or {}
    if "max_retries" in policy:
        add("Automatic retries", policy.get("max_retries"))
    return rows


def _speed_limit(options: dict, panel: dict) -> str:
    rate = options.get("ratelimit")
    if isinstance(rate, (int, float)) and rate > 0:
        from core.formatting import format_speed

        return format_speed(rate)
    return ""


def advanced_lines(item: dict) -> list[tuple[str, str]]:
    """(label, value) pairs for someone debugging: engine, format selector, steps, route, retries, checks."""
    options = item.get("options") or {}
    rows: list[tuple[str, str]] = []

    def add(label: str, value) -> None:
        if value not in (None, "", [], {}):
            rows.append((label, str(value)))

    engine = "Direct download" if options.get("_job_kind") == "direct" else "yt-dlp"
    add("Engine", engine)
    add("Source page", mask_address(item.get("url")))
    add("Site", item.get("website") or item.get("domain"))
    add("Video id", item.get("video_id"))
    add("Format selector", options.get("format"))
    add("Format used", item.get("actual_format_id") or item.get("format_info"))
    add("Merge container", options.get("merge_output_format"))
    steps = [pp.get("key") for pp in options.get("postprocessors") or [] if isinstance(pp, dict) and pp.get("key")]
    add("Processing steps", ", ".join(str(step) for step in steps))
    if options.get("skip_download"):
        add("Media file", "not downloaded (subtitles or thumbnail only)")
    route = item.get("_route")
    if isinstance(route, dict):
        proxy = route.get("proxy")
        add("Route", "direct connection" if proxy is None else f"proxy {mask_proxy(proxy)}")
        add("Route policy", route.get("policy"))
    add("Direct failures", item.get("_direct_failures"))
    add("Proxy failures", item.get("_proxy_failures"))
    add("Retries so far", item.get("retry_count"))
    if item.get("error_category"):
        add("Error code", item.get("error_category"))
    add("Verification", item.get("verification_status"))
    add("Virus scan", item.get("scan_status"))
    add("Cloud upload", item.get("cloud_state"))
    if item.get("saved_files"):
        add("Files saved", len(item["saved_files"]))
    add("Estimated size", item.get("estimated_size_bytes"))
    return rows


def as_text(rows: list[tuple[str, str]], empty: str) -> str:
    return "\n".join(f"{label}: {value}" for label, value in rows) or empty
