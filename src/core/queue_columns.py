"""Which columns the queue table shows, in what order and how wide (U5, no Qt).

Saved as one short JSON text in the ``queue_columns`` setting:
``{"hidden": [3], "order": [0, 1, 2, 4, 5, 6, 3], "widths": {"0": 320}}``. Column 0 (the title) can never be hidden,
and anything that does not make sense for the current number of columns is dropped, so an old or damaged value
simply gives the default layout."""

from __future__ import annotations

import json

MAX_TEXT = 1200


def _is_index(key) -> bool:
    text = str(key)
    return text.isascii() and text.isdigit()


def default_state(count: int) -> dict:
    return {"hidden": [], "order": list(range(count)), "widths": {}}


def parse_state(text, count: int) -> dict:
    state = default_state(count)
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT:
        return state
    try:
        raw = json.loads(text)
    except ValueError:
        return state
    if not isinstance(raw, dict):
        return state
    hidden = raw.get("hidden")
    if isinstance(hidden, list):
        state["hidden"] = sorted(
            {c for c in hidden if isinstance(c, int) and not isinstance(c, bool) and 0 < c < count}
        )
    order = raw.get("order")
    if (
        isinstance(order, list)
        and sorted(c for c in order if isinstance(c, int)) == list(range(count))
        and len(order) == count
    ):
        state["order"] = list(order)
    widths = raw.get("widths")
    if isinstance(widths, dict):
        clean = {}
        for key, value in widths.items():
            if (
                _is_index(key)
                and int(key) < count
                and isinstance(value, int)
                and not isinstance(value, bool)
                and 30 <= value <= 1200
            ):
                clean[str(int(key))] = value
        state["widths"] = clean
    return state


def dump_state(state: dict, count: int) -> str:
    """The compact text for a state; the default layout is the empty string."""
    clean = parse_state(json.dumps(state), count)
    if clean == default_state(count):
        return ""
    return json.dumps(clean, separators=(",", ":"), sort_keys=True)
