"""Tests for Store hierarchy queries: children_of, by_type, descendants_of."""
import tempfile
import unittest
from pathlib import Path

from kanban_ai.card import Card
from kanban_ai.store import Store


class StoreHierarchyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.kanban = Path(self.tmp.name) / "kanban"
        self.kanban.mkdir()
        self.store = Store(self.kanban)
        # Tree:
        #   #1 epic "Auth"
        #     #2 story "Register" (parent 1)
        #       #4 task "Add dependency" (parent 2)
        #       #5 task "Build endpoint" (parent 2)
        #     #3 story "Login" (parent 1)
        #   #6 task "Standalone"
        for c in [
            Card(id=1, status="backlog", title="Auth", type="epic"),
            Card(id=2, status="backlog", title="Register", type="story", parent_id=1),
            Card(id=3, status="backlog", title="Login", type="story", parent_id=1),
            Card(id=4, status="todo", title="Add dependency", type="task", parent_id=2),
            Card(id=5, status="todo", title="Build endpoint", type="task", parent_id=2),
            Card(id=6, status="todo", title="Standalone"),
        ]:
            self.store.save_new(c, slug_hint=c.title)

    def tearDown(self):
        self.tmp.cleanup()

    def test_children_of_returns_direct_children(self):
        children = sorted(self.store.children_of(1), key=lambda c: c.id)
        self.assertEqual([c.id for c in children], [2, 3])

    def test_children_of_returns_empty_when_none(self):
        self.assertEqual(list(self.store.children_of(6)), [])

    def test_descendants_of_walks_full_subtree(self):
        descs = sorted(self.store.descendants_of(1), key=lambda c: c.id)
        self.assertEqual([c.id for c in descs], [2, 3, 4, 5])

    def test_descendants_of_handles_leaf(self):
        self.assertEqual(list(self.store.descendants_of(4)), [])

    def test_by_type_filters_correctly(self):
        epics = list(self.store.by_type("epic"))
        self.assertEqual([c.id for c in epics], [1])
        stories = sorted(self.store.by_type("story"), key=lambda c: c.id)
        self.assertEqual([c.id for c in stories], [2, 3])
        tasks = sorted(self.store.by_type("task"), key=lambda c: c.id)
        self.assertEqual([c.id for c in tasks], [4, 5, 6])

    def test_by_type_unknown_returns_empty(self):
        self.assertEqual(list(self.store.by_type("nonsense")), [])

    def test_orphan_parent_id_does_not_crash_descendants(self):
        # Create a card that points to a missing parent.
        self.store.save_new(
            Card(id=99, status="todo", title="Orphan", parent_id=12345),
            slug_hint="orphan",
        )
        # Walking descendants of 12345 returns just the orphan (we don't validate ownership here).
        descs = list(self.store.descendants_of(12345))
        self.assertEqual([c.id for c in descs], [99])


if __name__ == "__main__":
    unittest.main()
