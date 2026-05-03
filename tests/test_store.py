"""Tests for kanban_ai.store — filesystem ops with locking."""
import tempfile
import threading
import unittest
from pathlib import Path

from kanban_ai.card import Card
from kanban_ai.store import Store, StoreError


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.kanban = Path(self.tmp.name) / "kanban"
        self.kanban.mkdir()
        self.store = Store(self.kanban)

    def tearDown(self):
        self.tmp.cleanup()

    # -- listing & lookup ---------------------------------------------------

    def test_list_active_excludes_archived(self):
        (self.kanban / "a.md").write_text("---\nid: 1\nstatus: todo\n---\n# A\n")
        archived = self.kanban / "archived"
        archived.mkdir()
        (archived / "b.md").write_text("---\nid: 2\nstatus: done\n---\n# B\n")
        active = list(self.store.iter_cards(include_archived=False))
        self.assertEqual([c.id for c in active], [1])

    def test_list_all_includes_archived(self):
        (self.kanban / "a.md").write_text("---\nid: 1\nstatus: todo\n---\n# A\n")
        archived = self.kanban / "archived"
        archived.mkdir()
        (archived / "b.md").write_text("---\nid: 2\nstatus: done\n---\n# B\n")
        all_cards = sorted(self.store.iter_cards(include_archived=True), key=lambda c: c.id)
        self.assertEqual([c.id for c in all_cards], [1, 2])
        self.assertTrue(all_cards[1].archived)

    def test_find_by_id_searches_active_and_archived(self):
        (self.kanban / "a.md").write_text("---\nid: 1\nstatus: todo\n---\n# A\n")
        archived = self.kanban / "archived"
        archived.mkdir()
        (archived / "b.md").write_text("---\nid: 99\nstatus: done\n---\n# B\n")
        c = self.store.find_by_id(99)
        self.assertIsNotNone(c)
        self.assertEqual(c.id, 99)
        self.assertTrue(c.archived)

    def test_find_by_id_returns_none_when_missing(self):
        self.assertIsNone(self.store.find_by_id(999))

    def test_next_id_max_plus_one(self):
        (self.kanban / "a.md").write_text("---\nid: 5\nstatus: todo\n---\n# A\n")
        (self.kanban / "b.md").write_text("---\nid: 12\nstatus: todo\n---\n# B\n")
        self.assertEqual(self.store.next_id(), 13)

    def test_next_id_one_for_empty(self):
        self.assertEqual(self.store.next_id(), 1)

    def test_next_id_skips_unparseable(self):
        # A file with no frontmatter is silently ignored, not crashed on.
        (self.kanban / "junk.md").write_text("just text, no frontmatter\n")
        (self.kanban / "ok.md").write_text("---\nid: 7\nstatus: todo\n---\n# OK\n")
        self.assertEqual(self.store.next_id(), 8)

    # -- save & atomicity ---------------------------------------------------

    def test_save_writes_card_text(self):
        c = Card(id=1, status="todo", title="Hello")
        path = self.store.save_new(c, slug_hint="hello")
        self.assertTrue(path.exists())
        text = path.read_text()
        self.assertIn("id: 1", text)
        self.assertIn("# Hello", text)
        self.assertEqual(c.path, path)

    def test_save_chooses_kebab_filename(self):
        c = Card(id=1, status="todo", title="Hello World!")
        path = self.store.save_new(c, slug_hint="Hello World!")
        self.assertEqual(path.name, "hello-world.md")

    def test_save_collision_appends_suffix(self):
        (self.kanban / "thing.md").write_text("placeholder")
        c = Card(id=2, status="todo", title="Thing")
        path = self.store.save_new(c, slug_hint="thing")
        self.assertEqual(path.name, "thing-2.md")

    def test_save_existing_writes_in_place(self):
        c = Card(id=1, status="todo", title="X")
        path = self.store.save_new(c, slug_hint="x")
        c.status = "doing"
        self.store.save_existing(c)
        text = path.read_text()
        self.assertIn("status: doing", text)

    def test_save_existing_requires_path(self):
        c = Card(id=1, status="todo", title="X")
        with self.assertRaises(StoreError):
            self.store.save_existing(c)

    def test_archive_moves_file_into_archived_subdir(self):
        c = Card(id=1, status="done", title="X")
        path = self.store.save_new(c, slug_hint="x")
        self.store.archive(c)
        self.assertFalse(path.exists())
        new_path = self.kanban / "archived" / "x.md"
        self.assertTrue(new_path.exists())
        self.assertEqual(c.path, new_path)
        self.assertTrue(c.archived)

    def test_archive_creates_directory_if_missing(self):
        c = Card(id=1, status="done", title="X")
        self.store.save_new(c, slug_hint="x")
        self.store.archive(c)
        self.assertTrue((self.kanban / "archived").is_dir())

    # -- ID race --------------------------------------------------------------

    def test_concurrent_save_new_assigns_unique_ids(self):
        """Spawn N threads each calling allocate_id+save; all IDs must be distinct."""
        n = 8
        results: list[int] = []
        errors: list[Exception] = []
        lock = threading.Lock()

        def worker(idx: int) -> None:
            try:
                with self.store.id_lock():
                    new_id = self.store.next_id()
                    c = Card(id=new_id, status="todo", title=f"Worker {idx}")
                    self.store.save_new(c, slug_hint=f"worker-{idx}")
                with lock:
                    results.append(new_id)
            except Exception as e:
                with lock:
                    errors.append(e)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)

        self.assertEqual(errors, [], f"workers raised: {errors}")
        self.assertEqual(len(results), n)
        self.assertEqual(sorted(results), list(range(1, n + 1)))

        # All N files exist on disk.
        files = list(self.kanban.glob("*.md"))
        self.assertEqual(len(files), n)


if __name__ == "__main__":
    unittest.main()
