"""Tests for kanban_ai.plan — plan parsing and ingestion into cards."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from kanban_ai.card import Card
from kanban_ai.plan import IngestResult, Plan, PlanError, PlanTask, ingest
from kanban_ai.store import Store


HAPPY_PLAN = """\
---
plan_id: 2026-05-02-user-auth
goal: Add WebAuthn-based authentication
priority_default: Normal
tags_default: [auth, backend]
---

# Implement User Authentication

## Context
Replacing JWT with WebAuthn.

## Tasks

### 1. Add WebAuthn dependencies
**Priority:** High
**Files:** pyproject.toml
**Acceptance:** webauthn package importable.

### 2. Define User credential model
**Depends:** 1
**Files:** models/user.py
**Acceptance:** Migration applied.

### 3. Implement registration endpoint
**Depends:** 2
**Tags:** auth, api
**Files:** api/auth.py
**Acceptance:** POST /auth/register works.
"""


HAPPY_PLAN_PLUS_ONE = """\
---
plan_id: 2026-05-02-user-auth
goal: Add WebAuthn-based authentication
priority_default: Normal
tags_default: [auth, backend]
---

# Implement User Authentication

## Tasks

### 1. Add WebAuthn dependencies
**Priority:** High
**Files:** pyproject.toml

### 2. Define User credential model
**Depends:** 1
**Files:** models/user.py

### 3. Implement registration endpoint
**Depends:** 2
**Tags:** auth, api
**Files:** api/auth.py

### 4. Implement login endpoint
**Depends:** 3
**Files:** api/auth.py
"""


class PlanLoadTests(unittest.TestCase):
    def test_happy_path_parses_three_tasks_with_defaults(self):
        plan = Plan.load(HAPPY_PLAN)
        self.assertEqual(plan.plan_id, "2026-05-02-user-auth")
        self.assertEqual(plan.priority_default, "Normal")
        self.assertEqual(plan.tags_default, ["auth", "backend"])
        self.assertEqual(len(plan.tasks), 3)
        nums = [t.num for t in plan.tasks]
        self.assertEqual(nums, [1, 2, 3])
        titles = [t.title for t in plan.tasks]
        self.assertEqual(
            titles,
            [
                "Add WebAuthn dependencies",
                "Define User credential model",
                "Implement registration endpoint",
            ],
        )

    def test_depends_resolved_to_task_numbers(self):
        plan = Plan.load(HAPPY_PLAN)
        self.assertEqual(plan.tasks[0].depends, [])
        self.assertEqual(plan.tasks[1].depends, [1])
        self.assertEqual(plan.tasks[2].depends, [2])

    def test_explicit_priority_overrides_default(self):
        plan = Plan.load(HAPPY_PLAN)
        # Task 1 has explicit High; tasks 2 and 3 inherit Normal.
        self.assertEqual(plan.tasks[0].priority, "High")
        self.assertEqual(plan.tasks[1].priority, "Normal")
        self.assertEqual(plan.tasks[2].priority, "Normal")

    def test_explicit_tags_override_default(self):
        plan = Plan.load(HAPPY_PLAN)
        # Tasks 1 and 2 have no Tags marker → inherit defaults.
        self.assertEqual(plan.tasks[0].tags, ["auth", "backend"])
        self.assertEqual(plan.tasks[1].tags, ["auth", "backend"])
        # Task 3's explicit `auth, api` overrides defaults.
        self.assertEqual(plan.tasks[2].tags, ["auth", "api"])

    def test_files_and_acceptance_captured(self):
        plan = Plan.load(HAPPY_PLAN)
        self.assertEqual(plan.tasks[0].files, "pyproject.toml")
        self.assertEqual(plan.tasks[0].acceptance, "webauthn package importable.")
        self.assertEqual(plan.tasks[1].files, "models/user.py")

    def test_missing_plan_id_raises(self):
        text = """\
---
goal: nope
---

# Title

## Tasks

### 1. Task one
"""
        with self.assertRaises(PlanError):
            Plan.load(text)

    def test_no_tasks_raises(self):
        text = """\
---
plan_id: empty
---

# Empty

No tasks here.
"""
        with self.assertRaises(PlanError):
            Plan.load(text)

    def test_dangling_dependency_raises_with_bad_number_in_message(self):
        text = """\
---
plan_id: bad-dep
---

# Bad

## Tasks

### 1. Task one
**Depends:** 99
"""
        with self.assertRaises(PlanError) as cm:
            Plan.load(text)
        self.assertIn("99", str(cm.exception))

    def test_assignee_default_applied_when_task_omits(self):
        text = """\
---
plan_id: a-plan
assignee_default: "@bot"
---

# Plan

## Tasks

### 1. One

### 2. Two
**Assignee:** @human
"""
        plan = Plan.load(text)
        self.assertEqual(plan.tasks[0].assignee, "@bot")
        self.assertEqual(plan.tasks[1].assignee, "@human")


class IngestTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.kanban = Path(self.tmp.name) / "kanban"
        self.kanban.mkdir()
        self.store = Store(self.kanban)

    def tearDown(self):
        self.tmp.cleanup()

    # -- core ingest behaviour ------------------------------------------------

    def test_ingest_empty_board_creates_n_cards_with_sequential_ids(self):
        plan = Plan.load(HAPPY_PLAN)
        result = ingest(plan, self.store, now="2026-05-03T10:00:00Z")
        self.assertIsInstance(result, IngestResult)
        self.assertEqual(len(result.created), 3)
        self.assertEqual(len(result.skipped), 0)
        ids = sorted(c.id for c in result.created)
        self.assertEqual(ids, [1, 2, 3])

    def test_card_status_is_backlog(self):
        plan = Plan.load(HAPPY_PLAN)
        result = ingest(plan, self.store, now="2026-05-03T10:00:00Z")
        for c in result.created:
            self.assertEqual(c.status, "backlog")

    def test_card_carries_plan_id_and_plan_task(self):
        plan = Plan.load(HAPPY_PLAN)
        result = ingest(plan, self.store, now="2026-05-03T10:00:00Z")
        for c in result.created:
            self.assertEqual(c.plan_id, "2026-05-02-user-auth")
            self.assertIsNotNone(c.plan_task)
        plan_tasks = sorted(c.plan_task for c in result.created)
        self.assertEqual(plan_tasks, [1, 2, 3])

    def test_body_preserves_files_and_acceptance(self):
        plan = Plan.load(HAPPY_PLAN)
        result = ingest(plan, self.store, now="2026-05-03T10:00:00Z")
        by_task = {c.plan_task: c for c in result.created}
        body2 = by_task[2].body
        self.assertIn("**Files:** models/user.py", body2)
        self.assertIn("**Acceptance:** Migration applied.", body2)

    def test_body_has_h1_title(self):
        plan = Plan.load(HAPPY_PLAN)
        result = ingest(plan, self.store, now="2026-05-03T10:00:00Z")
        by_task = {c.plan_task: c for c in result.created}
        # Card.dump() always lifts an H1 title onto the body, but we can also
        # inspect the persisted text on disk.
        text = by_task[2].path.read_text(encoding="utf-8")
        self.assertIn("# Define User credential model", text)

    def test_narrative_entry_seeded_with_plan_id(self):
        plan = Plan.load(HAPPY_PLAN)
        result = ingest(plan, self.store, now="2026-05-03T10:00:00Z")
        for c in result.created:
            self.assertIn("## Narrative", c.body)
            self.assertIn("ingested from plan 2026-05-02-user-auth", c.body)
            self.assertIn("2026-05-03T10:00:00Z", c.body)

    # -- idempotency / incremental --------------------------------------------

    def test_re_ingest_is_idempotent(self):
        plan = Plan.load(HAPPY_PLAN)
        ingest(plan, self.store, now="2026-05-03T10:00:00Z")
        before = sorted(p.name for p in self.kanban.glob("*.md"))
        result2 = ingest(plan, self.store, now="2026-05-03T10:00:00Z")
        after = sorted(p.name for p in self.kanban.glob("*.md"))
        self.assertEqual(before, after)
        self.assertEqual(len(result2.created), 0)
        self.assertEqual(len(result2.skipped), 3)

    def test_incremental_new_task_is_created(self):
        plan = Plan.load(HAPPY_PLAN)
        ingest(plan, self.store, now="2026-05-03T10:00:00Z")
        # Re-load with one extra task.
        plan2 = Plan.load(HAPPY_PLAN_PLUS_ONE)
        result = ingest(plan2, self.store, now="2026-05-03T11:00:00Z")
        self.assertEqual(len(result.created), 1)
        self.assertEqual(len(result.skipped), 3)
        new_card = result.created[0]
        self.assertEqual(new_card.plan_task, 4)
        # Total cards on disk now equal 4.
        files = list(self.kanban.glob("*.md"))
        self.assertEqual(len(files), 4)

    # -- id allocation respects existing board --------------------------------

    def test_ids_respect_existing_board(self):
        # Pre-populate id 42 from another plan.
        (self.kanban / "preexisting.md").write_text(
            "---\nid: 42\nstatus: done\n---\n# Pre-existing\n",
            encoding="utf-8",
        )
        text = """\
---
plan_id: plan-two
priority_default: Normal
---

# Plan Two

## Tasks

### 1. Solo task
"""
        plan = Plan.load(text)
        result = ingest(plan, self.store, now="2026-05-03T10:00:00Z")
        self.assertEqual(len(result.created), 1)
        self.assertEqual(result.created[0].id, 43)

    # -- dry-run --------------------------------------------------------------

    def test_dry_run_writes_no_files(self):
        plan = Plan.load(HAPPY_PLAN)
        result = ingest(plan, self.store, dry_run=True, now="2026-05-03T10:00:00Z")
        self.assertTrue(result.dry_run)
        self.assertEqual(len(result.created), 3)
        # Filesystem must be unchanged.
        files = list(self.kanban.glob("*.md"))
        self.assertEqual(files, [])
        # And the returned cards have no path.
        for c in result.created:
            self.assertIsNone(c.path)

    # -- within-run dependency resolution -------------------------------------

    def test_within_run_depends_resolves_to_assigned_ids(self):
        plan = Plan.load(HAPPY_PLAN)
        result = ingest(plan, self.store, now="2026-05-03T10:00:00Z")
        by_task = {c.plan_task: c for c in result.created}
        id1 = by_task[1].id
        id2 = by_task[2].id
        self.assertEqual(by_task[1].blocked_by, [])
        self.assertEqual(by_task[2].blocked_by, [id1])
        self.assertEqual(by_task[3].blocked_by, [id2])

    def test_incremental_depends_resolves_to_pre_existing_id(self):
        plan = Plan.load(HAPPY_PLAN)
        first = ingest(plan, self.store, now="2026-05-03T10:00:00Z")
        by_task = {c.plan_task: c for c in first.created}
        id3 = by_task[3].id

        plan2 = Plan.load(HAPPY_PLAN_PLUS_ONE)
        second = ingest(plan2, self.store, now="2026-05-03T11:00:00Z")
        new = second.created[0]
        # Task 4 depends on task 3 — that id was assigned in the prior run.
        self.assertEqual(new.blocked_by, [id3])


if __name__ == "__main__":
    unittest.main()
