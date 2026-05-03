"""Filesystem store for kanban cards.

Responsibilities:
  - iterate / find cards across `kanban/` and `kanban/archived/`
  - allocate the next ID (under a fcntl lock so concurrent writers can't collide)
  - write new cards atomically (write to temp, fsync, rename)
  - move cards to archived/
"""
from __future__ import annotations

import contextlib
import fcntl
import os
import re
import tempfile
from pathlib import Path
from typing import Iterator, Optional

from .card import Card, CardError

_SLUG_RE = re.compile(r"[^a-z0-9]+")
_ID_LOCK_NAME = ".id.lock"


class StoreError(RuntimeError):
    pass


def slugify(s: str) -> str:
    s = s.strip().lower()
    s = _SLUG_RE.sub("-", s)
    return s.strip("-") or "card"


class Store:
    def __init__(self, kanban_dir: Path):
        self.dir = Path(kanban_dir)
        if not self.dir.is_dir():
            raise StoreError(f"kanban directory not found: {self.dir}")

    @property
    def archived_dir(self) -> Path:
        return self.dir / "archived"

    # -- iteration ------------------------------------------------------------

    def iter_cards(self, include_archived: bool = False) -> Iterator[Card]:
        for path in sorted(self.dir.glob("*.md")):
            if path.name.startswith("."):
                continue
            try:
                yield self._load_path(path, archived=False)
            except CardError:
                continue
        if include_archived and self.archived_dir.is_dir():
            for path in sorted(self.archived_dir.glob("*.md")):
                if path.name.startswith("."):
                    continue
                try:
                    yield self._load_path(path, archived=True)
                except CardError:
                    continue

    def find_by_id(self, card_id: int) -> Optional[Card]:
        for c in self.iter_cards(include_archived=True):
            if c.id == card_id:
                return c
        return None

    def next_id(self) -> int:
        max_id = 0
        for c in self.iter_cards(include_archived=True):
            if c.id > max_id:
                max_id = c.id
        return max_id + 1

    # -- writes ---------------------------------------------------------------

    def save_new(self, card: Card, slug_hint: Optional[str] = None) -> Path:
        """Write a new card to disk, choosing a kebab-case filename.

        The caller is responsible for `card.id` already being unique. To allocate
        an ID safely under concurrency, use `id_lock()` to wrap the (next_id +
        save_new) sequence.
        """
        slug_source = slug_hint if slug_hint is not None else card.title
        slug = slugify(slug_source)
        path = self.dir / f"{slug}.md"
        i = 2
        while path.exists():
            path = self.dir / f"{slug}-{i}.md"
            i += 1

        self._atomic_write(path, card.dump())
        card.path = path
        card.archived = False
        return path

    def save_existing(self, card: Card) -> None:
        """Overwrite the existing card file (atomic). Card must have a `path`."""
        if card.path is None:
            raise StoreError("save_existing requires card.path to be set (load via Store)")
        self._atomic_write(card.path, card.dump())

    def archive(self, card: Card) -> Path:
        """Move the card's file into kanban/archived/ (creating it if needed).

        Card must have a path. Status is left unchanged (caller's responsibility).
        """
        if card.path is None:
            raise StoreError("archive requires card.path to be set")
        if card.archived:
            return card.path
        self.archived_dir.mkdir(exist_ok=True)
        target = self.archived_dir / card.path.name
        i = 2
        while target.exists():
            target = self.archived_dir / f"{card.path.stem}-{i}.md"
            i += 1
        os.replace(card.path, target)
        card.path = target
        card.archived = True
        return target

    # -- hierarchy queries ----------------------------------------------------

    def by_type(self, type_: str, include_archived: bool = False):
        """Yield cards whose `type` matches."""
        for c in self.iter_cards(include_archived=include_archived):
            if c.type == type_:
                yield c

    def children_of(self, parent_id: int, include_archived: bool = False):
        """Yield cards whose `parent_id` matches."""
        for c in self.iter_cards(include_archived=include_archived):
            if c.parent_id == parent_id:
                yield c

    def descendants_of(self, root_id: int, include_archived: bool = False):
        """Yield every card transitively reachable via `parent_id` from `root_id`.

        Iterative BFS. Cycle-safe (visited set prevents infinite loops if a
        malformed card creates one).
        """
        seen: set[int] = set()
        queue: list[int] = [root_id]
        # Materialise once so we can index in-memory; hierarchies are typically small.
        all_cards = list(self.iter_cards(include_archived=include_archived))
        children_index: dict[int, list] = {}
        for c in all_cards:
            if c.parent_id is not None:
                children_index.setdefault(c.parent_id, []).append(c)
        while queue:
            pid = queue.pop(0)
            for child in children_index.get(pid, []):
                if child.id in seen:
                    continue
                seen.add(child.id)
                yield child
                queue.append(child.id)

    # -- locking --------------------------------------------------------------

    @contextlib.contextmanager
    def id_lock(self):
        """Process-safe lock around ID allocation.

        Implemented via fcntl on a sentinel file inside the kanban dir. Held
        only for the duration of the `with` block. Multiple concurrent callers
        across processes serialise on this lock.
        """
        yield from self._flock_yield(self.dir / _ID_LOCK_NAME)

    @contextlib.contextmanager
    def card_lock(self, card_id: int):
        """Per-card lock around read-modify-write sequences (e.g. `move`).

        Two `move` operations on the same card across processes will serialise,
        preventing one's narrative entry or status update from overwriting the
        other's.
        """
        yield from self._flock_yield(self.dir / f".card-{int(card_id)}.lock")

    def _flock_yield(self, lock_path: Path):
        fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)

    # -- internals ------------------------------------------------------------

    def _load_path(self, path: Path, archived: bool) -> Card:
        text = path.read_text(encoding="utf-8")
        card = Card.load(text, filename=path.name, archived=archived)
        card.path = path
        return card

    def _atomic_write(self, path: Path, content: str) -> None:
        # Write to a tempfile in the same directory (so rename is atomic on POSIX),
        # fsync, then rename over the target.
        d = path.parent
        d.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=".tmp.", dir=str(d))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(content)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_name, path)
        except Exception:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(tmp_name)
            raise
