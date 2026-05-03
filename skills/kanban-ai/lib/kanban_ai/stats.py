"""Flow-metric computation for `kanban stats`.

Pure (mostly) module: takes an iterable of `Card`, returns a dict-shaped
report. Time math is centralised here so the CLI layer stays thin and the
helpers are easy to test in isolation.

Statuses are sourced from `kanban_ai.card.STATUSES`; types from
`kanban_ai.card.TYPES`. Both are imported (not duplicated) so a future change
to the canonical enums propagates here automatically.
"""
from __future__ import annotations

import datetime
from typing import Callable, Iterable, Optional

from .card import STATUSES, TYPES, Card
from ._time import now_iso

NowFn = Callable[[], str]


# ---------------------------------------------------------- time conversions --


def _parse_iso(ts: str) -> datetime.datetime:
    """Parse an ISO-8601 UTC timestamp with `Z` suffix back to a tz-aware datetime."""
    # Card timestamps are validated to match `YYYY-MM-DDTHH:MM:SSZ`.
    return datetime.datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(
        tzinfo=datetime.timezone.utc
    )


def _seconds_between(a: str, b: str) -> float:
    """Return (b - a) in seconds, both parsed as ISO-Z."""
    return (_parse_iso(b) - _parse_iso(a)).total_seconds()


def _percentile(sorted_values: list[float], pct: float) -> float:
    """Linear-interpolation percentile on a *sorted* sequence.

    `pct` is in [0, 100]. Returns 0.0 on an empty input.
    """
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return sorted_values[0]
    rank = (pct / 100.0) * (len(sorted_values) - 1)
    lo = int(rank)
    hi = min(lo + 1, len(sorted_values) - 1)
    frac = rank - lo
    return sorted_values[lo] * (1 - frac) + sorted_values[hi] * frac


def _median(sorted_values: list[float]) -> float:
    if not sorted_values:
        return 0.0
    n = len(sorted_values)
    mid = n // 2
    if n % 2 == 1:
        return sorted_values[mid]
    return (sorted_values[mid - 1] + sorted_values[mid]) / 2.0


def _seconds_to_days(s: float) -> float:
    return s / 86400.0


def format_duration(seconds: float) -> str:
    """Render a wall-clock duration as `Xd` (>= 1d, one decimal) or `Xh` otherwise."""
    days = _seconds_to_days(seconds)
    if days >= 1.0:
        return f"{days:.1f}d"
    hours = seconds / 3600.0
    return f"{hours:.1f}h"


# ----------------------------------------------------------------- compute --


def compute_stats(
    cards: Iterable[Card],
    *,
    stalled_days: int = 7,
    now_fn: NowFn = now_iso,
) -> dict:
    """Build the stats report dict for `cards`.

    Output shape (stable; the CLI's `--format json` emits this verbatim):

    ```
    {
      "counts":      {<status>: int, ...},
      "wip":         [{"id": int, "title": str,
                        "started_at": str, "age_seconds": float,
                        "stalled": bool}, ...],
      "cycle_time":  {"n": int, "median_days": float, "p90_days": float,
                        "min_days": float, "max_days": float},
      "throughput":  {"last_7_days": int, "last_30_days": int},
      "by_type":     {<type>: int, ...},
    }
    ```
    """
    cards = list(cards)
    now_str = now_fn()
    now_dt = _parse_iso(now_str)

    counts = {s: 0 for s in STATUSES}
    by_type = {t: 0 for t in TYPES}
    wip: list[dict] = []
    cycle_seconds: list[float] = []

    threshold_secs = stalled_days * 86400.0
    win_7 = now_dt - datetime.timedelta(days=7)
    win_30 = now_dt - datetime.timedelta(days=30)
    thr_7 = 0
    thr_30 = 0

    for c in cards:
        if c.status in counts:
            counts[c.status] += 1
        if c.type in by_type:
            by_type[c.type] += 1

        if c.status == "doing" and c.started_at:
            age = (now_dt - _parse_iso(c.started_at)).total_seconds()
            wip.append({
                "id": c.id,
                "title": c.title,
                "started_at": c.started_at,
                "age_seconds": age,
                "stalled": age > threshold_secs,
            })

        if c.started_at and c.done_at:
            cycle_seconds.append(_seconds_between(c.started_at, c.done_at))

        if c.done_at:
            done_dt = _parse_iso(c.done_at)
            if done_dt >= win_7:
                thr_7 += 1
            if done_dt >= win_30:
                thr_30 += 1

    wip.sort(key=lambda w: w["id"])

    cycle_sorted = sorted(cycle_seconds)
    if cycle_sorted:
        cycle_block = {
            "n": len(cycle_sorted),
            "median_days": round(_seconds_to_days(_median(cycle_sorted)), 4),
            "p90_days": round(_seconds_to_days(_percentile(cycle_sorted, 90)), 4),
            "min_days": round(_seconds_to_days(cycle_sorted[0]), 4),
            "max_days": round(_seconds_to_days(cycle_sorted[-1]), 4),
        }
    else:
        cycle_block = {
            "n": 0,
            "median_days": 0.0,
            "p90_days": 0.0,
            "min_days": 0.0,
            "max_days": 0.0,
        }

    return {
        "counts": counts,
        "wip": wip,
        "cycle_time": cycle_block,
        "throughput": {"last_7_days": thr_7, "last_30_days": thr_30},
        "by_type": by_type,
    }


# ----------------------------------------------------------------- render --


def render_human(report: dict) -> str:
    """Render a stats report as the human-readable text block."""
    out: list[str] = []

    # Counts
    out.append("=== Counts ===")
    parts = [f"{s}: {report['counts'].get(s, 0)}" for s in STATUSES]
    out.append("  ".join(parts))
    out.append("")

    # WIP
    out.append("=== Work in Progress (doing) ===")
    if not report["wip"]:
        out.append("  no data")
    else:
        for w in report["wip"]:
            age = format_duration(w["age_seconds"])
            line = f"  #{w['id']}  {w['title']}   (started {age} ago)"
            if w["stalled"]:
                line += "  STALLED"
            out.append(line)
    out.append("")

    # Cycle time
    out.append("=== Cycle Time (done cards) ===")
    ct = report["cycle_time"]
    if ct["n"] == 0:
        out.append("  no data")
    else:
        out.append(
            f"n={ct['n']}  median={_render_days(ct['median_days'])}  "
            f"p90={_render_days(ct['p90_days'])}  "
            f"min={_render_days(ct['min_days'])}  "
            f"max={_render_days(ct['max_days'])}"
        )
    out.append("")

    # Throughput
    out.append("=== Throughput ===")
    thr = report["throughput"]
    out.append(f"last 7 days: {thr['last_7_days']} cards done")
    out.append(f"last 30 days: {thr['last_30_days']} cards done")
    out.append("")

    # By type
    out.append("=== By Type ===")
    if all(v == 0 for v in report["by_type"].values()):
        out.append("  no data")
    else:
        parts = [f"{t}: {report['by_type'].get(t, 0)}" for t in TYPES]
        out.append("  ".join(parts))
    out.append("")

    return "\n".join(out)


def _render_days(days: float) -> str:
    """Render days as `Xd` if >= 1d else `Xh`."""
    return format_duration(days * 86400.0)
