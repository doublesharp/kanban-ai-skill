"""Tests for the hierarchy fields added to Card: type, parent_id."""
import unittest

from kanban_ai.card import Card, CardError, TYPES


class TypeFieldTests(unittest.TestCase):
    def test_default_type_is_task(self):
        c = Card(id=1, status="todo", title="X")
        self.assertEqual(c.type, "task")

    def test_type_enum_values(self):
        # Must support the standard hierarchy levels.
        for t in ("epic", "story", "task", "bug", "spike"):
            self.assertIn(t, TYPES)

    def test_type_valid_values_construct(self):
        for t in TYPES:
            c = Card(id=1, status="todo", title="X", type=t)
            self.assertEqual(c.type, t)

    def test_invalid_type_raises(self):
        with self.assertRaises(CardError):
            Card(id=1, status="todo", title="X", type="initiative")

    def test_round_trip_preserves_type(self):
        c = Card(id=1, status="todo", title="Big work", type="epic")
        c2 = Card.load(c.dump(), filename="x.md")
        self.assertEqual(c2.type, "epic")

    def test_load_missing_type_defaults_task(self):
        text = "---\nid: 1\nstatus: todo\n---\n# Untyped\n"
        c = Card.load(text, filename="x.md")
        self.assertEqual(c.type, "task")

    def test_dump_omits_type_when_default(self):
        # To keep simple cards clean, default `task` is implicit on disk.
        c = Card(id=1, status="todo", title="X")
        text = c.dump()
        self.assertNotIn("type:", text)

    def test_dump_writes_type_when_non_default(self):
        c = Card(id=1, status="todo", title="X", type="story")
        text = c.dump()
        self.assertIn("type: story", text)


class ParentIdFieldTests(unittest.TestCase):
    def test_default_parent_id_none(self):
        c = Card(id=1, status="todo", title="X")
        self.assertIsNone(c.parent_id)

    def test_valid_parent_id_constructs(self):
        c = Card(id=2, status="todo", title="Child", parent_id=1)
        self.assertEqual(c.parent_id, 1)

    def test_negative_parent_id_raises(self):
        with self.assertRaises(CardError):
            Card(id=2, status="todo", title="X", parent_id=-1)

    def test_zero_parent_id_raises(self):
        with self.assertRaises(CardError):
            Card(id=2, status="todo", title="X", parent_id=0)

    def test_self_parent_raises(self):
        # A card cannot be its own parent (basic cycle guard at construction).
        with self.assertRaises(CardError):
            Card(id=5, status="todo", title="X", parent_id=5)

    def test_round_trip_preserves_parent_id(self):
        c = Card(id=2, status="todo", title="Child", parent_id=1)
        c2 = Card.load(c.dump(), filename="x.md")
        self.assertEqual(c2.parent_id, 1)

    def test_dump_omits_parent_id_when_none(self):
        c = Card(id=1, status="todo", title="X")
        self.assertNotIn("parent_id", c.dump())

    def test_load_handles_string_parent_id(self):
        text = "---\nid: 2\nstatus: todo\nparent_id: 1\n---\n# Child\n"
        c = Card.load(text, filename="x.md")
        self.assertEqual(c.parent_id, 1)


if __name__ == "__main__":
    unittest.main()
