"""Tests for `kanban split <id>` — the story-splitting helper.

The split subcommand assists Claude in breaking a story into smaller cards. It
operates in three modes:

  1. No --pattern → print the full reference doc (splitting-patterns.md) and
     instruct the user to re-run with --pattern X.
  2. --pattern X → print only that pattern's section plus a starter template
     with N empty child task headings (N defaults to 3).
  3. --into N --commit → actually create N empty child cards (status=backlog,
     type=task, parent_id=<id>, titles "<parent> — part K").

Reference doc lives at
`skills/kanban-ai/references/splitting-patterns.md` and is loaded via a path
resolved relative to `kanban_ai/cli.py`.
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
from kanban_ai.store import Store


def _run(*argv: str) -> tuple[int, str, str]:
    out_buf, err_buf = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
        try:
            code = cli.main(list(argv))
        except SystemExit as e:
            code = int(e.code) if e.code is not None else 0
    return code, out_buf.getvalue(), err_buf.getvalue()


# All ten patterns the reference doc must cover. Match-case insensitive.
PATTERN_NAMES = (
    "workflow",
    "rules",
    "happy",        # happy / unhappy path
    "data",         # variations in data
    "interfaces",
    "performance",
    "operations",
    "criteria",     # acceptance criteria
    "spike",
    "roles",
)


class _SplitTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        self.kdir = self.tmp_path / "kanban"
        self.kdir.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _make_story(self, **overrides) -> Card:
        kw = dict(
            id=1,
            status="backlog",
            title="Login flow",
            type="story",
        )
        kw.update(overrides)
        c = Card(**kw)
        Store(self.kdir).save_new(c, slug_hint="login-flow")
        return c


# --------------------------------------------------------------- reference doc --


class ReferenceDocTests(unittest.TestCase):
    def test_reference_file_exists(self) -> None:
        ref = (Path(cli.__file__).parent.parent.parent
               / "references" / "splitting-patterns.md")
        self.assertTrue(ref.exists(), f"missing: {ref}")

    def test_reference_covers_all_ten_patterns(self) -> None:
        ref = (Path(cli.__file__).parent.parent.parent
               / "references" / "splitting-patterns.md")
        text = ref.read_text(encoding="utf-8").lower()
        for name in PATTERN_NAMES:
            self.assertIn(name, text, f"pattern {name!r} not mentioned")

    def test_reference_cites_sources(self) -> None:
        ref = (Path(cli.__file__).parent.parent.parent
               / "references" / "splitting-patterns.md")
        text = ref.read_text(encoding="utf-8")
        # Must cite the three required URLs.
        self.assertIn("humanizingwork.com", text)
        self.assertIn("mountaingoatsoftware.com", text)
        self.assertIn("agilealliance.org", text)


# ------------------------------------------------------------------ no --pattern


class SplitListsAllPatterns(_SplitTestBase):
    def test_without_pattern_prints_full_reference(self) -> None:
        self._make_story()
        code, out, err = _run("split", "1", "--kanban", str(self.kdir))
        self.assertEqual(code, 0, err)
        text = out.lower()
        for name in PATTERN_NAMES:
            self.assertIn(name, text, f"pattern {name!r} missing from listing")
        # Should instruct the user how to proceed.
        self.assertIn("--pattern", out)


# ------------------------------------------------------------ single --pattern


class SplitWithPatternPrintsSection(_SplitTestBase):
    def test_pattern_workflow_prints_only_that_section(self) -> None:
        self._make_story()
        code, out, err = _run("split", "1", "--pattern", "workflow",
                              "--kanban", str(self.kdir))
        self.assertEqual(code, 0, err)
        self.assertIn("workflow", out.lower())
        # A starter template with 3 empty child task headings (default N=3).
        # Headings look like `### Part 1` / `### Part 2` / `### Part 3` (the
        # exact heading style is up to the implementation, but we expect three
        # numbered placeholders).
        self.assertGreaterEqual(out.count("1"), 1)
        self.assertGreaterEqual(out.count("2"), 1)
        self.assertGreaterEqual(out.count("3"), 1)

    def test_pattern_with_into_overrides_default_N(self) -> None:
        self._make_story()
        code, out, _ = _run("split", "1", "--pattern", "workflow", "--into", "5",
                            "--kanban", str(self.kdir))
        self.assertEqual(code, 0)
        # Five numbered placeholders.
        for i in range(1, 6):
            self.assertIn(str(i), out)

    def test_invalid_pattern_exits_1(self) -> None:
        self._make_story()
        code, _out, err = _run("split", "1", "--pattern", "no-such-pattern",
                               "--kanban", str(self.kdir))
        self.assertEqual(code, 1)
        self.assertIn("error", err.lower())


# ---------------------------------------------------------- non-story warning --


class SplitOnNonStoryWarns(_SplitTestBase):
    def test_split_on_task_warns_but_continues(self) -> None:
        c = Card(id=1, status="backlog", title="Just a task", type="task")
        Store(self.kdir).save_new(c, slug_hint="just-a-task")
        code, out, err = _run("split", "1", "--pattern", "workflow",
                              "--kanban", str(self.kdir))
        self.assertEqual(code, 0, err)
        # Warning lives on stderr.
        self.assertIn("warn", err.lower())
        # Output still produced (template printed).
        self.assertIn("workflow", out.lower())


# --------------------------------------------------------- missing card / errors


class SplitErrors(_SplitTestBase):
    def test_missing_card_exits_1(self) -> None:
        code, _out, err = _run("split", "999", "--kanban", str(self.kdir))
        self.assertEqual(code, 1)
        self.assertIn("error", err.lower())

    def test_into_without_commit_does_not_create_files(self) -> None:
        self._make_story()
        before = sorted(p.name for p in self.kdir.glob("*.md"))
        code, out, err = _run("split", "1", "--pattern", "workflow", "--into", "3",
                              "--kanban", str(self.kdir))
        self.assertEqual(code, 0, err)
        after = sorted(p.name for p in self.kdir.glob("*.md"))
        self.assertEqual(before, after)
        # Output should be informational about what *would* happen.
        self.assertIn("would", out.lower())


# ---------------------------------------------------------------- --commit --


class SplitCommit(_SplitTestBase):
    def test_into_3_commit_creates_three_children(self) -> None:
        self._make_story()
        code, out, err = _run(
            "split", "1", "--pattern", "workflow", "--into", "3", "--commit",
            "--kanban", str(self.kdir),
        )
        self.assertEqual(code, 0, err)
        store = Store(self.kdir)
        children = list(store.children_of(1))
        self.assertEqual(len(children), 3)
        for child in children:
            self.assertEqual(child.parent_id, 1)
            self.assertEqual(child.status, "backlog")
            self.assertEqual(child.type, "task")
            # Title pattern: "Login flow — part N"
            self.assertIn("part", child.title.lower())
            self.assertIn("Login flow", child.title)
        # Output mentions each created path.
        for child in children:
            self.assertIn(str(child.path.name), out)

    def test_commit_assigns_distinct_sequential_ids(self) -> None:
        self._make_story()
        _run("split", "1", "--pattern", "workflow", "--into", "4", "--commit",
             "--kanban", str(self.kdir))
        store = Store(self.kdir)
        ids = sorted(c.id for c in store.children_of(1))
        # Parent is #1, children should be #2..#5.
        self.assertEqual(ids, [2, 3, 4, 5])

    def test_concurrent_commits_assign_unique_ids(self) -> None:
        # Two concurrent split-commits on different parents must not collide
        # on child ids (id_lock guarantees serialised allocation).
        self._make_story(id=1)
        c2 = Card(id=2, status="backlog", title="Other story", type="story")
        Store(self.kdir).save_new(c2, slug_hint="other-story")

        results: list[int] = []
        rlock = threading.Lock()

        def worker(parent: int) -> None:
            out_buf, err_buf = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out_buf), \
                 contextlib.redirect_stderr(err_buf):
                code = cli.main([
                    "split", str(parent), "--pattern", "workflow",
                    "--into", "3", "--commit", "--kanban", str(self.kdir),
                ])
            with rlock:
                results.append(code)

        t1 = threading.Thread(target=worker, args=(1,))
        t2 = threading.Thread(target=worker, args=(2,))
        t1.start(); t2.start(); t1.join(timeout=15); t2.join(timeout=15)

        self.assertEqual(results.count(0), 2, results)
        # Collect every id on disk; expect 2 parents + 6 children = 8 unique.
        ids = []
        for p in self.kdir.glob("*.md"):
            if p.name.startswith("."):
                continue
            text = p.read_text()
            m = re.search(r"^id:\s*(\d+)\s*$", text, re.MULTILINE)
            self.assertIsNotNone(m)
            ids.append(int(m.group(1)))
        self.assertEqual(sorted(ids), list(range(1, 9)),
                         f"expected unique ids 1..8, got {sorted(ids)}")


if __name__ == "__main__":
    unittest.main()
