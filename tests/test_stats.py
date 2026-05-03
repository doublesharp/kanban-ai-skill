"""Tests for `kanban stats` — flow metrics surfaced from frontmatter timestamps."""
from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from kanban_ai import cli
from kanban_ai.card import Card


# -- helpers ----------------------------------------------------------------- #


def _write_card(kdir: Path, name: str, **kwargs) -> Path:
    c = Card(**kwargs)
    path = kdir / name
    path.write_text(c.dump(), encoding="utf-8")
    return path


def _run(*argv: str) -> tuple[int, str, str]:
    out_buf, err_buf = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
        try:
            code = cli.main(list(argv))
        except SystemExit as e:
            code = int(e.code) if e.code is not None else 0
    return code, out_buf.getvalue(), err_buf.getvalue()


def _patch_now(monkeypatch_target: str, value: str):
    """Context manager that swaps `kanban_ai._time.now_iso` with a fixed return."""
    import kanban_ai._time as _t
    saved = _t.now_iso
    _t.now_iso = lambda: value  # type: ignore[assignment]
    return saved


def _restore_now(saved) -> None:
    import kanban_ai._time as _t
    _t.now_iso = saved  # type: ignore[assignment]


class _FixedNowMixin:
    """Pin `kanban_ai._time.now_iso` to a known string for the duration of one test."""

    NOW_ISO = "2026-05-02T12:00:00Z"

    def setUp(self) -> None:  # type: ignore[override]
        super().setUp()  # type: ignore[misc]
        self._saved_now = _patch_now("kanban_ai._time.now_iso", self.NOW_ISO)

    def tearDown(self) -> None:  # type: ignore[override]
        _restore_now(self._saved_now)
        super().tearDown()  # type: ignore[misc]


class _StatsTestBase(_FixedNowMixin, unittest.TestCase):
    def setUp(self) -> None:
        super().setUp()
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        self.kdir = self.tmp_path / "kanban"
        self.kdir.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()
        super().tearDown()

    def archived(self) -> Path:
        d = self.kdir / "archived"
        d.mkdir(exist_ok=True)
        return d


# -- core human output ------------------------------------------------------- #


class HumanOutputShape(_StatsTestBase):
    def test_empty_board_prints_no_data_sections(self) -> None:
        code, out, err = _run("stats", "--kanban", str(self.kdir))
        self.assertEqual(code, 0, err)
        # Section headers always present.
        self.assertIn("=== Counts ===", out)
        self.assertIn("=== Work in Progress", out)
        self.assertIn("=== Cycle Time", out)
        self.assertIn("=== Throughput ===", out)
        self.assertIn("=== By Type ===", out)
        # Empty board says "no data" rather than crashing.
        self.assertIn("no data", out.lower())

    def test_counts_section_lists_each_status(self) -> None:
        _write_card(self.kdir, "a.md", id=1, status="backlog", title="A")
        _write_card(self.kdir, "b.md", id=2, status="todo", title="B")
        _write_card(self.kdir, "c.md", id=3, status="todo", title="C")
        _write_card(self.kdir, "d.md", id=4, status="doing", title="D",
                    started_at="2026-04-30T12:00:00Z")
        _write_card(self.kdir, "e.md", id=5, status="done", title="E",
                    started_at="2026-04-30T12:00:00Z",
                    done_at="2026-05-01T12:00:00Z")
        code, out, _ = _run("stats", "--kanban", str(self.kdir))
        self.assertEqual(code, 0)
        self.assertIn("backlog: 1", out)
        self.assertIn("todo: 2", out)
        self.assertIn("doing: 1", out)
        self.assertIn("done: 1", out)


# -- WIP / stalled detection ------------------------------------------------- #


class WipStalled(_StatsTestBase):
    def test_stalled_marker_appears_when_started_more_than_threshold_days_ago(self) -> None:
        # Default threshold = 7 days. NOW is 2026-05-02.
        _write_card(self.kdir, "fresh.md", id=1, status="doing", title="Fresh One",
                    started_at="2026-05-01T00:00:00Z")  # 1 day ago, not stalled
        _write_card(self.kdir, "stale.md", id=2, status="doing", title="Stale One",
                    started_at="2026-04-20T00:00:00Z")  # 12 days ago, stalled
        code, out, _ = _run("stats", "--kanban", str(self.kdir))
        self.assertEqual(code, 0)
        # Both should appear in WIP section.
        self.assertIn("#1", out)
        self.assertIn("#2", out)
        # Only the stale one carries STALLED.
        # Look for STALLED on the line containing #2.
        for line in out.splitlines():
            if "#2" in line:
                self.assertIn("STALLED", line)
            if "#1" in line and "Fresh One" in line:
                self.assertNotIn("STALLED", line)

    def test_stalled_threshold_overridable(self) -> None:
        _write_card(self.kdir, "doing.md", id=1, status="doing", title="Mid",
                    started_at="2026-04-30T00:00:00Z")  # 2 days ago
        # With threshold=1, the 2-day-old card is stalled.
        code, out, _ = _run("stats", "--stalled-days", "1",
                            "--kanban", str(self.kdir))
        self.assertEqual(code, 0)
        # Must find STALLED on the #1 line.
        line_with_card = [ln for ln in out.splitlines() if "#1" in ln]
        self.assertTrue(line_with_card)
        self.assertTrue(any("STALLED" in ln for ln in line_with_card))


# -- cycle time math --------------------------------------------------------- #


class CycleTimeMath(_StatsTestBase):
    def test_cycle_time_summary_correct_on_known_dataset(self) -> None:
        # Cards with known cycle times:
        # #1 -> 1 day
        # #2 -> 2 days
        # #3 -> 3 days
        # #4 -> 4 days
        # Median = 2.5d, p90 ≈ 3.7d, min=1d, max=4d.
        _write_card(self.kdir, "1.md", id=1, status="done", title="A",
                    started_at="2026-04-01T00:00:00Z",
                    done_at="2026-04-02T00:00:00Z")
        _write_card(self.kdir, "2.md", id=2, status="done", title="B",
                    started_at="2026-04-03T00:00:00Z",
                    done_at="2026-04-05T00:00:00Z")
        _write_card(self.kdir, "3.md", id=3, status="done", title="C",
                    started_at="2026-04-06T00:00:00Z",
                    done_at="2026-04-09T00:00:00Z")
        _write_card(self.kdir, "4.md", id=4, status="done", title="D",
                    started_at="2026-04-10T00:00:00Z",
                    done_at="2026-04-14T00:00:00Z")
        code, out, _ = _run("stats", "--format", "json",
                            "--kanban", str(self.kdir))
        self.assertEqual(code, 0)
        obj = json.loads(out)
        ct = obj["cycle_time"]
        self.assertEqual(ct["n"], 4)
        # min/max exact.
        self.assertAlmostEqual(ct["min_days"], 1.0, places=2)
        self.assertAlmostEqual(ct["max_days"], 4.0, places=2)
        # median is 2.5d.
        self.assertAlmostEqual(ct["median_days"], 2.5, places=2)
        # p90 should be between max and median; allow tolerance because
        # implementations vary on interpolation strategy.
        self.assertGreaterEqual(ct["p90_days"], 3.0)
        self.assertLessEqual(ct["p90_days"], 4.0)

    def test_cycle_time_skips_cards_missing_either_timestamp(self) -> None:
        # Only #1 should be counted: it has both stamps.
        _write_card(self.kdir, "1.md", id=1, status="done", title="A",
                    started_at="2026-04-01T00:00:00Z",
                    done_at="2026-04-02T00:00:00Z")
        _write_card(self.kdir, "2.md", id=2, status="done", title="B",
                    done_at="2026-04-05T00:00:00Z")  # no started_at
        _write_card(self.kdir, "3.md", id=3, status="doing", title="C",
                    started_at="2026-04-01T00:00:00Z")  # no done_at
        code, out, _ = _run("stats", "--format", "json",
                            "--kanban", str(self.kdir))
        self.assertEqual(code, 0)
        obj = json.loads(out)
        self.assertEqual(obj["cycle_time"]["n"], 1)


# -- throughput windows ------------------------------------------------------ #


class ThroughputWindows(_StatsTestBase):
    def test_throughput_counts_cards_within_windows(self) -> None:
        # NOW = 2026-05-02T12:00:00Z.
        # 7-day window: > 2026-04-25T12:00:00Z.
        # 30-day window: > 2026-04-02T12:00:00Z.
        _write_card(self.kdir, "1.md", id=1, status="done", title="W1",
                    started_at="2026-04-30T00:00:00Z",
                    done_at="2026-05-01T00:00:00Z")  # in 7d
        _write_card(self.kdir, "2.md", id=2, status="done", title="W2",
                    started_at="2026-04-25T00:00:00Z",
                    done_at="2026-04-26T00:00:00Z")  # in 7d
        _write_card(self.kdir, "3.md", id=3, status="done", title="M1",
                    started_at="2026-04-10T00:00:00Z",
                    done_at="2026-04-15T00:00:00Z")  # in 30d only
        _write_card(self.kdir, "4.md", id=4, status="done", title="OLD",
                    started_at="2026-01-01T00:00:00Z",
                    done_at="2026-01-02T00:00:00Z")  # outside both
        code, out, _ = _run("stats", "--format", "json",
                            "--kanban", str(self.kdir))
        self.assertEqual(code, 0)
        obj = json.loads(out)
        thr = obj["throughput"]
        self.assertEqual(thr["last_7_days"], 2)
        self.assertEqual(thr["last_30_days"], 3)


# -- by-type ----------------------------------------------------------------- #


class ByType(_StatsTestBase):
    def test_by_type_counts_each_type(self) -> None:
        _write_card(self.kdir, "1.md", id=1, status="todo", title="E1", type="epic")
        _write_card(self.kdir, "2.md", id=2, status="todo", title="S1", type="story")
        _write_card(self.kdir, "3.md", id=3, status="todo", title="S2", type="story")
        _write_card(self.kdir, "4.md", id=4, status="todo", title="T1", type="task")
        _write_card(self.kdir, "5.md", id=5, status="todo", title="B1", type="bug")
        code, out, _ = _run("stats", "--format", "json",
                            "--kanban", str(self.kdir))
        self.assertEqual(code, 0)
        obj = json.loads(out)
        bt = obj["by_type"]
        self.assertEqual(bt["epic"], 1)
        self.assertEqual(bt["story"], 2)
        self.assertEqual(bt["task"], 1)
        self.assertEqual(bt["bug"], 1)
        self.assertEqual(bt["spike"], 0)


# -- archive inclusion ------------------------------------------------------- #


class AllFlag(_StatsTestBase):
    def test_archived_excluded_by_default(self) -> None:
        _write_card(self.kdir, "a.md", id=1, status="todo", title="A")
        _write_card(self.archived(), "old.md", id=2, status="done", title="Old",
                    started_at="2026-04-01T00:00:00Z",
                    done_at="2026-04-02T00:00:00Z")
        code, out, _ = _run("stats", "--format", "json",
                            "--kanban", str(self.kdir))
        self.assertEqual(code, 0)
        obj = json.loads(out)
        # Archived done card should not appear in cycle time or throughput.
        self.assertEqual(obj["cycle_time"]["n"], 0)
        self.assertEqual(obj["throughput"]["last_30_days"], 0)

    def test_all_includes_archived_in_metrics(self) -> None:
        _write_card(self.kdir, "a.md", id=1, status="todo", title="A")
        _write_card(self.archived(), "old.md", id=2, status="done", title="Old",
                    started_at="2026-04-30T00:00:00Z",
                    done_at="2026-05-01T00:00:00Z")
        code, out, _ = _run("stats", "--all", "--format", "json",
                            "--kanban", str(self.kdir))
        self.assertEqual(code, 0)
        obj = json.loads(out)
        self.assertEqual(obj["cycle_time"]["n"], 1)
        self.assertEqual(obj["throughput"]["last_7_days"], 1)


# -- json round-trip --------------------------------------------------------- #


class JsonOutput(_StatsTestBase):
    def test_json_format_round_trips(self) -> None:
        _write_card(self.kdir, "a.md", id=1, status="doing", title="A",
                    started_at="2026-05-01T00:00:00Z")
        _write_card(self.kdir, "b.md", id=2, status="done", title="B",
                    started_at="2026-04-30T00:00:00Z",
                    done_at="2026-05-01T00:00:00Z")
        code, out, _ = _run("stats", "--format", "json",
                            "--kanban", str(self.kdir))
        self.assertEqual(code, 0)
        obj = json.loads(out)
        # Required top-level keys present in the documented shape.
        for key in ("counts", "wip", "cycle_time", "throughput", "by_type"):
            self.assertIn(key, obj)
        # WIP entry has at least id + title.
        self.assertTrue(obj["wip"])
        wip0 = obj["wip"][0]
        self.assertIn("id", wip0)
        self.assertIn("title", wip0)


class CliExit(_StatsTestBase):
    def test_invalid_format_exits_1(self) -> None:
        code, _out, err = _run("stats", "--format", "yaml",
                               "--kanban", str(self.kdir))
        self.assertEqual(code, 2)  # argparse choice rejection -> SystemExit(2)
        self.assertTrue(err)

    def test_missing_dir_exits_1(self) -> None:
        code, _out, err = _run("stats", "--kanban", str(self.tmp_path / "nope"))
        self.assertEqual(code, 1)
        self.assertIn("error", err.lower())


if __name__ == "__main__":
    unittest.main()
