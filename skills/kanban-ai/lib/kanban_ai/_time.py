"""Tiny shared time helper. Module exists so callers don't redefine `now_iso`."""
from __future__ import annotations

import datetime


def now_iso() -> str:
    """Current UTC time in ISO-8601 with Z suffix."""
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
