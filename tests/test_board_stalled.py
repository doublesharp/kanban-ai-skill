"""Tests for `kanban board --stalled`.

Filters the board view to only `doing` cards started >= N days ago.
"""
from __future__ import annotations

import contextlib
import datetime
import io
import tempfile
import unittest
from pathlib import Path

from kanban_ai import cli
from kanban_ai.card import Card


def _run(*argv: str) -> tuple[int, str, str]:
    out_buf, err_buf = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
        try:
            code = cli.main(list(argv))
        except SystemExit as e:
            code = int(e.code) if e.code is not None else 0
    return code, out_buf.getvalue(), err_buf.getvalue()


def _write_card(kdir: Path, name: str, **kwargs) -> Path:
    c = Card(**kwargs)
    p = kdir / name
    p.write_text(c.dump(), encoding="utf-8")
    return p


def _ts_ago(days: float) -> str:
    """ISO-Z timestamp `days` days before now."""
    dt = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=days)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


class _StalledBase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        self.kdir = self.tmp_path / "kanban"
        self.kdir.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()


class BoardStalledTests(_StalledBase):
    def test_doing_card_started_long_ago_appears(self) -> None:
        _write_card(self.kdir, "a.md", id=3, status="doing",
                    started_at=_ts_ago(4), title="Old Doing")
        code, out, err = _run("board", "--stalled", "--kanban", str(self.kdir))
        self.assertEqual(code, 0, err)
        self.assertIn("STALLED", out)
        self.assertIn("#3", out)
        self.assertIn("Old Doing", out)

    def test_doing_card_started_recently_does_not_appear(self) -> None:
        _write_card(self.kdir, "a.md", id=1, status="doing",
                    started_at=_ts_ago(0.1), title="Fresh Doing")
        code, out, err = _run("board", "--stalled", "--kanban", str(self.kdir))
        self.assertEqual(code, 0, err)
        self.assertNotIn("Fresh Doing", out)
        self.assertIn("(no stalled cards)", out)

    def test_non_doing_card_never_appears(self) -> None:
        _write_card(self.kdir, "a.md", id=1, status="todo", title="Not Doing")
        _write_card(self.kdir, "b.md", id=2, status="done",
                    started_at=_ts_ago(10), title="Already Done")
        code, out, err = _run("board", "--stalled", "--kanban", str(self.kdir))
        self.assertEqual(code, 0, err)
        self.assertNotIn("Not Doing", out)
        self.assertNotIn("Already Done", out)

    def test_doing_card_without_started_at_does_not_appear(self) -> None:
        _write_card(self.kdir, "a.md", id=1, status="doing", title="No Start")
        code, out, err = _run("board", "--stalled", "--kanban", str(self.kdir))
        self.assertEqual(code, 0, err)
        self.assertNotIn("No Start", out)
        self.assertIn("(no stalled cards)", out)

    def test_empty_result_prints_no_stalled_marker(self) -> None:
        _write_card(self.kdir, "a.md", id=1, status="todo", title="Just Todo")
        code, out, err = _run("board", "--stalled", "--kanban", str(self.kdir))
        self.assertEqual(code, 0, err)
        self.assertIn("(no stalled cards)", out)

    def test_stalled_days_threshold_respected(self) -> None:
        _write_card(self.kdir, "a.md", id=1, status="doing",
                    started_at=_ts_ago(4), title="Four Day Old")
        # 7-day threshold filters out a 4-day-old card.
        code, out, err = _run("board", "--stalled", "--stalled-days", "7",
                              "--kanban", str(self.kdir))
        self.assertEqual(code, 0, err)
        self.assertNotIn("Four Day Old", out)

    def test_stalled_header_mentions_days(self) -> None:
        _write_card(self.kdir, "a.md", id=1, status="doing",
                    started_at=_ts_ago(2), title="Stalled One")
        code, out, err = _run("board", "--stalled", "--kanban", str(self.kdir))
        self.assertEqual(code, 0, err)
        self.assertIn("STALLED", out)
        # Header should reflect the threshold (default 1 day).
        self.assertIn("1", out)


if __name__ == "__main__":
    unittest.main()
