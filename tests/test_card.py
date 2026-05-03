"""Tests for kanban_ai.card — Card dataclass, validation, load/dump."""
import unittest

from kanban_ai.card import Card, CardError, STATUSES


class CardTests(unittest.TestCase):
    def test_minimal_card_construction(self):
        c = Card(id=1, status="todo", title="Test")
        self.assertEqual(c.id, 1)
        self.assertEqual(c.status, "todo")
        self.assertEqual(c.priority, "Normal")
        self.assertEqual(c.blocked_by, [])
        self.assertEqual(c.tags, [])

    def test_round_trip_via_text(self):
        c = Card(
            id=3,
            status="doing",
            priority="High",
            blocked_by=[1, 2],
            assignee="@claude",
            tags=["auth", "api"],
            title="Implement auth",
            body="\n## Acceptance\nIt works.\n",
        )
        text = c.dump()
        c2 = Card.load(text, filename="anything.md")
        self.assertEqual(c2.id, 3)
        self.assertEqual(c2.status, "doing")
        self.assertEqual(c2.priority, "High")
        self.assertEqual(c2.blocked_by, [1, 2])
        self.assertEqual(c2.assignee, "@claude")
        self.assertEqual(c2.tags, ["auth", "api"])
        self.assertEqual(c2.title, "Implement auth")

    def test_load_missing_id_raises(self):
        text = "---\nstatus: todo\n---\n# T\n"
        with self.assertRaises(CardError):
            Card.load(text, filename="bad.md")

    def test_load_invalid_status_raises(self):
        text = "---\nid: 1\nstatus: nonsense\n---\n# T\n"
        with self.assertRaises(CardError):
            Card.load(text, filename="bad.md")

    def test_load_id_must_be_positive_integer(self):
        text = "---\nid: -3\nstatus: todo\n---\n# T\n"
        with self.assertRaises(CardError):
            Card.load(text, filename="bad.md")

    def test_load_id_alphanumeric_raises(self):
        text = "---\nid: abc\nstatus: todo\n---\n# T\n"
        with self.assertRaises(CardError):
            Card.load(text, filename="bad.md")

    def test_load_falls_back_to_filename_for_title(self):
        text = "---\nid: 1\nstatus: todo\n---\n\nno heading\n"
        c = Card.load(text, filename="my-card.md")
        self.assertEqual(c.title, "my-card")

    def test_dump_omits_optional_fields_when_unset(self):
        c = Card(id=1, status="todo", title="X")
        text = c.dump()
        self.assertNotIn("assignee", text)
        self.assertNotIn("due_date", text)
        self.assertNotIn("started_at", text)
        # Required fields always present:
        self.assertIn("id: 1", text)
        self.assertIn("status: todo", text)

    def test_invalid_priority_raises(self):
        with self.assertRaises(CardError):
            Card(id=1, status="todo", priority="Critical", title="X")

    def test_status_enum_excludes_archive(self):
        self.assertIn("backlog", STATUSES)
        self.assertIn("todo", STATUSES)
        self.assertIn("doing", STATUSES)
        self.assertIn("done", STATUSES)
        self.assertNotIn("archive", STATUSES)

    def test_blockers_must_be_integers(self):
        text = "---\nid: 1\nstatus: todo\nblocked_by: [foo, bar]\n---\n"
        with self.assertRaises(CardError):
            Card.load(text, filename="x.md")

    def test_narrative_section_is_in_body(self):
        c = Card(id=1, status="todo", title="X", body="Body.\n\n## Narrative\n- entry")
        text = c.dump()
        self.assertIn("## Narrative", text)
        self.assertIn("- entry", text)

    def test_append_narrative_creates_section(self):
        c = Card(id=1, status="todo", title="X", body="Just a body.\n")
        c.append_narrative("first entry", at="2026-05-03T10:00:00Z", by="@claude")
        self.assertIn("## Narrative", c.body)
        self.assertIn("2026-05-03T10:00:00Z: first entry. (by @claude)", c.body)

    def test_append_narrative_appends_to_existing_section(self):
        c = Card(
            id=1,
            status="todo",
            title="X",
            body="Body.\n\n## Narrative\n- 2026-01-01T00:00:00Z: created.\n",
        )
        c.append_narrative("update", at="2026-05-03T10:00:00Z", by="@claude")
        self.assertEqual(c.body.count("## Narrative"), 1)
        self.assertIn("update", c.body)
        # Original entry preserved.
        self.assertIn("2026-01-01T00:00:00Z: created.", c.body)

    def test_dump_round_trip_preserves_body_paragraphs(self):
        body = "Para 1.\n\nPara 2.\n\n## Narrative\n- old entry\n"
        c = Card(id=1, status="todo", title="X", body=body)
        text = c.dump()
        c2 = Card.load(text, filename="x.md")
        self.assertIn("Para 1.", c2.body)
        self.assertIn("Para 2.", c2.body)
        self.assertIn("- old entry", c2.body)

    def test_assignee_rejects_newline_injection(self):
        # Defence in depth at the Card layer (parse layer also rejects).
        with self.assertRaises(CardError):
            Card(id=1, status="todo", title="X", assignee="bob\nstatus: doing")

    def test_title_rejects_control_chars(self):
        with self.assertRaises(CardError):
            Card(id=1, status="todo", title="X\nY")
        with self.assertRaises(CardError):
            Card(id=1, status="todo", title="")

    def test_title_length_capped(self):
        with self.assertRaises(CardError):
            Card(id=1, status="todo", title="x" * 500)

    def test_due_date_format_validated(self):
        with self.assertRaises(CardError):
            Card(id=1, status="todo", title="X", due_date="not-a-date")
        # Valid one passes:
        Card(id=1, status="todo", title="X", due_date="2026-05-03")


if __name__ == "__main__":
    unittest.main()
