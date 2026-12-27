"""The short "2 at a time · limit 2 MB/s" text for the status bar's quick controls (U16, no Qt)."""

from __future__ import annotations


def quick_limits_text(parallel: int, speed_choice: str, custom_text: str = "") -> tuple[str, bool]:
    """(text, limited): `limited` is true when a speed limit is active, so the window can mark it."""
    speed = (speed_choice or "Unlimited").strip()
    if speed == "Custom":
        speed = (custom_text or "").strip()
        if not speed:
            speed = "Unlimited"
    limited = speed.lower() != "unlimited"
    parts = [f"{int(parallel)} at a time"]
    parts.append(f"limit {speed}" if limited else "no speed limit")
    return " \u00b7 ".join(parts), limited
