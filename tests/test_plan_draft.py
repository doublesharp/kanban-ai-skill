"""Tests for `kanban plan draft <requirements.md>`.

Generates a plan-template skeleton from a free-form requirements doc.
Deterministic; does NOT call an LLM.
"""
from __future__ import annotations

import contextlib
import io
import re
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


class _DraftBase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        self.kdir = self.tmp_path / "kanban"
        self.kdir.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def write_req(self, name: str, text: str) -> Path:
        p = self.tmp_path / name
        p.write_text(text, encoding="utf-8")
        return p


class PlanDraftTests(_DraftBase):
    def test_bulleted_requirements_become_tasks(self) -> None:
        req = self.write_req("req.md", (
            "# Add Search\n\n"
            "- Allow searching by title\n"
            "- Allow searching by tag\n"
            "- Show 10 results per page\n"
        ))
        out_path = self.tmp_path / "out.md"
        code, out, err = _run(
            "plan", "draft", str(req), "--out", str(out_path),
            "--kanban", str(self.kdir),
        )
        self.assertEqual(code, 0, err)
        self.assertTrue(out_path.exists())
        text = out_path.read_text()
        # 3 numbered tasks.
        self.assertIn("### 1.", text)
        self.assertIn("### 2.", text)
        self.assertIn("### 3.", text)
        self.assertNotIn("### 4.", text)
        # Bullet content carried into task titles.
        self.assertIn("Allow searching by title", text)
        self.assertIn("Allow searching by tag", text)

    def test_tasks_section_overrides_other_bullets(self) -> None:
        req = self.write_req("req.md", (
            "# Build Thing\n\n"
            "Some intro prose with stray bullets:\n\n"
            "- ignored intro bullet\n\n"
            "## Tasks\n\n"
            "- Implement X\n"
            "- Implement Y\n"
        ))
        out_path = self.tmp_path / "out.md"
        code, _out, err = _run(
            "plan", "draft", str(req), "--out", str(out_path),
            "--kanban", str(self.kdir),
        )
        self.assertEqual(code, 0, err)
        text = out_path.read_text()
        self.assertIn("Implement X", text)
        self.assertIn("Implement Y", text)
        # The intro bullet should NOT appear as a task.
        self.assertNotIn("ignored intro bullet", text)

    def test_default_output_path_uses_kanban_plans_dir(self) -> None:
        req = self.write_req("intent.md", (
            "# My Plan\n\n- A\n- B\n"
        ))
        code, out, err = _run(
            "plan", "draft", str(req), "--kanban", str(self.kdir),
        )
        self.assertEqual(code, 0, err)
        plans_dir = self.kdir / "plans"
        self.assertTrue(plans_dir.is_dir(), "plans dir should be created")
        files = list(plans_dir.glob("*.md"))
        self.assertEqual(len(files), 1, files)
        # Filename includes ISO date prefix and slug.
        name = files[0].name
        self.assertRegex(name, r"^\d{4}-\d{2}-\d{2}-my-plan\.md$")
        # Stdout mentions the path.
        self.assertIn("plans/", out)

    def test_out_overrides_default(self) -> None:
        req = self.write_req("req.md", "# T\n\n- a\n")
        out_path = self.tmp_path / "custom.md"
        code, _out, err = _run(
            "plan", "draft", str(req), "--out", str(out_path),
            "--kanban", str(self.kdir),
        )
        self.assertEqual(code, 0, err)
        self.assertTrue(out_path.exists())
        # No plans/ dir created when --out is supplied.
        self.assertFalse((self.kdir / "plans").exists())

    def test_output_is_parseable_by_plan_load(self) -> None:
        from kanban_ai.plan import Plan
        req = self.write_req("req.md", (
            "# Search\n\n"
            "## Goal\nMake the board searchable.\n\n"
            "- Implement title search\n"
            "- Implement tag search\n"
        ))
        out_path = self.tmp_path / "p.md"
        code, _out, err = _run(
            "plan", "draft", str(req), "--out", str(out_path),
            "--kanban", str(self.kdir),
        )
        self.assertEqual(code, 0, err)
        plan = Plan.load(out_path.read_text())
        self.assertEqual(len(plan.tasks), 2)
        self.assertEqual(plan.priority_default, "Normal")
        self.assertTrue(plan.plan_id)
        self.assertIn("searchable", (plan.goal or ""))

    def test_frontmatter_includes_plan_id_priority_default(self) -> None:
        req = self.write_req("req.md", (
            "# Plan Alpha\n\n"
            "## Goal\nA good goal.\n\n"
            "- One thing\n"
        ))
        out_path = self.tmp_path / "out.md"
        code, _out, err = _run(
            "plan", "draft", str(req), "--out", str(out_path),
            "--kanban", str(self.kdir),
        )
        self.assertEqual(code, 0, err)
        text = out_path.read_text()
        self.assertIn("plan_id:", text)
        self.assertIn("priority_default:", text)
        # plan_id format: YYYY-MM-DD-<slug>
        m = re.search(r"^plan_id:\s*(\S+)\s*$", text, re.MULTILINE)
        self.assertIsNotNone(m)
        self.assertRegex(m.group(1), r"^\d{4}-\d{2}-\d{2}-plan-alpha$")
        self.assertIn("goal:", text)

    def test_tasks_have_tbd_placeholders(self) -> None:
        req = self.write_req("req.md", "# X\n\n- Single thing\n")
        out_path = self.tmp_path / "out.md"
        code, _out, err = _run(
            "plan", "draft", str(req), "--out", str(out_path),
            "--kanban", str(self.kdir),
        )
        self.assertEqual(code, 0, err)
        text = out_path.read_text()
        # Per spec: TBD markers on Files: and Acceptance:.
        self.assertIn("**Files:**", text)
        self.assertIn("**Acceptance:**", text)
        self.assertIn("TBD", text)

    def test_no_bullets_still_produces_valid_plan_with_warning(self) -> None:
        req = self.write_req("req.md", "# Sparse\n\nJust prose, no bullets.\n")
        out_path = self.tmp_path / "out.md"
        code, _out, err = _run(
            "plan", "draft", str(req), "--out", str(out_path),
            "--kanban", str(self.kdir),
        )
        self.assertEqual(code, 0, err)
        # Warning to stderr.
        self.assertTrue(err.strip(), "expected a warning to stderr")
        text = out_path.read_text()
        # At least one placeholder task so Plan.load succeeds.
        self.assertIn("### 1.", text)
        from kanban_ai.plan import Plan
        plan = Plan.load(text)
        self.assertGreaterEqual(len(plan.tasks), 1)

    def test_next_steps_hints_printed(self) -> None:
        req = self.write_req("req.md", "# X\n\n- a\n")
        code, out, err = _run(
            "plan", "draft", str(req), "--kanban", str(self.kdir),
        )
        self.assertEqual(code, 0, err)
        self.assertIn("next steps", out.lower())
        self.assertIn("plan ingest", out)


if __name__ == "__main__":
    unittest.main()
