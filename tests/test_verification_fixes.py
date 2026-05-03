"""Regression tests for the verification-report fixes.

Each test pins a behaviour the deep-dive report identified as broken; if any of
these starts failing, a fix has regressed.
"""
import contextlib
import io
import sys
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
        code = cli.main(list(argv))
    return code, out_buf.getvalue(), err_buf.getvalue()


class NarrativeAppendTests(unittest.TestCase):
    def test_appends_inside_narrative_when_followed_by_other_section(self):
        c = Card(
            id=1,
            status="todo",
            title="X",
            body=(
                "Body.\n\n"
                "## Narrative\n"
                "- 2026-01-01T00:00:00Z: created.\n\n"
                "## Concerns\n"
                "- legacy follow-up\n"
            ),
        )
        c.append_narrative("update", at="2026-05-03T10:00:00Z", by="@claude")

        # The new line lives BEFORE `## Concerns`, not after it.
        narr_idx = c.body.find("## Narrative")
        concerns_idx = c.body.find("## Concerns")
        new_idx = c.body.find("update")
        self.assertGreater(new_idx, narr_idx)
        self.assertLess(new_idx, concerns_idx)

        # Concerns section is still intact.
        self.assertIn("- legacy follow-up", c.body)
        # Original narrative entry preserved.
        self.assertIn("- 2026-01-01T00:00:00Z: created.", c.body)


class ArchivedMoveBackTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.kanban = Path(self.tmp.name) / "kanban"
        self.kanban.mkdir()
        # Create a card and archive it.
        store = Store(self.kanban)
        c = Card(id=1, status="done", title="archived card")
        store.save_new(c, slug_hint="x")
        store.archive(c)

    def tearDown(self):
        self.tmp.cleanup()

    def test_moving_archived_card_to_non_done_is_rejected(self):
        code, _, err = _run("move", "1", "todo", "--kanban", str(self.kanban))
        self.assertEqual(code, 1)
        self.assertIn("archived", err.lower())

    def test_moving_archived_card_to_done_is_allowed_noop(self):
        # Moving to done on a card already done+archived should not error.
        code, out, _ = _run("move", "1", "done", "--kanban", str(self.kanban))
        self.assertEqual(code, 0)


class ArchiveFlagOnNonDoneIsRejected(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.kanban = Path(self.tmp.name) / "kanban"
        self.kanban.mkdir()
        Store(self.kanban).save_new(
            Card(id=1, status="todo", title="X"), slug_hint="x"
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_archive_flag_with_non_done_status_errors(self):
        code, _, err = _run(
            "move", "1", "doing", "--archive", "--kanban", str(self.kanban)
        )
        self.assertEqual(code, 1)
        self.assertIn("--archive", err)


class CardLockTests(unittest.TestCase):
    """Two concurrent moves on the same card must not lose narrative entries."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.kanban = Path(self.tmp.name) / "kanban"
        self.kanban.mkdir()
        # Card in `todo`; we'll race two moves to `doing` (one will be a no-op).
        Store(self.kanban).save_new(
            Card(id=1, status="todo", title="X"), slug_hint="x"
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_concurrent_moves_serialise_via_card_lock(self):
        results: list[int] = []
        lock = threading.Lock()

        def worker(note: str) -> None:
            code, _, _ = _run(
                "move", "1", "doing", "--note", note, "--kanban", str(self.kanban)
            )
            with lock:
                results.append(code)

        t1 = threading.Thread(target=worker, args=("first",))
        t2 = threading.Thread(target=worker, args=("second",))
        t1.start(); t2.start(); t1.join(timeout=10); t2.join(timeout=10)

        self.assertEqual(len(results), 2)
        self.assertEqual(results.count(0), 2)

        # Both narrative entries (containing "first" and "second") survive.
        text = (self.kanban / "x.md").read_text()
        self.assertIn("first", text)
        self.assertIn("second", text)
        # Only one `## Narrative` header.
        self.assertEqual(text.count("## Narrative"), 1)


if __name__ == "__main__":
    unittest.main()
