"""Tests for the `kanban claim` subcommand.

Atomic claim of a card by an agent. Replaces the hand-rolled
read-check-write-reread pattern in role prompts.
"""
from __future__ import annotations

import contextlib
import io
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


def _write_card(kdir: Path, name: str, **kwargs) -> Path:
    c = Card(**kwargs)
    p = kdir / name
    p.write_text(c.dump(), encoding="utf-8")
    return p


class _ClaimBase(unittest.TestCase):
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


class ClaimBasicTests(_ClaimBase):
    def test_claim_sets_assignee_and_persists(self) -> None:
        path = _write_card(self.kdir, "a.md", id=1, status="todo", title="Card A")
        code, out, err = _run("claim", "1", "--kanban", str(self.kdir))
        self.assertEqual(code, 0, err)
        self.assertIn("claimed", out.lower())
        self.assertIn("#1", out)
        self.assertIn("@claude", out)
        text = path.read_text()
        self.assertIn('assignee: "@claude"', text)

    def test_claim_with_explicit_as(self) -> None:
        path = _write_card(self.kdir, "a.md", id=1, status="todo", title="Card A")
        code, out, err = _run("claim", "1", "--as", "@alice",
                              "--kanban", str(self.kdir))
        self.assertEqual(code, 0, err)
        self.assertIn("@alice", out)
        self.assertIn('assignee: "@alice"', path.read_text())

    def test_reclaim_by_same_agent_is_noop_success(self) -> None:
        _write_card(self.kdir, "a.md", id=1, status="todo", title="Card A")
        code, _out, err = _run("claim", "1", "--as", "@bob",
                               "--kanban", str(self.kdir))
        self.assertEqual(code, 0, err)
        # Re-claim by same agent.
        code2, _out2, err2 = _run("claim", "1", "--as", "@bob",
                                  "--kanban", str(self.kdir))
        self.assertEqual(code2, 0, err2)

    def test_claim_by_different_agent_when_already_claimed_exits_1(self) -> None:
        _write_card(self.kdir, "a.md", id=1, status="todo",
                    assignee="@alice", title="Card A")
        code, _out, err = _run("claim", "1", "--as", "@bob",
                               "--kanban", str(self.kdir))
        self.assertEqual(code, 1)
        self.assertIn("already claimed", err.lower())
        self.assertIn("@alice", err)
        self.assertIn("#1", err)

    def test_archived_card_cannot_be_claimed(self) -> None:
        # Build an archived card via Store.archive so paths align.
        store = Store(self.kdir)
        c = Card(id=1, status="done", title="Done thing")
        store.save_new(c, slug_hint="x")
        store.archive(c)
        code, _out, err = _run("claim", "1", "--kanban", str(self.kdir))
        self.assertEqual(code, 1)
        self.assertIn("archived", err.lower())

    def test_missing_card_exits_1(self) -> None:
        code, _out, err = _run("claim", "999", "--kanban", str(self.kdir))
        self.assertEqual(code, 1)
        self.assertIn("error", err.lower())

    def test_assignee_with_newline_rejected(self) -> None:
        _write_card(self.kdir, "a.md", id=1, status="todo", title="Card A")
        code, _out, err = _run(
            "claim", "1", "--as", "@bad\nstatus: doing",
            "--kanban", str(self.kdir),
        )
        self.assertEqual(code, 1)
        self.assertIn("error", err.lower())

    def test_narrative_entry_is_appended(self) -> None:
        path = _write_card(self.kdir, "a.md", id=1, status="todo", title="Card A")
        code, _out, err = _run("claim", "1", "--as", "@matt",
                               "--kanban", str(self.kdir))
        self.assertEqual(code, 0, err)
        text = path.read_text()
        self.assertIn("## Narrative", text)
        self.assertIn("claimed", text.lower())
        self.assertIn("@matt", text)


class ClaimConcurrencyTests(_ClaimBase):
    def test_concurrent_claims_only_one_wins(self) -> None:
        _write_card(self.kdir, "a.md", id=1, status="todo", title="Race Card")
        results: list[int] = []
        lock = threading.Lock()

        def worker(who: str) -> None:
            out_buf, err_buf = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out_buf), \
                 contextlib.redirect_stderr(err_buf):
                code = cli.main([
                    "claim", "1", "--as", who, "--kanban", str(self.kdir),
                ])
            with lock:
                results.append(code)

        t1 = threading.Thread(target=worker, args=("@one",))
        t2 = threading.Thread(target=worker, args=("@two",))
        t1.start(); t2.start(); t1.join(timeout=10); t2.join(timeout=10)

        self.assertEqual(len(results), 2)
        # Exactly one success, one failure.
        self.assertEqual(results.count(0), 1, results)
        self.assertEqual(results.count(1), 1, results)


if __name__ == "__main__":
    unittest.main()
