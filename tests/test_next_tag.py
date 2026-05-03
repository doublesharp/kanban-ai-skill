"""Tests for `kanban next --tag` filtering.

Extends `kanban next` to filter by exact (case-insensitive) tag match.
"""
from __future__ import annotations

import contextlib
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


class _NextTagBase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        self.kdir = self.tmp_path / "kanban"
        self.kdir.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()


class NextTagFilterTests(_NextTagBase):
    def test_tag_filter_returns_only_matching(self) -> None:
        _write_card(self.kdir, "a.md", id=1, status="todo",
                    tags=["backend"], title="Backend Card")
        _write_card(self.kdir, "b.md", id=2, status="todo",
                    tags=["frontend"], title="Frontend Card")
        code, out, err = _run("next", "--tag", "backend", "--format", "id",
                              "--kanban", str(self.kdir))
        self.assertEqual(code, 0, err)
        self.assertEqual(out.strip(), "1")

    def test_tag_match_is_exact_not_substring(self) -> None:
        _write_card(self.kdir, "a.md", id=1, status="todo",
                    tags=["back-end"], title="Hyphen")
        _write_card(self.kdir, "b.md", id=2, status="todo",
                    tags=["backend-only"], title="Suffixed")
        _write_card(self.kdir, "c.md", id=3, status="todo",
                    tags=["backend"], title="Real Backend")
        code, out, err = _run("next", "--tag", "backend", "--format", "id",
                              "--kanban", str(self.kdir))
        self.assertEqual(code, 0, err)
        self.assertEqual(out.strip(), "3")

    def test_tag_match_case_insensitive(self) -> None:
        _write_card(self.kdir, "a.md", id=1, status="todo",
                    tags=["BackEnd"], title="Mixed Case")
        code, out, err = _run("next", "--tag", "backend", "--format", "id",
                              "--kanban", str(self.kdir))
        self.assertEqual(code, 0, err)
        self.assertEqual(out.strip(), "1")

    def test_multiple_tags_default_or_semantics(self) -> None:
        _write_card(self.kdir, "a.md", id=1, status="todo",
                    tags=["backend"], title="Has Backend")
        _write_card(self.kdir, "b.md", id=2, status="todo",
                    tags=["ui"], title="Has UI")
        _write_card(self.kdir, "c.md", id=3, status="todo",
                    tags=["other"], title="Has Other")
        # OR-mode: card 1 or 2 is acceptable; 1 wins on id.
        code, out, err = _run(
            "next", "--tag", "backend", "--tag", "ui", "--format", "id",
            "--kanban", str(self.kdir),
        )
        self.assertEqual(code, 0, err)
        self.assertIn(out.strip(), {"1", "2"})

    def test_all_tags_requires_every_tag(self) -> None:
        _write_card(self.kdir, "a.md", id=1, status="todo",
                    tags=["backend"], title="Just Backend")
        _write_card(self.kdir, "b.md", id=2, status="todo",
                    tags=["backend", "ui"], title="Both Tags")
        _write_card(self.kdir, "c.md", id=3, status="todo",
                    tags=["ui"], title="Just UI")
        code, out, err = _run(
            "next", "--tag", "backend", "--tag", "ui", "--all-tags",
            "--format", "id", "--kanban", str(self.kdir),
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(out.strip(), "2")

    def test_combined_with_assignee_filter(self) -> None:
        _write_card(self.kdir, "a.md", id=1, status="todo",
                    tags=["backend"], assignee="@bob", title="Bob's Backend")
        _write_card(self.kdir, "b.md", id=2, status="todo",
                    tags=["backend"], title="Free Backend")
        # Without assignee filter, the unassigned id=2 wins.
        _, out, _ = _run("next", "--tag", "backend", "--format", "id",
                         "--kanban", str(self.kdir))
        self.assertEqual(out.strip(), "2")
        # With --assignee @bob, both eligible: id=1 wins (lower id).
        _, out, _ = _run("next", "--tag", "backend", "--assignee", "@bob",
                         "--format", "id", "--kanban", str(self.kdir))
        self.assertEqual(out.strip(), "1")

    def test_tag_filter_no_match_returns_empty_zero(self) -> None:
        _write_card(self.kdir, "a.md", id=1, status="todo",
                    tags=["backend"], title="X")
        code, out, err = _run("next", "--tag", "nope", "--format", "id",
                              "--kanban", str(self.kdir))
        self.assertEqual(code, 0, err)
        self.assertEqual(out.strip(), "")


if __name__ == "__main__":
    unittest.main()
