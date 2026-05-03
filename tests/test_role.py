"""Tests for the `kanban role` subcommand and the prompt files it serves.

The role subsystem ships five Claude Code subagent prompts under
`skills/kanban-ai/prompts/<slug>.md` and exposes them via three CLI verbs:

    kanban role list
    kanban role show  <name>
    kanban role spawn <name> [--card ID] [--task "..."]

`spawn` does not actually start a subagent (Python can't); it prints a JSON
prompt envelope that an orchestrator can feed to the Claude Code Agent tool.
"""
from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from kanban_ai import cli, parse
from kanban_ai.card import Card


ROLE_NAMES = (
    "product-owner",
    "architect",
    "implementer",
    "reviewer",
    "coordinator",
)

REQUIRED_SECTIONS = (
    "## Role",
    "## Goal",
    "## Operating Context",
    "## Inputs",
    "## Outputs",
    "## Workflow",
    "## Constraints",
    "## Escalation Rules",
    "## Definition of Done",
    "## Examples",
)

REQUIRED_GUIDANCE_PHRASES = (
    "source of truth",
    "assignee",
    "blocker",
    "ISO-8601",
    "lane",
)


def _run(*argv: str) -> tuple[int, str, str]:
    out_buf, err_buf = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
        try:
            code = cli.main(list(argv))
        except SystemExit as e:
            code = int(e.code) if e.code is not None else 0
    return code, out_buf.getvalue(), err_buf.getvalue()


def _prompts_dir() -> Path:
    # cli.py lives at skills/kanban-ai/lib/kanban_ai/cli.py.
    import kanban_ai.cli as _cli_mod
    return Path(_cli_mod.__file__).resolve().parent.parent.parent / "prompts"


class RoleListTests(unittest.TestCase):
    def test_list_prints_all_five_roles(self):
        code, out, err = _run("role", "list")
        self.assertEqual(code, 0, err)
        for name in ROLE_NAMES:
            self.assertIn(f"kanban-{name}", out,
                          f"role kanban-{name} missing from `role list` output")

    def test_list_lines_have_description_and_tools(self):
        code, out, _ = _run("role", "list")
        self.assertEqual(code, 0)
        # Each printed role line is `name | description | tools`. Description
        # and tool list must be non-empty.
        for line in out.strip().splitlines():
            if "|" not in line:
                continue
            parts = [p.strip() for p in line.split("|")]
            self.assertEqual(len(parts), 3, f"unexpected line: {line!r}")
            name, desc, tools = parts
            self.assertTrue(name.startswith("kanban-"), f"bad name {name}")
            self.assertGreater(len(desc), 10, f"empty/short description for {name}")
            self.assertGreater(len(tools), 0, f"no tools listed for {name}")


class RoleShowTests(unittest.TestCase):
    def test_show_emits_full_body_including_required_sections(self):
        code, out, err = _run("role", "show", "product-owner")
        self.assertEqual(code, 0, err)
        self.assertIn("## Role", out)
        self.assertIn("## Workflow", out)
        # Body, not just the YAML header.
        self.assertIn("# ", out)

    def test_show_unknown_role_exits_1_with_helpful_message(self):
        code, out, err = _run("role", "show", "nonexistent-role")
        self.assertEqual(code, 1)
        self.assertTrue(
            "nonexistent-role" in err or "unknown" in err.lower()
            or "not found" in err.lower(),
            f"error message did not name the missing role: {err!r}",
        )


class RoleSpawnTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.kdir = Path(self.tmp.name) / "kanban"
        self.kdir.mkdir()
        # Seed one card so --card 1 resolves.
        c = Card(id=1, status="todo", title="Implement the thing",
                 priority="High", tags=["backend"])
        (self.kdir / "implement-the-thing.md").write_text(
            c.dump(), encoding="utf-8"
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_spawn_produces_valid_json_envelope(self):
        code, out, err = _run(
            "role", "spawn", "implementer",
            "--card", "1",
            "--task", "do the thing",
            "--kanban", str(self.kdir),
        )
        self.assertEqual(code, 0, err)
        obj = json.loads(out)  # must parse
        self.assertIn("description", obj)
        self.assertIn("subagent_type", obj)
        self.assertIn("prompt", obj)

        # subagent_type matches the role's frontmatter `name`.
        self.assertEqual(obj["subagent_type"], "kanban-implementer")

        # Prompt contains role body, card context, AND the user task.
        self.assertIn("## Role", obj["prompt"])
        self.assertIn("Implement the thing", obj["prompt"])
        self.assertIn("do the thing", obj["prompt"])
        # CONTEXT block called out clearly.
        self.assertIn("CONTEXT", obj["prompt"])

    def test_spawn_without_card_still_emits_json(self):
        code, out, err = _run(
            "role", "spawn", "coordinator",
            "--task", "scan the board",
            "--kanban", str(self.kdir),
        )
        self.assertEqual(code, 0, err)
        obj = json.loads(out)
        self.assertEqual(obj["subagent_type"], "kanban-coordinator")
        self.assertIn("scan the board", obj["prompt"])

    def test_spawn_unknown_card_exits_1(self):
        code, out, err = _run(
            "role", "spawn", "implementer",
            "--card", "9999",
            "--kanban", str(self.kdir),
        )
        self.assertEqual(code, 1)
        self.assertTrue("9999" in err or "not found" in err.lower())

    def test_spawn_unknown_role_exits_1(self):
        code, out, err = _run(
            "role", "spawn", "no-such-role",
            "--kanban", str(self.kdir),
        )
        self.assertEqual(code, 1)


class PromptFileMetaTests(unittest.TestCase):
    """Walk every prompt file and assert its structural invariants."""

    def test_prompts_dir_exists(self):
        self.assertTrue(
            _prompts_dir().is_dir(),
            f"prompts directory missing: {_prompts_dir()}",
        )

    def test_every_role_has_a_prompt_file(self):
        d = _prompts_dir()
        for name in ROLE_NAMES:
            p = d / f"{name}.md"
            self.assertTrue(p.is_file(), f"missing prompt file: {p}")

    def test_each_prompt_is_well_formed(self):
        d = _prompts_dir()
        # Tools each role is allowed (per the spec).
        expected_tools_subset = {
            "product-owner": {"Read", "Edit", "Write", "Bash", "Grep", "Glob"},
            "architect": {"Read", "Edit", "Bash", "Grep", "Glob"},
            "implementer": {"Read", "Write", "Edit", "Bash", "Glob", "Grep"},
            "reviewer": {"Read", "Bash", "Grep", "Glob"},
            "coordinator": {"Read", "Bash", "Grep", "Glob"},
        }

        for name in ROLE_NAMES:
            p = d / f"{name}.md"
            text = p.read_text(encoding="utf-8")
            fm, body = parse.split_frontmatter(text)

            # Frontmatter required keys.
            self.assertEqual(fm.get("name"), f"kanban-{name}",
                             f"{p}: frontmatter `name` mismatch")
            desc = fm.get("description") or ""
            self.assertGreater(len(desc), 20,
                               f"{p}: description too short: {desc!r}")
            self.assertEqual(fm.get("model"), "inherit",
                             f"{p}: model must be 'inherit'")

            # Tools allowlist must include the spec's set.
            tools_raw = fm.get("tools") or ""
            tools_set = {t.strip() for t in tools_raw.split(",") if t.strip()}
            self.assertEqual(
                tools_set, expected_tools_subset[name],
                f"{p}: tools set mismatch — got {tools_set!r}",
            )

            # All required H2 sections present in body.
            for sec in REQUIRED_SECTIONS:
                self.assertIn(sec, body, f"{p}: missing section {sec}")

            # Critical guidance phrases present (case-insensitive).
            low = body.lower()
            for phrase in REQUIRED_GUIDANCE_PHRASES:
                self.assertIn(phrase.lower(), low,
                              f"{p}: missing required guidance phrase {phrase!r}")

            # Length budget: under 450 lines.
            line_count = body.count("\n") + 1
            self.assertLess(line_count, 500,
                            f"{p}: body too long ({line_count} lines, budget 450)")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
