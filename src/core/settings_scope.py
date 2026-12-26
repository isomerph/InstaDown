"""Where a setting takes effect (no Qt): for one download, for the whole queue, or for the whole app.

* ``download``  copied into each download when it is added; changing it later does not touch downloads already in
                the queue (retrying one with new options is a separate step).
* ``queue``     acts on the queue as a whole, now: it also changes downloads that are waiting or running.
* ``app``       how the application itself looks and behaves; no download carries a copy.

The Settings pages show this in a line at the top of each page, and `docs/SETTINGS_SCOPES.md` lists every setting."""

from __future__ import annotations

DOWNLOAD = "download"
QUEUE = "queue"
APP = "app"

SCOPE_NAMES = {
    DOWNLOAD: "Per download",
    QUEUE: "Whole queue",
    APP: "Whole app",
}

SCOPE_HELP = {
    DOWNLOAD: "Copied into each download when you add it. Downloads already in the queue keep what they had.",
    QUEUE: "Acts on the queue as a whole, straight away, including downloads that are waiting or running.",
    APP: "How the application looks and behaves. No download carries a copy.",
}

# Settings of the Downloads, Network and Automation pages that act on the whole queue.
_QUEUE_KEYS = frozenset(
    {
        "max_concurrent_downloads",
        "max_concurrent_per_domain",
        "speed_limit",
        "custom_speed",
        "per_site_request_delay_ms",
        "per_site_speed_limits",
        "bandwidth_schedules",
        "pause_on_battery",
        "pause_on_metered",
        "min_free_space_mb",
        "completion_action",
        "completion_action_delay_seconds",
        "post_download_command",
        "post_download_rules",
        "scheduled_start",
        "scheduled_start_at",
        "min_request_interval_ms",
        "max_request_interval_ms",
    }
)

_PER_DOWNLOAD_CATEGORIES = frozenset({"Downloads", "Network", "Authentication"})


def scope_of(key: str, category: str) -> str:
    """The scope of a setting shown on the Settings page `category` (its stable English id)."""
    if key in _QUEUE_KEYS:
        return QUEUE
    if category in _PER_DOWNLOAD_CATEGORIES:
        return DOWNLOAD
    return APP


def category_scopes(keys, category: str) -> list[str]:
    """The scopes present among a page's settings, in the order per download, whole queue, whole app."""
    present = {scope_of(key, category) for key in keys}
    return [s for s in (DOWNLOAD, QUEUE, APP) if s in present]
