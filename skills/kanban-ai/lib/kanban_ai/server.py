"""Local read-only web viewer for the kanban-ai-skill markdown board.

Stdlib-only HTTP server backed by `kanban_ai.store.Store`. Serves a small
single-page UI plus JSON endpoints. SSE pushes a `refresh` event whenever any
card file's mtime changes, so the UI reloads automatically.

Public entrypoint: `run(kanban_dir, host, port, include_archived)`.
CLI: `python -m kanban_ai.server [kanban_dir] [--port N] [--host H]
                                  [--include-archived]`.
"""
from __future__ import annotations

import argparse
import json
import socketserver
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any, Optional
from urllib.parse import parse_qs, urlsplit

from .card import Card, STATUSES
from .store import Store, StoreError

STATIC_DIR = Path(__file__).resolve().parent / "static"

_STATIC_TYPES = {
    "app.js": "application/javascript; charset=utf-8",
    "app.css": "text/css; charset=utf-8",
}


# ---- card serialisation ----------------------------------------------------

def card_to_dict(card: Card, kanban_dir: Path) -> dict[str, Any]:
    """Render a `Card` as the JSON shape expected by the UI."""
    if card.path is not None:
        try:
            filename = card.path.relative_to(kanban_dir).as_posix()
        except ValueError:
            filename = card.path.name
    else:
        filename = ""
    return {
        "id": card.id,
        "status": card.status,
        "priority": card.priority,
        "assignee": card.assignee or "",
        "due_date": card.due_date or "",
        "tags": list(card.tags),
        "blocked_by": list(card.blocked_by),
        "started_at": card.started_at or "",
        "done_at": card.done_at or "",
        "plan_id": card.plan_id or "",
        "plan_task": card.plan_task,
        "title": card.title,
        "body": card.body,
        "archived": card.archived,
        "filename": filename,
    }


def load_cards(kanban_dir: Path, include_archived: bool) -> list[dict[str, Any]]:
    """Load every card via `Store` and convert to JSON-ready dicts."""
    try:
        store = Store(kanban_dir)
    except StoreError:
        return []
    return [
        card_to_dict(c, kanban_dir)
        for c in store.iter_cards(include_archived=include_archived)
    ]


# ---- filtering & stats -----------------------------------------------------

def _multi(qs: dict[str, list[str]], key: str) -> list[str]:
    return [v for v in qs.get(key, []) if v]


def filter_cards(
    cards: list[dict[str, Any]], qs: dict[str, list[str]]
) -> list[dict[str, Any]]:
    statuses = set(_multi(qs, "status"))
    tags = set(_multi(qs, "tag"))
    assignees = set(_multi(qs, "assignee"))
    priorities = set(_multi(qs, "priority"))
    bvals = _multi(qs, "blocked")
    q = " ".join(_multi(qs, "q")).strip().lower()
    bf: Optional[bool] = None
    if bvals:
        v = bvals[0].lower()
        if v in ("1", "true", "yes"):
            bf = True
        elif v in ("0", "false", "no"):
            bf = False
    out: list[dict[str, Any]] = []
    for c in cards:
        if statuses and c["status"] not in statuses:
            continue
        if tags and not (set(c["tags"]) & tags):
            continue
        if assignees and c["assignee"] not in assignees:
            continue
        if priorities and c["priority"] not in priorities:
            continue
        has_b = bool(c["blocked_by"])
        if bf is True and not has_b:
            continue
        if bf is False and has_b:
            continue
        if q and q not in (c["title"] + "\n" + c["body"]).lower():
            continue
        out.append(c)
    return out


def compute_stats(cards: list[dict[str, Any]]) -> dict[str, Any]:
    by_status: dict[str, int] = {s: 0 for s in STATUSES}
    by_assignee: dict[str, int] = {}
    by_tag: dict[str, int] = {}
    blockers: dict[int, int] = {}
    by_id: dict[Any, dict[str, Any]] = {c["id"]: c for c in cards}
    oldest: Optional[dict[str, Any]] = None
    for c in cards:
        by_status[c["status"]] = by_status.get(c["status"], 0) + 1
        if c["assignee"]:
            by_assignee[c["assignee"]] = by_assignee.get(c["assignee"], 0) + 1
        for t in c["tags"]:
            by_tag[t] = by_tag.get(t, 0) + 1
        for b in c["blocked_by"]:
            try:
                bid = int(b)
            except (TypeError, ValueError):
                continue
            blockers[bid] = blockers.get(bid, 0) + 1
        if c["status"] == "doing" and c.get("started_at"):
            if oldest is None or str(c["started_at"]) < str(
                oldest.get("started_at", "")
            ):
                oldest = c
    top: list[dict[str, Any]] = []
    for bid, n in sorted(blockers.items(), key=lambda kv: (-kv[1], kv[0]))[:5]:
        card = by_id.get(bid)
        top.append(
            {
                "id": bid,
                "blocking_count": n,
                "title": card["title"] if card else "",
                "status": card["status"] if card else "",
            }
        )
    odo: Optional[dict[str, Any]] = None
    if oldest is not None:
        odo = {
            "id": oldest["id"],
            "title": oldest["title"],
            "started_at": oldest.get("started_at", ""),
        }
    return {
        "by_status": by_status,
        "by_assignee": by_assignee,
        "by_tag": by_tag,
        "top_blockers": top,
        "oldest_in_doing": odo,
    }


# ---- mtime watcher (drives SSE refresh) ------------------------------------

class MtimeWatcher:
    """Polls the kanban dir once a second; bumps a token on any mtime change."""

    def __init__(self, kanban_dir: Path, include_archived: bool) -> None:
        self.kanban_dir = kanban_dir
        self.include_archived = include_archived
        self._stop = threading.Event()
        self._cv = threading.Condition()
        self._token = 0
        self._last = self._signature()
        threading.Thread(target=self._run, daemon=True).start()

    def _signature(self) -> tuple:
        sig: list[tuple[str, float]] = []
        try:
            sig.append((str(self.kanban_dir), self.kanban_dir.stat().st_mtime))
        except OSError:
            return ()
        for p in sorted(self.kanban_dir.glob("*.md")):
            try:
                sig.append((p.name, p.stat().st_mtime))
            except OSError:
                pass
        arch = self.kanban_dir / "archived"
        if self.include_archived and arch.is_dir():
            for p in sorted(arch.glob("*.md")):
                try:
                    sig.append(("archived/" + p.name, p.stat().st_mtime))
                except OSError:
                    pass
        return tuple(sig)

    def _run(self) -> None:
        while not self._stop.wait(1.0):
            cur = self._signature()
            if cur != self._last:
                self._last = cur
                with self._cv:
                    self._token += 1
                    self._cv.notify_all()

    def token(self) -> int:
        with self._cv:
            return self._token

    def wait_for_change(self, last_token: int, timeout: float) -> int:
        with self._cv:
            if self._token != last_token:
                return self._token
            self._cv.wait(timeout=timeout)
            return self._token

    def stop(self) -> None:
        self._stop.set()
        with self._cv:
            self._cv.notify_all()


# ---- HTTP handler ----------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    server_version = "KanbanViewer/1.0"
    kanban_dir: Path
    include_archived: bool
    watcher: MtimeWatcher

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _send(
        self,
        status: int,
        body: bytes,
        ctype: str,
        headers: Optional[dict[str, str]] = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except BrokenPipeError:
            pass

    def _json(self, payload: Any, status: int = 200) -> None:
        self._send(
            status,
            json.dumps(payload, default=str).encode("utf-8"),
            "application/json; charset=utf-8",
        )

    def _404(self) -> None:
        self._send(404, b"Not Found\n", "text/plain; charset=utf-8")

    def _file(self, path: Path, ctype: str) -> None:
        if not path.is_file():
            self._404()
            return
        self._send(200, path.read_bytes(), ctype)

    def do_GET(self) -> None:  # noqa: N802
        url = urlsplit(self.path)
        path, qs = url.path, parse_qs(url.query, keep_blank_values=False)
        if path in ("/", "/index.html"):
            self._file(STATIC_DIR / "index.html", "text/html; charset=utf-8")
            return
        if path.startswith("/static/"):
            name = path[len("/static/"):]
            ctype = _STATIC_TYPES.get(name)
            if ctype:
                self._file(STATIC_DIR / name, ctype)
            else:
                self._404()
            return
        if path == "/api/cards":
            self._json(
                filter_cards(
                    load_cards(self.kanban_dir, self.include_archived), qs
                )
            )
            return
        if path == "/api/stats":
            self._json(
                compute_stats(load_cards(self.kanban_dir, self.include_archived))
            )
            return
        if path == "/api/events":
            self._stream_events()
            return
        self._404()

    def _stream_events(self) -> None:
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            self.wfile.write(b": connected\n\n")
            self.wfile.flush()
            last_token = self.watcher.token()
            last_ka = time.time()
            while True:
                token = self.watcher.wait_for_change(last_token, timeout=1.0)
                now = time.time()
                if token != last_token:
                    last_token = token
                    ts = time.strftime("%Y-%m-%dT%H:%M:%S")
                    self.wfile.write(
                        f"event: refresh\ndata: {ts}\n\n".encode("utf-8")
                    )
                    self.wfile.flush()
                    last_ka = now
                elif now - last_ka >= 15:
                    self.wfile.write(b": keep-alive\n\n")
                    self.wfile.flush()
                    last_ka = now
        except (BrokenPipeError, ConnectionResetError, OSError):
            return


# ---- server boot -----------------------------------------------------------

class _Server(socketserver.ThreadingMixIn, socketserver.TCPServer):
    daemon_threads = True
    allow_reuse_address = True


def build_server(
    host: str, port: int, kanban_dir: Path, include_archived: bool
) -> _Server:
    """Construct (but do not start) the threading TCP server."""
    watcher = MtimeWatcher(kanban_dir, include_archived)

    class _H(Handler):
        pass

    _H.kanban_dir = kanban_dir
    _H.include_archived = include_archived
    _H.watcher = watcher
    httpd = _Server((host, port), _H)
    httpd._watcher = watcher  # type: ignore[attr-defined]
    return httpd


def run(
    kanban_dir: Path,
    host: str = "127.0.0.1",
    port: int = 8765,
    include_archived: bool = False,
) -> None:
    """Run the viewer until SIGINT. Blocks the calling thread."""
    kanban_dir = Path(kanban_dir).expanduser().resolve()
    if not kanban_dir.is_dir():
        raise StoreError(f"kanban directory not found: {kanban_dir}")
    httpd = build_server(host, port, kanban_dir, include_archived)
    actual = httpd.server_address[1]
    print(f"Kanban viewer running at http://{host}:{actual}")
    print(f"Serving cards from: {kanban_dir}")
    if include_archived:
        print("Including archived cards.")
    print("Press Ctrl+C to stop.")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down.")
    finally:
        httpd.shutdown()
        httpd.server_close()


def main(argv: Optional[list[str]] = None) -> int:
    p = argparse.ArgumentParser(description="Local web viewer for kanban-ai-skill.")
    p.add_argument("kanban_dir", nargs="?", default="kanban")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument(
        "--host",
        default="127.0.0.1",
        help="Bind address; defaults to 127.0.0.1. Use 0.0.0.0 to expose on LAN.",
    )
    p.add_argument("--include-archived", action="store_true")
    args = p.parse_args(argv)

    try:
        run(
            kanban_dir=Path(args.kanban_dir),
            host=args.host,
            port=args.port,
            include_archived=args.include_archived,
        )
    except StoreError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
