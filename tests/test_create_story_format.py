"""Tests for `kanban create --story-format <connextra|job|free>`.

The story-format flag prepends a templated lead paragraph to the card body
before the existing narrative section, and (when not `free`) also defaults
the card type to `story` if `--type` was not given explicitly.
"""
from __future__ import annotations

import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from kanban_ai import cli


def _run(*argv: str) -> tuple[int, str, str]:
    out_buf, err_buf = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
        try:
            code = cli.main(list(argv))
        except SystemExit as e:
            code = int(e.code) if e.code is not None else 0
    return code, out_buf.getvalue(), err_buf.getvalue()


class _Base(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        self.kdir = self.tmp_path / "kanban"
        self.kdir.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()


class StoryFormatConnextra(_Base):
    def test_connextra_prepends_template(self) -> None:
        code, _out, err = _run(
            "create", "--title", "Login as user",
            "--story-format", "connextra", "--kanban", str(self.kdir),
        )
        self.assertEqual(code, 0, err)
        text = (self.kdir / "login-as-user.md").read_text()
        self.assertIn("As a [role], I want [goal], so that [benefit].", text)
        # Template appears BEFORE the H1 / narrative.
        idx_template = text.find("As a [role]")
        idx_narrative = text.find("## Narrative")
        self.assertGreater(idx_template, 0)
        self.assertLess(idx_template, idx_narrative)

    def test_connextra_defaults_type_to_story(self) -> None:
        _run("create", "--title", "Some story",
             "--story-format", "connextra", "--kanban", str(self.kdir))
        text = (self.kdir / "some-story.md").read_text()
        self.assertIn("type: story", text)


class StoryFormatJob(_Base):
    def test_job_prepends_template(self) -> None:
        code, _out, err = _run(
            "create", "--title", "Reset my password",
            "--story-format", "job", "--kanban", str(self.kdir),
        )
        self.assertEqual(code, 0, err)
        text = (self.kdir / "reset-my-password.md").read_text()
        self.assertIn(
            "When [situation], I want to [motivation], so I can [outcome].",
            text,
        )

    def test_job_defaults_type_to_story(self) -> None:
        _run("create", "--title", "Job format card",
             "--story-format", "job", "--kanban", str(self.kdir))
        text = (self.kdir / "job-format-card.md").read_text()
        self.assertIn("type: story", text)


class StoryFormatFree(_Base):
    def test_free_default_does_not_prepend(self) -> None:
        code, _out, err = _run(
            "create", "--title", "Plain card", "--kanban", str(self.kdir),
        )
        self.assertEqual(code, 0, err)
        text = (self.kdir / "plain-card.md").read_text()
        self.assertNotIn("As a [role]", text)
        self.assertNotIn("When [situation]", text)

    def test_free_explicit_does_not_prepend(self) -> None:
        code, _out, err = _run(
            "create", "--title", "Plain card 2",
            "--story-format", "free", "--kanban", str(self.kdir),
        )
        self.assertEqual(code, 0, err)
        text = (self.kdir / "plain-card-2.md").read_text()
        self.assertNotIn("As a [role]", text)
        self.assertNotIn("When [situation]", text)


class StoryFormatTypeOverride(_Base):
    def test_explicit_type_epic_not_overridden_by_format(self) -> None:
        # The user passes --type epic explicitly; --story-format should not
        # silently downgrade it to story.
        code, _out, err = _run(
            "create", "--title", "Big epic", "--type", "epic",
            "--story-format", "connextra", "--kanban", str(self.kdir),
        )
        self.assertEqual(code, 0, err)
        text = (self.kdir / "big-epic.md").read_text()
        self.assertIn("type: epic", text)
        # Template still prepended.
        self.assertIn("As a [role]", text)


class StoryFormatInvalid(_Base):
    def test_invalid_format_exits_1(self) -> None:
        code, _out, err = _run(
            "create", "--title", "X", "--story-format", "haiku",
            "--kanban", str(self.kdir),
        )
        # argparse rejects bad choices with exit-2, but we route via main()
        # which converts SystemExit to its int code. Either non-zero is fine
        # here; the contract is "rejected".
        self.assertNotEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
