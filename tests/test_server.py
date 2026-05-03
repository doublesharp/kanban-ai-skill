"""Tests for kanban_ai.server — local kanban web viewer (stdlib only).

Spins up the server in a thread on an ephemeral port pointed at a temp kanban
directory pre-populated with fixture cards.
"""

from __future__ import annotations

import json
import socket
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from kanban_ai import server


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)


def _make_fixture_board(root: Path) -> None:
    _write(root / "auth.md", """---
id: 1
status: doing
priority: High
blocked_by: []
assignee: "@claude"
tags: [auth, backend]
due_date: 2026-03-01
started_at: 2026-02-01T00:00:00Z
---

# Implement Authentication

Body of the auth card.

## Narrative
- 2026-02-01T00:00:00Z: started. (by @claude)
""")
    _write(root / "ui.md", """---
id: 2
status: todo
priority: Normal
blocked_by: [1]
assignee: "@matt"
tags: [frontend]
---

# Build UI

Frontend work, depends on auth.
""")
    _write(root / "research.md", """---
id: 3
status: backlog
priority: Normal
blocked_by: []
tags: [research]
---

# Spike Research

Look into options.
""")
    _write(root / "authority.md", """---
id: 4
status: todo
priority: Normal
blocked_by: []
tags: [authority]
---

# Authority Tag Should Not Match Auth

Substring guard.
""")
    _write(root / "done-card.md", """---
id: 5
status: done
priority: Normal
blocked_by: []
assignee: "@claude"
tags: [auth]
done_at: 2026-04-01T00:00:00Z
---

# Finished Card

It is complete.
""")
    # Archived
    _write(root / "archived" / "old.md", """---
id: 6
status: done
priority: Normal
blocked_by: []
assignee: "@matt"
tags: [legacy]
done_at: 2025-12-15T00:00:00Z
---

# Archived Card

From a previous quarter.
""")


class _ServerHandle:
    def __init__(self, kanban_dir: Path, include_archived: bool = False) -> None:
        self.kanban_dir = kanban_dir
        self.port = _free_port()
        self.host = "127.0.0.1"
        self.httpd = server.build_server(
            host=self.host,
            port=self.port,
            kanban_dir=kanban_dir,
            include_archived=include_archived,
        )
        self.thread = threading.Thread(
            target=self.httpd.serve_forever, daemon=True
        )
        self.thread.start()
        self._wait_ready()

    @property
    def base(self) -> str:
        return f"http://{self.host}:{self.port}"

    def _wait_ready(self, timeout: float = 3.0) -> None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(self.base + "/api/cards", timeout=0.5):
                    return
            except (urllib.error.URLError, ConnectionError):
                time.sleep(0.05)
        raise RuntimeError("server did not become ready")

    def get_json(self, path: str):
        with urllib.request.urlopen(self.base + path, timeout=2) as r:
            return json.loads(r.read().decode("utf-8"))

    def get_status(self, path: str) -> int:
        try:
            with urllib.request.urlopen(self.base + path, timeout=2) as r:
                return r.status
        except urllib.error.HTTPError as e:
            return e.code

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.kanban = Path(cls.tmp.name) / "kanban"
        _make_fixture_board(cls.kanban)
        cls.handle = _ServerHandle(cls.kanban, include_archived=False)
        cls.handle_archived = _ServerHandle(cls.kanban, include_archived=True)

    @classmethod
    def tearDownClass(cls):
        cls.handle.stop()
        cls.handle_archived.stop()
        cls.tmp.cleanup()

    def test_index_html_served(self):
        self.assertEqual(self.handle.get_status("/"), 200)

    def test_static_assets(self):
        self.assertEqual(self.handle.get_status("/static/app.js"), 200)
        self.assertEqual(self.handle.get_status("/static/app.css"), 200)

    def test_unknown_404(self):
        self.assertEqual(self.handle.get_status("/nope"), 404)

    def test_static_traversal_blocked(self):
        # Anything not in the whitelist should 404 (no path traversal).
        self.assertEqual(self.handle.get_status("/static/../serve.py"), 404)
        self.assertEqual(self.handle.get_status("/static/unknown.txt"), 404)

    def test_cards_returns_active_only_by_default(self):
        cards = self.handle.get_json("/api/cards")
        ids = sorted(c["id"] for c in cards)
        self.assertEqual(ids, [1, 2, 3, 4, 5])
        c = cards[0]
        for key in (
            "id",
            "status",
            "priority",
            "assignee",
            "due_date",
            "tags",
            "blocked_by",
            "started_at",
            "done_at",
            "plan_id",
            "plan_task",
            "title",
            "body",
            "archived",
            "filename",
        ):
            self.assertIn(key, c)
        self.assertIsInstance(c["tags"], list)
        self.assertIsInstance(c["blocked_by"], list)

    def test_cards_includes_archived_when_enabled(self):
        cards = self.handle_archived.get_json("/api/cards")
        ids = sorted(c["id"] for c in cards)
        self.assertEqual(ids, [1, 2, 3, 4, 5, 6])
        archived = [c for c in cards if c["id"] == 6][0]
        self.assertTrue(archived["archived"])

    def test_filter_status_doing(self):
        cards = self.handle.get_json("/api/cards?status=doing")
        self.assertEqual([c["id"] for c in cards], [1])

    def test_filter_tag_exact_match(self):
        # 'auth' should match cards with auth tag, but NOT 'authority'
        cards = self.handle.get_json("/api/cards?tag=auth")
        ids = sorted(c["id"] for c in cards)
        self.assertEqual(ids, [1, 5])  # not 4 (authority)

    def test_filter_tag_substring_does_not_match(self):
        # tag=back must NOT match 'backend'
        cards = self.handle.get_json("/api/cards?tag=back")
        self.assertEqual(cards, [])

    def test_filter_tag_or_within_key(self):
        cards = self.handle.get_json("/api/cards?tag=auth&tag=frontend")
        ids = sorted(c["id"] for c in cards)
        self.assertEqual(ids, [1, 2, 5])

    def test_filter_q_case_insensitive(self):
        cards = self.handle.get_json("/api/cards?q=AUTHENTICATION")
        ids = sorted(c["id"] for c in cards)
        self.assertEqual(ids, [1])

    def test_filter_q_searches_body(self):
        cards = self.handle.get_json("/api/cards?q=depends%20on%20auth")
        ids = sorted(c["id"] for c in cards)
        self.assertEqual(ids, [2])

    def test_filter_assignee(self):
        cards = self.handle.get_json("/api/cards?assignee=%40matt")
        ids = sorted(c["id"] for c in cards)
        self.assertEqual(ids, [2])

    def test_filter_priority(self):
        cards = self.handle.get_json("/api/cards?priority=High")
        ids = sorted(c["id"] for c in cards)
        self.assertEqual(ids, [1])

    def test_filter_blocked_true(self):
        cards = self.handle.get_json("/api/cards?blocked=true")
        ids = sorted(c["id"] for c in cards)
        self.assertEqual(ids, [2])

    def test_filter_blocked_false(self):
        cards = self.handle.get_json("/api/cards?blocked=false")
        ids = sorted(c["id"] for c in cards)
        self.assertEqual(ids, [1, 3, 4, 5])

    def test_filter_combined_and_across_keys(self):
        cards = self.handle.get_json(
            "/api/cards?status=done&assignee=%40claude"
        )
        ids = sorted(c["id"] for c in cards)
        self.assertEqual(ids, [5])

    def test_stats_shape(self):
        stats = self.handle.get_json("/api/stats")
        for key in (
            "by_status",
            "by_assignee",
            "by_tag",
            "top_blockers",
            "oldest_in_doing",
        ):
            self.assertIn(key, stats)
        self.assertEqual(stats["by_status"].get("doing"), 1)
        self.assertEqual(stats["by_status"].get("todo"), 2)
        self.assertEqual(stats["by_status"].get("backlog"), 1)
        self.assertEqual(stats["by_status"].get("done"), 1)
        # Card 1 is blocking card 2, so id 1 should appear in top_blockers
        ids_in_top = [b["id"] for b in stats["top_blockers"]]
        self.assertIn(1, ids_in_top)

    def test_events_emits_keepalive_within_2s(self):
        req = urllib.request.Request(self.handle.base + "/api/events")
        deadline = time.time() + 2.5
        with urllib.request.urlopen(req, timeout=3) as resp:
            self.assertEqual(
                resp.headers.get("Content-Type", "").split(";")[0],
                "text/event-stream",
            )
            chunk = b""
            while time.time() < deadline:
                line = resp.readline()
                if line:
                    chunk += line
                    break
            self.assertTrue(chunk, "no SSE output within 2s")


if __name__ == "__main__":
    unittest.main()
