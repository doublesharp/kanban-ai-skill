"""Tests for `kanban lint` — INVEST/DoR/placeholder checks (advisory)."""
from __future__ import annotations

import contextlib
import io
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


CLEAN_BODY = """
# Sample Card

## Description
A reasonably detailed description that easily clears the 80-char threshold so the
Estimable check stays quiet on this card.

**Acceptance:** the obvious thing happens.

## Narrative
- 2026-05-01T00:00:00Z: created. (by @claude)
"""


class _LintTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        self.kdir = self.tmp_path / "kanban"
        self.kdir.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def archived(self) -> Path:
        d = self.kdir / "archived"
        d.mkdir(exist_ok=True)
        return d


# -- 1. forbidden placeholders ----------------------------------------------- #


class ForbiddenPlaceholders(_LintTestBase):
    def test_clean_card_passes(self) -> None:
        _write_card(self.kdir, "a.md", id=1, status="todo", title="Clean",
                    body=CLEAN_BODY)
        code, out, _ = _run("lint", "--kanban", str(self.kdir))
        self.assertEqual(code, 0, out)
        self.assertIn("0 warning", out)

    def test_tbd_caught(self) -> None:
        body = ("\n# Card\n\n## Description\n"
                "This task: TBD\n\n**Acceptance:** ok.\n")
        _write_card(self.kdir, "a.md", id=1, status="todo", title="Card",
                    body=body)
        code, out, _ = _run("lint", "--kanban", str(self.kdir))
        self.assertEqual(code, 1)
        self.assertIn("WARN:", out)
        self.assertIn("TBD", out)

    def test_etc_at_end_of_line_caught(self) -> None:
        body = ("\n# Card\n\n## Description\n"
                "Process A, B, etc.\n\n**Acceptance:** done.\n")
        _write_card(self.kdir, "a.md", id=1, status="todo", title="Card",
                    body=body)
        code, out, _ = _run("lint", "--kanban", str(self.kdir))
        self.assertEqual(code, 1)
        self.assertIn("WARN:", out)
        # The match string for `etc.` should reference it.
        self.assertIn("etc", out.lower())

    def test_case_insensitive_match(self) -> None:
        body = ("\n# Card\n\n## Description\n"
                "Detail to FILL IN soon. " + ("x " * 20) + "\n\n"
                "**Acceptance:** done.\n")
        _write_card(self.kdir, "a.md", id=1, status="todo", title="Card",
                    body=body)
        code, out, _ = _run("lint", "--kanban", str(self.kdir))
        self.assertEqual(code, 1)
        self.assertIn("fill in", out.lower())

    def test_line_number_reported(self) -> None:
        body = ("\n# Card\n\n## Description\n"
                "line two\n"
                "TBD here\n\n**Acceptance:** done.\n")
        _write_card(self.kdir, "a.md", id=1, status="todo", title="Card",
                    body=body)
        code, out, _ = _run("lint", "--kanban", str(self.kdir))
        self.assertEqual(code, 1)
        # Output should contain a `:N:` line-number reference.
        import re
        self.assertRegex(out, r"a\.md:\d+:")


# -- 2. missing acceptance criteria ----------------------------------------- #


class MissingAcceptance(_LintTestBase):
    def test_todo_without_acceptance_warned(self) -> None:
        body = ("\n# Card\n\n## Description\n"
                "Detail enough to clear the estimable threshold easily — "
                "more than eighty characters here.\n")
        _write_card(self.kdir, "a.md", id=1, status="todo", title="Card",
                    body=body)
        code, out, _ = _run("lint", "--kanban", str(self.kdir))
        self.assertEqual(code, 1)
        self.assertIn("acceptance", out.lower())

    def test_backlog_without_acceptance_not_warned_for_acceptance(self) -> None:
        body = ("\n# Card\n\n## Description\n"
                "Detail enough to clear the estimable threshold easily — "
                "more than eighty characters here.\n")
        _write_card(self.kdir, "a.md", id=1, status="backlog", title="Card",
                    body=body)
        code, out, _ = _run("lint", "--kanban", str(self.kdir))
        # backlog cards skip the acceptance check.
        # Output may contain warnings about other things but NOT acceptance.
        self.assertNotIn("missing acceptance", out.lower())

    def test_acceptance_header_form_accepted(self) -> None:
        body = ("\n# Card\n\n## Description\n"
                "Detail enough to clear the estimable threshold easily — "
                "more than eighty characters here.\n\n"
                "## Acceptance\n- thing happens.\n")
        _write_card(self.kdir, "a.md", id=1, status="todo", title="Card",
                    body=body)
        code, out, _ = _run("lint", "--kanban", str(self.kdir))
        self.assertNotIn("missing acceptance", out.lower())

    def test_epic_skipped(self) -> None:
        body = ("\n# Epic\n\n## Description\n"
                "Detail enough to clear the estimable threshold easily — "
                "more than eighty characters here.\n")
        _write_card(self.kdir, "a.md", id=1, status="todo", title="Epic",
                    body=body, type="epic")
        code, out, _ = _run("lint", "--kanban", str(self.kdir))
        self.assertNotIn("missing acceptance", out.lower())


# -- 3. missing verification on done ---------------------------------------- #


class MissingVerification(_LintTestBase):
    def test_done_without_verification_warned(self) -> None:
        body = (
            "\n# Card\n\n## Description\n"
            "Detail enough to clear the estimable threshold easily — "
            "more than eighty characters here.\n\n"
            "**Acceptance:** ok.\n\n"
            "## Narrative\n"
            "- 2026-05-01T00:00:00Z: moved todo -> done. (by @claude)\n"
        )
        _write_card(self.kdir, "a.md", id=1, status="done", title="Card",
                    body=body, started_at="2026-05-01T00:00:00Z",
                    done_at="2026-05-01T01:00:00Z")
        code, out, _ = _run("lint", "--kanban", str(self.kdir))
        self.assertEqual(code, 1)
        self.assertIn("verification", out.lower())

    def test_done_with_verified_word_passes(self) -> None:
        body = (
            "\n# Card\n\n## Description\n"
            "Detail enough to clear the estimable threshold easily — "
            "more than eighty characters here.\n\n"
            "**Acceptance:** ok.\n\n"
            "## Narrative\n"
            "- 2026-05-01T00:00:00Z: moved todo -> done. (by @claude)\n"
            "- 2026-05-01T01:00:00Z: verified, all tests passed. (by @claude)\n"
        )
        _write_card(self.kdir, "a.md", id=1, status="done", title="Card",
                    body=body, started_at="2026-05-01T00:00:00Z",
                    done_at="2026-05-01T01:00:00Z")
        code, out, _ = _run("lint", "--kanban", str(self.kdir))
        self.assertNotIn("verification", out.lower())


# -- 4. INVEST flags -------------------------------------------------------- #


class InvestFlags(_LintTestBase):
    def test_too_many_blockers_flagged(self) -> None:
        body = ("\n# Card\n\n## Description\n"
                "Detail enough to clear the estimable threshold easily — "
                "more than eighty characters here.\n\n"
                "**Acceptance:** ok.\n")
        _write_card(self.kdir, "a.md", id=1, status="todo", title="Card",
                    body=body, blocked_by=[10, 11, 12, 13])
        code, out, _ = _run("lint", "--kanban", str(self.kdir))
        self.assertEqual(code, 1)
        self.assertIn("blocked_by", out.lower())

    def test_short_body_without_acceptance_flagged_estimable(self) -> None:
        body = "\n# Card\nshort.\n"  # < 80 chars, no acceptance
        _write_card(self.kdir, "a.md", id=1, status="todo", title="Card",
                    body=body)
        code, out, _ = _run("lint", "--kanban", str(self.kdir))
        self.assertEqual(code, 1)
        # Should mention "more detail" or "estimable" or "short".
        text = out.lower()
        self.assertTrue(
            any(token in text for token in ("more detail", "estimable", "short")),
            f"expected estimable hint in: {out}",
        )

    def test_huge_body_flagged_small(self) -> None:
        # > 4000 chars triggers Small.
        body = ("\n# Card\n\n## Description\n"
                + ("x " * 2500) + "\n\n**Acceptance:** ok.\n")
        _write_card(self.kdir, "a.md", id=1, status="todo", title="Card",
                    body=body)
        code, out, _ = _run("lint", "--kanban", str(self.kdir))
        self.assertEqual(code, 1)
        self.assertTrue(
            any(t in out.lower() for t in ("split", "small", "too large")),
            f"expected small hint in: {out}",
        )

    def test_too_many_acceptance_bullets_flagged_small(self) -> None:
        body = (
            "\n# Card\n\n## Description\n"
            "Detail enough to clear the estimable threshold easily — "
            "more than eighty characters here.\n\n"
            "## Acceptance\n"
            + "".join(f"- bullet {i}\n" for i in range(10))
        )
        _write_card(self.kdir, "a.md", id=1, status="todo", title="Card",
                    body=body)
        code, out, _ = _run("lint", "--kanban", str(self.kdir))
        self.assertEqual(code, 1)
        self.assertTrue(
            any(t in out.lower() for t in ("split", "small", "too many")),
            f"expected small hint in: {out}",
        )


# -- 5. plan-only checks ---------------------------------------------------- #


class PlanLint(_LintTestBase):
    PLAN_OK = """\
---
plan_id: 2026-05-02-clean
goal: clean plan
---

# Clean Plan

## Tasks

### 1. First task
**Files:** a.py
**Acceptance:** does the thing.

### 2. Second task
**Files:** b.py
**Acceptance:** another thing.
"""

    PLAN_MISSING_ACCEPTANCE = """\
---
plan_id: 2026-05-02-bad
goal: bad plan
---

# Bad Plan

## Tasks

### 1. First task
**Files:** a.py
**Acceptance:** done.

### 2. Second task
**Files:** b.py

This task forgot acceptance entirely.
"""

    PLAN_DUPLICATE_NUMBER = """\
---
plan_id: 2026-05-02-dup
goal: duplicate
---

# Dup Plan

## Tasks

### 1. First task
**Files:** a.py
**Acceptance:** ok.

### 1. Duplicate first task
**Files:** b.py
**Acceptance:** ok.
"""

    def _write_plan(self, text: str) -> Path:
        p = self.tmp_path / "plan.md"
        p.write_text(text, encoding="utf-8")
        return p

    def test_clean_plan_passes(self) -> None:
        plan = self._write_plan(self.PLAN_OK)
        code, out, _ = _run("lint", "--plan", str(plan), "--kanban", str(self.kdir))
        self.assertEqual(code, 0, out)

    def test_missing_acceptance_in_plan_caught(self) -> None:
        plan = self._write_plan(self.PLAN_MISSING_ACCEPTANCE)
        code, out, _ = _run("lint", "--plan", str(plan), "--kanban", str(self.kdir))
        self.assertEqual(code, 1)
        self.assertIn("Acceptance", out)

    def test_duplicate_task_number_caught(self) -> None:
        plan = self._write_plan(self.PLAN_DUPLICATE_NUMBER)
        code, out, _ = _run("lint", "--plan", str(plan), "--kanban", str(self.kdir))
        self.assertEqual(code, 1)
        self.assertTrue(
            any(t in out.lower() for t in ("duplicate", "share")),
            f"expected duplicate-number warning in: {out}",
        )


# -- 6. type/parent inconsistency ------------------------------------------- #


class TypeParentRules(_LintTestBase):
    def test_clean_tree_passes(self) -> None:
        # epic -> story -> task
        _write_card(self.kdir, "1.md", id=1, status="todo", title="E",
                    body=CLEAN_BODY, type="epic")
        _write_card(self.kdir, "2.md", id=2, status="todo", title="S",
                    body=CLEAN_BODY, type="story", parent_id=1)
        _write_card(self.kdir, "3.md", id=3, status="todo", title="T",
                    body=CLEAN_BODY, type="task", parent_id=2)
        code, out, _ = _run("lint", "--kanban", str(self.kdir))
        self.assertEqual(code, 0, out)

    def test_orphan_parent_id_flagged(self) -> None:
        _write_card(self.kdir, "child.md", id=1, status="todo", title="Child",
                    body=CLEAN_BODY, parent_id=999)
        code, out, _ = _run("lint", "--kanban", str(self.kdir))
        self.assertEqual(code, 1)
        self.assertTrue(
            any(t in out.lower() for t in ("parent", "999")),
            f"expected orphan-parent warning in: {out}",
        )

    def test_wrong_level_parent_flagged(self) -> None:
        # Story whose parent is a task (must be epic).
        _write_card(self.kdir, "1.md", id=1, status="todo", title="Task Parent",
                    body=CLEAN_BODY, type="task")
        _write_card(self.kdir, "2.md", id=2, status="todo", title="Story Child",
                    body=CLEAN_BODY, type="story", parent_id=1)
        code, out, _ = _run("lint", "--kanban", str(self.kdir))
        self.assertEqual(code, 1)
        self.assertIn("parent", out.lower())


# -- output controls -------------------------------------------------------- #


class OutputControls(_LintTestBase):
    def test_quiet_mode_only_summary(self) -> None:
        body = ("\n# Card\n\n## Description\n"
                "TBD here\n\n**Acceptance:** ok.\n")
        _write_card(self.kdir, "a.md", id=1, status="todo", title="Card",
                    body=body)
        code, out, _ = _run("lint", "--quiet", "--kanban", str(self.kdir))
        self.assertEqual(code, 1)
        # No per-finding WARN lines in quiet mode.
        self.assertNotIn("WARN:", out)
        # Summary stays.
        self.assertIn("warning", out.lower())

    def test_card_filter_to_one_id(self) -> None:
        # Two dirty cards. Filter to #1 — only one warning.
        body = ("\n# Card\n\n## Description\n"
                "TBD here\n\n**Acceptance:** ok.\n")
        _write_card(self.kdir, "a.md", id=1, status="todo", title="A", body=body)
        _write_card(self.kdir, "b.md", id=2, status="todo", title="B", body=body)
        code, out, _ = _run("lint", "--card", "1", "--kanban", str(self.kdir))
        self.assertEqual(code, 1)
        # b.md's warnings should not appear.
        self.assertNotIn("b.md", out)
        self.assertIn("a.md", out)

    def test_clean_board_exits_zero(self) -> None:
        _write_card(self.kdir, "a.md", id=1, status="todo", title="Clean",
                    body=CLEAN_BODY)
        code, out, _ = _run("lint", "--kanban", str(self.kdir))
        self.assertEqual(code, 0, out)
        self.assertIn("0 warning", out)

    def test_dirty_board_exits_one(self) -> None:
        body = ("\n# Card\n\n## Description\n"
                "TBD\n\n**Acceptance:** ok.\n")
        _write_card(self.kdir, "a.md", id=1, status="todo", title="C", body=body)
        code, _out, _ = _run("lint", "--kanban", str(self.kdir))
        self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
