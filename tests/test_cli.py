"""Tests for kanban_ai.cli — the unified command-line entry point.

These port the behaviour contract previously defined by the bash scripts under
`skills/kanban-ai/scripts/` (view_board, next_ready, move_card, create_card,
validate, show_blocked, show_unblocks, search_by_tag, search_content,
list_tags, list_all_cards) into a single Python CLI surface.
"""
from __future__ import annotations

import contextlib
import io
import re
import tempfile
import threading
import unittest
from pathlib import Path

from kanban_ai import cli
from kanban_ai.card import Card


def _write_card(kdir: Path, name: str, **kwargs) -> Path:
    """Create a card in `kdir` named `name.md` via Card.dump()."""
    c = Card(**kwargs)
    path = kdir / name
    path.write_text(c.dump(), encoding="utf-8")
    return path


def _run(*argv: str) -> tuple[int, str, str]:
    """Invoke cli.main with `argv`, capturing stdout+stderr and returning (code, out, err)."""
    out_buf, err_buf = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
        try:
            code = cli.main(list(argv))
        except SystemExit as e:
            # argparse's --help/--version uses SystemExit; treat as the exit code.
            code = int(e.code) if e.code is not None else 0
    return code, out_buf.getvalue(), err_buf.getvalue()


class _CLITestBase(unittest.TestCase):
    """Common setUp/tearDown: a temp kanban dir."""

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


# --------------------------------------------------------------------- board --


class BoardTests(_CLITestBase):
    def test_board_groups_by_status_and_flags(self) -> None:
        _write_card(self.kdir, "a.md", id=1, status="backlog", title="Idea Card")
        _write_card(self.kdir, "b.md", id=2, status="todo", priority="High",
                    title="High Priority Todo")
        _write_card(self.kdir, "c.md", id=3, status="doing", blocked_by=[1, 2],
                    title="Doing With Blockers")
        _write_card(self.kdir, "d.md", id=4, status="done", title="Finished")

        code, out, err = _run("board", "--kanban", str(self.kdir))
        self.assertEqual(code, 0, err)
        # Each status header appears.
        for hdr in ("BACKLOG", "TODO", "DOING", "DONE"):
            self.assertIn(hdr, out)
        # Items appear under their column.
        self.assertIn("#1 Idea Card", out)
        self.assertIn("#2 High Priority Todo [HIGH]", out)
        self.assertIn("#3 Doing With Blockers", out)
        self.assertIn("[blocked: 1, 2]", out)
        self.assertIn("#4 Finished", out)

    def test_board_excludes_archived_by_default(self) -> None:
        _write_card(self.kdir, "a.md", id=1, status="todo", title="Active One")
        _write_card(self.archived(), "b.md", id=2, status="done", title="Hidden")
        code, out, _ = _run("board", "--kanban", str(self.kdir))
        self.assertEqual(code, 0)
        self.assertIn("Active One", out)
        self.assertNotIn("Hidden", out)

    def test_board_all_includes_archived_with_marker(self) -> None:
        _write_card(self.kdir, "a.md", id=1, status="todo", title="Active")
        _write_card(self.archived(), "b.md", id=2, status="done", title="Older")
        code, out, _ = _run("board", "--all", "--kanban", str(self.kdir))
        self.assertEqual(code, 0)
        self.assertIn("Older", out)
        self.assertIn("[archived]", out)

    def test_board_empty_columns_show_empty_marker(self) -> None:
        code, out, _ = _run("board", "--kanban", str(self.kdir))
        self.assertEqual(code, 0)
        self.assertGreaterEqual(out.count("(empty)"), 4)

    def test_board_sorts_by_id_within_column(self) -> None:
        _write_card(self.kdir, "z.md", id=10, status="todo", title="Ten")
        _write_card(self.kdir, "a.md", id=2, status="todo", title="Two")
        code, out, _ = _run("board", "--kanban", str(self.kdir))
        self.assertEqual(code, 0)
        # #2 must appear before #10 in output text.
        self.assertLess(out.find("#2 Two"), out.find("#10 Ten"))

    def test_board_missing_dir_exits_1(self) -> None:
        code, _out, err = _run("board", "--kanban", str(self.tmp_path / "nope"))
        self.assertEqual(code, 1)
        self.assertIn("error", err.lower())


# ---------------------------------------------------------------------- next --


class NextTests(_CLITestBase):
    def test_high_priority_wins(self) -> None:
        _write_card(self.kdir, "n.md", id=1, status="todo", title="Normal")
        _write_card(self.kdir, "h.md", id=2, status="todo", priority="High",
                    title="High Card")
        code, out, _ = _run("next", "--format", "id", "--kanban", str(self.kdir))
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), "2")

    def test_skips_blocked_cards(self) -> None:
        _write_card(self.kdir, "b.md", id=1, status="todo", title="Blocker")
        _write_card(self.kdir, "x.md", id=2, status="todo", priority="High",
                    blocked_by=[1], title="Blocked High")
        _write_card(self.kdir, "f.md", id=3, status="todo", title="Free Normal")
        code, out, _ = _run("next", "--format", "id", "--kanban", str(self.kdir))
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), "1")

    def test_assignee_filter_includes_unassigned(self) -> None:
        _write_card(self.kdir, "a.md", id=1, status="todo", priority="High",
                    assignee="@bob", title="Bob's Task")
        _write_card(self.kdir, "u.md", id=2, status="todo", title="Unassigned")
        # No filter: skip the assigned one.
        _, out, _ = _run("next", "--format", "id", "--kanban", str(self.kdir))
        self.assertEqual(out.strip(), "2")
        # Filter to @bob: pick that one.
        _, out, _ = _run("next", "--assignee", "@bob", "--format", "id",
                         "--kanban", str(self.kdir))
        self.assertEqual(out.strip(), "1")

    def test_empty_when_nothing_eligible(self) -> None:
        _write_card(self.kdir, "d.md", id=1, status="doing", title="In Progress")
        code, out, _ = _run("next", "--kanban", str(self.kdir))
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), "")

    def test_excludes_archived(self) -> None:
        _write_card(self.archived(), "a.md", id=1, status="todo",
                    priority="High", title="Archived Ready")
        code, out, _ = _run("next", "--kanban", str(self.kdir))
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), "")

    def test_format_path(self) -> None:
        _write_card(self.kdir, "c.md", id=1, status="todo", title="C")
        code, out, _ = _run("next", "--format", "path", "--kanban", str(self.kdir))
        self.assertEqual(code, 0)
        self.assertIn("c.md", out.strip())

    def test_format_json(self) -> None:
        _write_card(self.kdir, "j.md", id=4, status="todo", title="J")
        code, out, _ = _run("next", "--format", "json", "--kanban", str(self.kdir))
        self.assertEqual(code, 0)
        import json
        obj = json.loads(out.strip())
        self.assertEqual(obj["id"], 4)
        self.assertEqual(obj["title"], "J")
        self.assertIn("path", obj)


# ---------------------------------------------------------------------- move --


class MoveTests(_CLITestBase):
    def test_basic_move_updates_status_and_appends_narrative(self) -> None:
        path = _write_card(self.kdir, "a.md", id=1, status="backlog", title="X")
        code, _out, err = _run("move", "1", "todo", "--kanban", str(self.kdir))
        self.assertEqual(code, 0, err)
        text = path.read_text()
        self.assertIn("status: todo", text)
        self.assertIn("## Narrative", text)
        self.assertIn("backlog", text)
        self.assertIn("todo", text)

    def test_move_to_doing_blocked_exits_2(self) -> None:
        _write_card(self.kdir, "b.md", id=1, status="todo", title="Blocker")
        _write_card(self.kdir, "x.md", id=2, status="todo", blocked_by=[1],
                    title="Dependent")
        code, _out, err = _run("move", "2", "doing", "--kanban", str(self.kdir))
        self.assertEqual(code, 2)
        # Mention of unmet blocker(s).
        self.assertIn("1", err)
        # Dependent file unchanged on disk.
        text = (self.kdir / "x.md").read_text()
        self.assertIn("status: todo", text)

    def test_move_to_doing_stamps_started_at_once(self) -> None:
        path = _write_card(self.kdir, "a.md", id=1, status="todo", title="X")
        _run("move", "1", "doing", "--kanban", str(self.kdir))
        text1 = path.read_text()
        m = re.search(r"started_at:\s*(\S+)", text1)
        self.assertIsNotNone(m, f"started_at missing: {text1}")
        first_started = m.group(1)
        # Move out and back -- started_at must persist.
        _run("move", "1", "todo", "--kanban", str(self.kdir))
        _run("move", "1", "doing", "--kanban", str(self.kdir))
        text2 = path.read_text()
        m2 = re.search(r"started_at:\s*(\S+)", text2)
        self.assertIsNotNone(m2)
        self.assertEqual(m2.group(1), first_started)

    def test_move_to_done_stamps_done_at(self) -> None:
        path = _write_card(self.kdir, "a.md", id=1, status="doing", title="X")
        _run("move", "1", "done", "--kanban", str(self.kdir))
        text = path.read_text()
        self.assertRegex(text, r"done_at:\s*\d{4}-\d{2}-\d{2}T")

    def test_move_archive_moves_file(self) -> None:
        _write_card(self.kdir, "a.md", id=1, status="doing", title="X")
        code, _out, err = _run("move", "1", "done", "--archive",
                               "--kanban", str(self.kdir))
        self.assertEqual(code, 0, err)
        self.assertFalse((self.kdir / "a.md").exists())
        self.assertTrue((self.kdir / "archived" / "a.md").exists())

    def test_missing_card_exits_1(self) -> None:
        code, _out, err = _run("move", "999", "todo", "--kanban", str(self.kdir))
        self.assertEqual(code, 1)
        self.assertIn("error", err.lower())

    def test_invalid_status_exits_1(self) -> None:
        _write_card(self.kdir, "a.md", id=1, status="todo", title="X")
        code, _out, err = _run("move", "1", "archive", "--kanban", str(self.kdir))
        self.assertEqual(code, 1)
        self.assertIn("error", err.lower())

    def test_note_and_by_appear_in_narrative(self) -> None:
        path = _write_card(self.kdir, "a.md", id=1, status="backlog", title="X")
        _run("move", "1", "todo", "--note", "ready for grooming",
             "--by", "@matt", "--kanban", str(self.kdir))
        text = path.read_text()
        self.assertIn("ready for grooming", text)
        self.assertIn("(by @matt)", text)


# -------------------------------------------------------------------- create --


class CreateTests(_CLITestBase):
    def test_basic_create_writes_card(self) -> None:
        code, out, err = _run("create", "--title", "My First Card",
                              "--kanban", str(self.kdir))
        self.assertEqual(code, 0, err)
        self.assertIn("created", out)
        self.assertIn("#1", out)
        path = self.kdir / "my-first-card.md"
        self.assertTrue(path.exists(), f"missing: {path}")
        text = path.read_text()
        self.assertIn("id: 1", text)
        self.assertIn("status: backlog", text)
        self.assertIn("priority: Normal", text)
        self.assertIn("# My First Card", text)
        self.assertIn("## Narrative", text)
        self.assertIn("(by @claude)", text)

    def test_create_with_options(self) -> None:
        code, _out, err = _run(
            "create", "--title", "Full Card", "--status", "todo",
            "--priority", "High", "--assignee", "@alice",
            "--due", "2026-12-31", "--tags", "auth,backend",
            "--kanban", str(self.kdir),
        )
        self.assertEqual(code, 0, err)
        text = (self.kdir / "full-card.md").read_text()
        self.assertIn("status: todo", text)
        self.assertIn("priority: High", text)
        self.assertIn("assignee: \"@alice\"", text)
        self.assertIn("due_date: 2026-12-31", text)
        self.assertIn("tags: [auth, backend]", text)

    def test_create_collision_appends_suffix(self) -> None:
        # Pre-seed.
        _write_card(self.kdir, "same-title.md", id=1, status="backlog",
                    title="Same Title")
        code, _out, _err = _run("create", "--title", "Same Title",
                                "--kanban", str(self.kdir))
        self.assertEqual(code, 0)
        self.assertTrue((self.kdir / "same-title-2.md").exists())
        text = (self.kdir / "same-title-2.md").read_text()
        self.assertIn("id: 2", text)

    def test_create_invalid_title_with_newline_exits_1(self) -> None:
        code, _out, err = _run("create", "--title", "bad\nstatus: doing",
                               "--kanban", str(self.kdir))
        self.assertEqual(code, 1)
        self.assertIn("error", err.lower())

    def test_create_invalid_status_exits_1(self) -> None:
        code, _out, err = _run("create", "--title", "X", "--status", "archive",
                               "--kanban", str(self.kdir))
        self.assertEqual(code, 1)
        self.assertIn("error", err.lower())

    def test_create_invalid_due_date_exits_1(self) -> None:
        code, _out, err = _run("create", "--title", "X", "--due", "not-a-date",
                               "--kanban", str(self.kdir))
        self.assertEqual(code, 1)

    def test_create_concurrent_assigns_distinct_ids(self) -> None:
        n = 6
        errors: list[Exception] = []
        lock = threading.Lock()

        def worker(i: int) -> None:
            try:
                code = cli.main([
                    "create", "--title", f"Worker {i}",
                    "--kanban", str(self.kdir),
                ])
                with lock:
                    if code != 0:
                        errors.append(RuntimeError(f"worker {i} exit {code}"))
            except Exception as e:  # pragma: no cover
                with lock:
                    errors.append(e)

        # Single shared stdout/stderr swap so threads don't race the redirect.
        with contextlib.redirect_stdout(io.StringIO()), \
             contextlib.redirect_stderr(io.StringIO()):
            threads = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=15)

        self.assertEqual(errors, [])
        # Collect ids from generated files.
        ids = []
        for path in self.kdir.glob("*.md"):
            if path.name.startswith("."):
                continue
            text = path.read_text()
            m = re.search(r"^id:\s*(\d+)\s*$", text, re.MULTILINE)
            self.assertIsNotNone(m)
            ids.append(int(m.group(1)))
        ids.sort()
        self.assertEqual(ids, list(range(1, n + 1)),
                         f"expected unique ids 1..{n}, got {ids}")


# ------------------------------------------------------------------ validate --


class ValidateTests(_CLITestBase):
    def test_clean_board_exits_0(self) -> None:
        _write_card(self.kdir, "a.md", id=1, status="todo", title="A")
        code, out, _ = _run("validate", "--kanban", str(self.kdir))
        self.assertEqual(code, 0)
        self.assertIn("0 errors", out)

    def test_duplicate_ids_detected(self) -> None:
        # Two physically distinct files sharing one id.
        (self.kdir / "a.md").write_text(
            "---\nid: 1\nstatus: todo\n---\n# A\n", encoding="utf-8")
        (self.kdir / "b.md").write_text(
            "---\nid: 1\nstatus: backlog\n---\n# B\n", encoding="utf-8")
        code, out, _ = _run("validate", "--kanban", str(self.kdir))
        self.assertEqual(code, 1)
        self.assertIn("ERROR", out)
        self.assertIn("duplicate", out.lower())

    def test_doing_with_unfinished_blocker(self) -> None:
        _write_card(self.kdir, "b.md", id=1, status="todo", title="Blocker")
        _write_card(self.kdir, "v.md", id=2, status="doing", blocked_by=[1],
                    title="Violator")
        code, out, _ = _run("validate", "--kanban", str(self.kdir))
        self.assertEqual(code, 1)
        self.assertIn("#2", out)

    def test_archived_non_done(self) -> None:
        _write_card(self.archived(), "x.md", id=1, status="todo",
                    title="Bad Archived")
        code, out, _ = _run("validate", "--kanban", str(self.kdir))
        self.assertEqual(code, 1)
        self.assertIn("archived", out.lower())

    def test_dangling_blocker(self) -> None:
        _write_card(self.kdir, "x.md", id=1, status="todo", blocked_by=[99],
                    title="Dangling")
        code, out, _ = _run("validate", "--kanban", str(self.kdir))
        self.assertEqual(code, 1)
        self.assertIn("99", out)

    def test_cycle_detection(self) -> None:
        _write_card(self.kdir, "a.md", id=1, status="todo", blocked_by=[2], title="A")
        _write_card(self.kdir, "b.md", id=2, status="todo", blocked_by=[1], title="B")
        code, out, _ = _run("validate", "--kanban", str(self.kdir))
        self.assertEqual(code, 1)
        self.assertIn("cycle", out.lower())

    def test_quiet_mode_only_summary(self) -> None:
        _write_card(self.kdir, "a.md", id=1, status="todo", title="A")
        code, out, _ = _run("validate", "--quiet", "--kanban", str(self.kdir))
        self.assertEqual(code, 0)
        self.assertIn("0 errors", out)
        # No per-line ERROR/WARN noise.
        self.assertNotIn("ERROR:", out)


# -------------------------------------------------------------------- search --


class SearchTests(_CLITestBase):
    def test_tag_search_is_exact_case_insensitive(self) -> None:
        _write_card(self.kdir, "a.md", id=1, status="todo", tags=["back", "ui"],
                    title="Has back tag")
        _write_card(self.kdir, "b.md", id=2, status="doing", tags=["backend"],
                    title="Has backend tag")
        _write_card(self.kdir, "c.md", id=3, status="backlog", tags=["BACK"],
                    title="Uppercase back")
        code, out, _ = _run("search", "back", "--tag", "back",
                            "--kanban", str(self.kdir))
        self.assertEqual(code, 0)
        self.assertIn("#1", out)
        self.assertIn("#3", out)
        # Substring-match must NOT trigger.
        self.assertNotIn("Has backend tag", out)

    def test_content_search_case_insensitive(self) -> None:
        _write_card(self.kdir, "a.md", id=1, status="todo",
                    body="\n# Body Match Card\nThis card mentions temporal in body.\n",
                    title="Body Match Card")
        _write_card(self.kdir, "b.md", id=2, status="doing",
                    tags=["temporal"], title="Frontmatter Match Card")
        _write_card(self.kdir, "c.md", id=3, status="backlog", title="Unrelated")
        _write_card(self.kdir, "d.md", id=4, status="todo",
                    body="\n# Mixed Case Test\nHas TEMPORAL caps.\n",
                    title="Mixed Case Test")
        code, out, _ = _run("search", "temporal", "--kanban", str(self.kdir))
        self.assertEqual(code, 0)
        self.assertIn("Body Match Card", out)
        self.assertIn("Frontmatter Match Card", out)
        self.assertIn("Mixed Case Test", out)
        self.assertNotIn("Unrelated", out)

    def test_search_no_matches_prints_message(self) -> None:
        _write_card(self.kdir, "a.md", id=1, status="todo", title="X")
        code, out, _ = _run("search", "wibblewobble", "--kanban", str(self.kdir))
        self.assertEqual(code, 0)
        self.assertIn("(no matches)", out)


# ---------------------------------------------------------------------- tags --


class TagsTests(_CLITestBase):
    def test_tag_histogram_sorted(self) -> None:
        _write_card(self.kdir, "a.md", id=1, status="todo",
                    tags=["backend", "ai"], title="A")
        _write_card(self.kdir, "b.md", id=2, status="todo",
                    tags=["backend", "ui"], title="B")
        _write_card(self.kdir, "c.md", id=3, status="doing",
                    tags=["backend"], title="C")
        _write_card(self.kdir, "d.md", id=4, status="doing",
                    tags=["ai", "ui"], title="D")
        code, out, _ = _run("tags", "--kanban", str(self.kdir))
        self.assertEqual(code, 0)
        # backend (3) -> ai (2) -> ui (2)
        i_backend = out.find("backend")
        i_ai = out.find("ai")
        i_ui = out.find("ui")
        self.assertLess(i_backend, i_ai)
        self.assertLess(i_ai, i_ui)
        self.assertRegex(out, r"\b3\s+backend\b")
        self.assertRegex(out, r"\b2\s+ai\b")
        self.assertRegex(out, r"\b2\s+ui\b")

    def test_tags_excludes_archived_by_default(self) -> None:
        _write_card(self.archived(), "f.md", id=1, status="done",
                    tags=["archived-only"], title="Old")
        code, out, _ = _run("tags", "--kanban", str(self.kdir))
        self.assertEqual(code, 0)
        self.assertNotIn("archived-only", out)

    def test_tags_all_includes_archived(self) -> None:
        _write_card(self.archived(), "f.md", id=1, status="done",
                    tags=["archived-only"], title="Old")
        code, out, _ = _run("tags", "--all", "--kanban", str(self.kdir))
        self.assertEqual(code, 0)
        self.assertIn("archived-only", out)


# ---------------------------------------------------------------------- list --


class ListTests(_CLITestBase):
    def test_pipe_format_with_header(self) -> None:
        _write_card(self.kdir, "z.md", id=10, status="doing", priority="High",
                    assignee="@claude code", blocked_by=[1, 3],
                    tags=["backend", "ai"], title="Tenth Card")
        _write_card(self.kdir, "a.md", id=2, status="backlog", title="Second Card")
        _write_card(self.kdir, "b.md", id=1, status="done", priority="Normal",
                    assignee="alice", tags=["ui"], title="First Card")
        code, out, _ = _run("list", "--kanban", str(self.kdir))
        self.assertEqual(code, 0)
        lines = [ln for ln in out.splitlines() if ln]
        self.assertEqual(lines[0], "# id|status|priority|assignee|blocked_by|tags|title")
        ids = [ln.split("|", 1)[0] for ln in lines[1:]]
        self.assertEqual(ids, ["1", "2", "10"])
        # Tenth card row exact match.
        self.assertIn("10|doing|High|@claude code|1,3|backend,ai|Tenth Card", out)
        # Empty fields render between pipes.
        self.assertIn("2|backlog|Normal||||Second Card", out)

    def test_no_header_omits_first_line(self) -> None:
        _write_card(self.kdir, "a.md", id=1, status="todo", title="A")
        code, out, _ = _run("list", "--no-header", "--kanban", str(self.kdir))
        self.assertEqual(code, 0)
        first = out.splitlines()[0]
        self.assertRegex(first, r"^\d+\|")
        self.assertFalse(first.startswith("#"))

    def test_list_escapes_pipe_in_title(self) -> None:
        # Titles with literal `|` get escaped to `\|` so machine consumers can
        # still split unambiguously.
        _write_card(self.kdir, "a.md", id=1, status="todo", title="Has|Pipe")
        code, out, _ = _run("list", "--no-header", "--kanban", str(self.kdir))
        self.assertEqual(code, 0)
        line = out.splitlines()[0]
        # The literal `|` in the title is escaped to `\|`; consumers split on
        # an UNescaped `|` and then unescape the trailing field.
        self.assertIn("\\|", line)
        self.assertNotIn("Has|Pipe", line)
        # And the escape MUST sit inside the title field (i.e. after the 6th
        # delimiter): the row should still parse as 7 columns when we split on
        # an unescaped `|`.
        parts = re.split(r"(?<!\\)\|", line)
        self.assertEqual(len(parts), 7, parts)
        self.assertEqual(parts[-1].replace("\\|", "|"), "Has|Pipe")


# ------------------------------------------------------------------ blocked  --


class BlockedTests(_CLITestBase):
    def test_blocked_lists_unfinished_and_dangling(self) -> None:
        _write_card(self.kdir, "a.md", id=1, status="done", title="Done Blocker")
        _write_card(self.kdir, "b.md", id=2, status="todo", title="Todo Blocker")
        _write_card(self.kdir, "c.md", id=3, status="doing", blocked_by=[1, 2],
                    title="Doing With Blockers")
        _write_card(self.kdir, "d.md", id=4, status="todo", blocked_by=[1],
                    title="Ready Now")
        _write_card(self.kdir, "e.md", id=5, status="todo", blocked_by=[99],
                    title="Dangling Blocker")
        _write_card(self.kdir, "f.md", id=6, status="todo", title="Not Blocked")
        code, out, _ = _run("blocked", "--kanban", str(self.kdir))
        self.assertEqual(code, 0)
        self.assertIn("#3", out)
        self.assertIn("#5", out)
        self.assertIn("#1 (done)", out)
        self.assertIn("#2 (todo)", out)
        self.assertIn("#99 (NOT FOUND)", out)
        self.assertNotIn("Ready Now", out)
        self.assertNotIn("Not Blocked", out)

    def test_blocked_no_matches(self) -> None:
        _write_card(self.kdir, "a.md", id=1, status="todo", title="X")
        code, out, _ = _run("blocked", "--kanban", str(self.kdir))
        self.assertEqual(code, 0)
        self.assertIn("(no matches)", out)


# ---------------------------------------------------------------- unblocks  --


class UnblocksTests(_CLITestBase):
    def setUp(self) -> None:
        super().setUp()
        # 1 blocks 2 and 3. 3 also depends on 4 (done). 5 blocked by 1 + 6.
        _write_card(self.kdir, "1.md", id=1, status="todo", title="One")
        _write_card(self.kdir, "2.md", id=2, status="todo", blocked_by=[1], title="Two")
        _write_card(self.kdir, "3.md", id=3, status="todo", blocked_by=[1, 4], title="Three")
        _write_card(self.kdir, "4.md", id=4, status="done", title="Four")
        _write_card(self.kdir, "5.md", id=5, status="todo", blocked_by=[1, 6], title="Five")
        _write_card(self.kdir, "6.md", id=6, status="todo", title="Six")

    def test_unblocks_single(self) -> None:
        code, out, _ = _run("unblocks", "1", "--kanban", str(self.kdir))
        self.assertEqual(code, 0)
        self.assertIn("#2", out)
        self.assertIn("#3", out)
        self.assertNotIn("#5", out)

    def test_unblocks_missing_card(self) -> None:
        code, _out, err = _run("unblocks", "999", "--kanban", str(self.kdir))
        self.assertEqual(code, 1)
        self.assertIn("error", err.lower())

    def test_unblocks_all(self) -> None:
        code, out, _ = _run("unblocks", "--all", "--kanban", str(self.kdir))
        self.assertEqual(code, 0)
        # Section for #1 should mention #2.
        self.assertIn("#1", out)
        self.assertIn("#2", out)


# ----------------------------------------------------------------------- help --


class HelpTests(_CLITestBase):
    def test_top_level_help(self) -> None:
        code, out, err = _run("--help")
        self.assertEqual(code, 0)
        text = out + err
        self.assertIn("usage", text.lower())

    def test_each_subcommand_help_exits_zero(self) -> None:
        for sub in (
            "board", "next", "blocked", "unblocks", "create", "move",
            "validate", "search", "tags", "list", "plan", "serve",
        ):
            code, out, err = _run(sub, "--help")
            self.assertEqual(code, 0, f"{sub} --help -> {code}\n{err}")
            text = (out + err).lower()
            self.assertIn("usage", text, f"{sub} --help missing usage")


# --------------------------------------------------------------- plan ingest --


def _has_plan_module() -> bool:
    try:
        import kanban_ai.plan  # noqa: F401
        return True
    except Exception:
        return False


@unittest.skipUnless(_has_plan_module(), "kanban_ai.plan not implemented yet")
class PlanIngestTests(_CLITestBase):
    PLAN = """\
---
plan_id: 2026-05-02-cli-test
goal: Demo plan
priority_default: Normal
tags_default: [demo]
---

# Demo Plan

## Tasks

### 1. First task
**Acceptance:** done.

### 2. Second task
**Depends:** 1
**Acceptance:** chained.
"""

    def _write_plan(self, text: str) -> Path:
        p = self.tmp_path / "plan.md"
        p.write_text(text, encoding="utf-8")
        return p

    def test_plan_ingest_creates_cards(self) -> None:
        plan = self._write_plan(self.PLAN)
        code, out, err = _run("plan", "ingest", str(plan),
                              "--kanban", str(self.kdir))
        self.assertEqual(code, 0, err)
        self.assertIn("created", out)
        # A summary line.
        self.assertRegex(out, r"\d+ created")

    def test_plan_ingest_dry_run(self) -> None:
        plan = self._write_plan(self.PLAN)
        code, out, err = _run("plan", "ingest", str(plan), "--dry-run",
                              "--kanban", str(self.kdir))
        self.assertEqual(code, 0, err)
        self.assertIn("would", out)
        # No cards on disk.
        self.assertEqual(list(self.kdir.glob("*.md")), [])

    def test_plan_ingest_idempotent(self) -> None:
        plan = self._write_plan(self.PLAN)
        _run("plan", "ingest", str(plan), "--kanban", str(self.kdir))
        n_first = len(list(self.kdir.glob("*.md")))
        code, out, _err = _run("plan", "ingest", str(plan),
                               "--kanban", str(self.kdir))
        self.assertEqual(code, 0)
        n_second = len(list(self.kdir.glob("*.md")))
        self.assertEqual(n_first, n_second, "second run created duplicate cards")
        self.assertRegex(out, r"\d+ skipped")


if __name__ == "__main__":
    unittest.main()
