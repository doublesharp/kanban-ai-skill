"""Unified Python CLI for the kanban-ai-skill plugin.

Single entry point: `main(argv)` returns an int exit code. Output goes to
stdout (or stderr for errors); we never call `sys.exit` from inside `main()` so
the function stays cheap to test.

Exit codes
----------
0  — success
1  — generic error (missing kanban dir, validation failure, CardError, etc.)
2  — `kanban move <id> doing` rejected because of unmet blockers
"""
from __future__ import annotations

import argparse
import io
import json
import re
import sys
from pathlib import Path
from typing import Iterable, Optional, Sequence

from . import parse
from . import split as _split
from .card import DEFAULT_TYPE, PRIORITIES, STATUSES, TYPES, Card, CardError
from .store import Store, StoreError, slugify
from . import stats as _stats_mod
from . import lint as _lint_mod
from . import _time as _time_mod


# ---------------------------------------------------------------- utilities --

_PIPE_ESCAPE = ("\\", "|")


from ._time import now_iso as _now_iso  # noqa: E402,F401


def _err(msg: str) -> None:
    """Emit `error: <msg>` on stderr (no trailing newline assumed)."""
    print(f"error: {msg}", file=sys.stderr)


def _open_store(kanban_dir: str) -> Optional[Store]:
    try:
        return Store(Path(kanban_dir))
    except StoreError as e:
        _err(str(e))
        return None


def _escape_pipe(s: str) -> str:
    """Escape a pipe in `s` so a `|`-delimited row stays unambiguous.

    Doubles a backslash first (so `\\|` does not collide with a real `|`).
    """
    return s.replace("\\", "\\\\").replace("|", "\\|")


def _sorted_by_id(cards: Iterable[Card]) -> list[Card]:
    return sorted(cards, key=lambda c: c.id)


# ------------------------------------------------------------------- board --


def _stalled_view(cards: Iterable[Card], stalled_days: int) -> list[str]:
    """Render the `--stalled` view: doing cards started >= N days ago."""
    import datetime as _dt
    now = _dt.datetime.now(_dt.timezone.utc)
    threshold = _dt.timedelta(days=stalled_days)
    matches: list[tuple[Card, _dt.timedelta]] = []
    for c in cards:
        if c.archived or c.status != "doing" or not c.started_at:
            continue
        try:
            started = _dt.datetime.strptime(
                c.started_at, "%Y-%m-%dT%H:%M:%SZ"
            ).replace(tzinfo=_dt.timezone.utc)
        except ValueError:
            continue
        age = now - started
        if age >= threshold:
            matches.append((c, age))

    day_word = "day" if stalled_days == 1 else "days"
    out: list[str] = [f"=== STALLED (doing > {stalled_days} {day_word}) ==="]
    if not matches:
        out.append("(no stalled cards)")
        return out
    matches.sort(key=lambda pair: pair[0].id)
    for c, age in matches:
        days = age.total_seconds() / 86400.0
        if days >= 1.0:
            age_str = f"{int(days)}d ago"
        else:
            age_str = f"{int(age.total_seconds() / 3600)}h ago"
        out.append(f"  #{c.id}  {c.title}  (started {age_str})  STALLED")
    return out


def cmd_board(args: argparse.Namespace) -> int:
    store = _open_store(args.kanban)
    if store is None:
        return 1

    if getattr(args, "stalled", False) and getattr(args, "all", False):
        _err("--stalled and --all are mutually exclusive")
        return 1

    if getattr(args, "stalled", False):
        cards = list(store.iter_cards(include_archived=False))
        lines = _stalled_view(cards, stalled_days=int(args.stalled_days))
        sys.stdout.write("\n".join(lines) + "\n")
        return 0

    cards = list(store.iter_cards(include_archived=args.all))
    by_status: dict[str, list[Card]] = {s: [] for s in STATUSES}
    for c in cards:
        if c.status in by_status:
            by_status[c.status].append(c)

    out: list[str] = []
    for status in STATUSES:
        out.append(f"=== {status.upper():<8} ===")
        bucket = _sorted_by_id(by_status[status])
        if not bucket:
            out.append("  (empty)")
        else:
            for c in bucket:
                line = f"  #{c.id} {c.title}"
                if c.priority == "High":
                    line += " [HIGH]"
                if c.blocked_by:
                    line += " [blocked: " + ", ".join(str(b) for b in c.blocked_by) + "]"
                if c.archived:
                    line += " [archived]"
                out.append(line)
        out.append("")
    sys.stdout.write("\n".join(out) + "\n" if out else "")
    return 0


# -------------------------------------------------------------------- next --


def _eligible_for_next(card: Card, by_id: dict[int, Card],
                       assignee_filter: Optional[str]) -> bool:
    if card.archived:
        return False
    if card.status != "todo":
        return False
    if card.assignee:
        if not assignee_filter or card.assignee != assignee_filter:
            return False
    for bid in card.blocked_by:
        b = by_id.get(bid)
        if b is None or b.status != "done":
            return False
    return True


def _matches_tag_filter(card: Card, tags: Sequence[str], all_tags: bool) -> bool:
    """True if `card` matches the supplied tag filter.

    `tags` is a list of (lowercased) target tags. With `all_tags=True`, every
    target tag must appear; otherwise any single match suffices. Comparison is
    exact (not substring), case-insensitive.
    """
    if not tags:
        return True
    card_tags = {t.lower() for t in card.tags}
    if all_tags:
        return all(t in card_tags for t in tags)
    return any(t in card_tags for t in tags)


def cmd_next(args: argparse.Namespace) -> int:
    store = _open_store(args.kanban)
    if store is None:
        return 1
    if args.format not in ("human", "id", "path", "json"):
        _err(f"invalid --format {args.format!r}")
        return 1

    # Build id index from active+archived (so we can resolve blocker statuses).
    all_cards = list(store.iter_cards(include_archived=True))
    by_id = {c.id: c for c in all_cards}

    tag_filter = [t.lower() for t in (getattr(args, "tag", None) or [])]
    all_tags = bool(getattr(args, "all_tags", False))

    candidates = [
        c for c in all_cards
        if _eligible_for_next(c, by_id, args.assignee)
        and _matches_tag_filter(c, tag_filter, all_tags)
    ]
    if not candidates:
        return 0

    # rank: priority High first (0), else 1; then id ascending.
    candidates.sort(key=lambda c: (0 if c.priority == "High" else 1, c.id))
    chosen = candidates[0]

    if args.format == "id":
        print(chosen.id)
    elif args.format == "path":
        print(str(chosen.path) if chosen.path else "")
    elif args.format == "json":
        obj = {
            "id": chosen.id,
            "path": str(chosen.path) if chosen.path else "",
            "title": chosen.title,
        }
        print(json.dumps(obj))
    else:  # human
        line = f"#{chosen.id} {chosen.title}"
        if chosen.priority == "High":
            line += " [HIGH]"
        print(line)
        if chosen.assignee:
            print(f"  assignee: {chosen.assignee}")
        if chosen.tags:
            print("  tags: " + ", ".join(chosen.tags))
        print("  blockers: all resolved")
    return 0


# ----------------------------------------------------------------- blocked --


def cmd_blocked(args: argparse.Namespace) -> int:
    store = _open_store(args.kanban)
    if store is None:
        return 1

    all_cards = list(store.iter_cards(include_archived=True))
    by_id = {c.id: c for c in all_cards}
    active = [c for c in all_cards if not c.archived]

    matches: list[tuple[Card, list[str]]] = []
    for c in _sorted_by_id(active):
        if not c.blocked_by:
            continue
        entries: list[str] = []
        still_blocked = False
        for bid in c.blocked_by:
            b = by_id.get(bid)
            if b is None:
                entries.append(f"#{bid} (NOT FOUND)")
                still_blocked = True
            else:
                if b.status != "done":
                    still_blocked = True
                entries.append(f"#{bid} ({b.status})")
        if not still_blocked:
            continue
        matches.append((c, entries))

    if not matches:
        print("(no matches)")
        return 0

    for c, entries in matches:
        print(f"#{c.id} [{c.status}] {c.title}")
        print("  blocked by: " + ", ".join(entries))
    return 0


# ---------------------------------------------------------------- unblocks --


def _would_unblock(candidate: Card, src_id: int, by_id: dict[int, Card]) -> bool:
    if src_id not in candidate.blocked_by:
        return False
    for bid in candidate.blocked_by:
        if bid == src_id:
            continue
        b = by_id.get(bid)
        if b is None or b.status != "done":
            return False
    return True


def cmd_unblocks(args: argparse.Namespace) -> int:
    store = _open_store(args.kanban)
    if store is None:
        return 1

    active = [c for c in store.iter_cards(include_archived=False)]
    by_id = {c.id: c for c in store.iter_cards(include_archived=True)}

    if args.all:
        for src in _sorted_by_id(active):
            print(f"#{src.id} {src.title}")
            count = 0
            for cand in _sorted_by_id(active):
                if cand.id == src.id or cand.status == "done":
                    continue
                if _would_unblock(cand, src.id, by_id):
                    print(f"  #{cand.id} {cand.title}")
                    count += 1
            print(f"  ({count} unblocked)")
        return 0

    # Single mode.
    if args.id is None:
        _err("unblocks: card id required (or --all)")
        return 1
    src = by_id.get(args.id)
    if src is None:
        _err(f"card #{args.id} not found.")
        return 1
    count = 0
    for cand in _sorted_by_id(active):
        if cand.id == src.id or cand.status == "done":
            continue
        if _would_unblock(cand, src.id, by_id):
            print(f"#{cand.id} {cand.title}")
            count += 1
    print(f"{count} unblocked")
    return 0


# ------------------------------------------------------------------ create --


def _parse_csv_ids(raw: Optional[str]) -> list[int]:
    if not raw:
        return []
    out = []
    for tok in raw.split(","):
        tok = tok.strip()
        if not tok:
            continue
        try:
            out.append(int(tok))
        except ValueError as e:
            raise CardError(f"blocked_by entry not an integer: {tok!r}") from e
    return out


def _parse_csv_strings(raw: Optional[str]) -> list[str]:
    if not raw:
        return []
    return [t.strip() for t in raw.split(",") if t.strip()]


_STORY_TEMPLATES: dict[str, str] = {
    "free": "",
    "connextra": "As a [role], I want [goal], so that [benefit].\n\n",
    "job": "When [situation], I want to [motivation], so I can [outcome].\n\n",
}


def cmd_create(args: argparse.Namespace) -> int:
    store = _open_store(args.kanban)
    if store is None:
        return 1

    # Pre-validate enums so we surface friendly errors before allocating an id.
    if args.status not in STATUSES:
        _err(f"invalid status {args.status!r}; must be one of {STATUSES}")
        return 1
    if args.priority not in PRIORITIES:
        _err(f"invalid priority {args.priority!r}; must be one of {PRIORITIES}")
        return 1

    story_format = getattr(args, "story_format", "free") or "free"
    if story_format not in _STORY_TEMPLATES:
        _err(f"invalid --story-format {story_format!r}; "
             f"must be one of {list(_STORY_TEMPLATES.keys())}")
        return 1

    # --type defaults to DEFAULT_TYPE unless the user passed an explicit value.
    # When --story-format is connextra/job and --type was not given, default
    # to "story" (so the type matches the body shape).
    type_explicit = getattr(args, "type", None)
    if type_explicit is None:
        card_type = "story" if story_format != "free" else DEFAULT_TYPE
    else:
        card_type = type_explicit
    if card_type not in TYPES:
        _err(f"invalid --type {card_type!r}; must be one of {TYPES}")
        return 1

    by = args.by or "@claude"

    try:
        blocked_by = _parse_csv_ids(args.blocked_by)
        tags = _parse_csv_strings(args.tags)

        # Warn (not fatal) on dangling blocker references.
        if blocked_by:
            existing = {c.id for c in store.iter_cards(include_archived=True)}
            for bid in blocked_by:
                if bid not in existing:
                    print(f"warn: blocked_by id {bid} does not exist", file=sys.stderr)

        with store.id_lock():
            new_id = store.next_id()
            now = _now_iso()
            template_prefix = _STORY_TEMPLATES[story_format]
            body = (
                f"\n# {args.title}\n\n"
                f"{template_prefix}"
                f"## Narrative\n"
                f"- {now}: created. (by {by})\n"
            )
            card = Card(
                id=new_id,
                status=args.status,
                title=args.title,
                priority=args.priority,
                blocked_by=blocked_by,
                assignee=args.assignee or None,
                due_date=args.due or None,
                tags=tags,
                type=card_type,
                body=body,
            )
            slug = slugify(args.title)
            path = store.save_new(card, slug_hint=slug)
    except (CardError, StoreError, parse.UnsafeValueError) as e:
        _err(str(e))
        return 1

    print(f"created #{card.id} {card.title} -> {path}")
    return 0


# -------------------------------------------------------------------- move --


def cmd_move(args: argparse.Namespace) -> int:
    store = _open_store(args.kanban)
    if store is None:
        return 1
    if args.status not in STATUSES:
        _err(f"invalid status {args.status!r}; must be one of {STATUSES}")
        return 1

    try:
        card_id = int(args.id)
    except ValueError:
        _err(f"card id must be an integer, got {args.id!r}")
        return 1

    # Per-card lock: serialise concurrent moves on the same card across
    # processes so a second move can't lose the first's narrative entry or
    # status update.
    with store.card_lock(card_id):
        card = store.find_by_id(card_id)
        if card is None:
            _err(f"card #{card_id} not found.")
            return 1

        old_status = card.status
        new_status = args.status

        # Invariant: archived cards must remain status==done. Refuse to mutate
        # status on an archived card to anything else.
        if card.archived and new_status != "done":
            _err(
                f"#{card_id} is in kanban/archived/ and must keep status=done; "
                "move the file out of archived/ first."
            )
            return 1

        # `--archive` only makes sense when moving to done.
        if args.archive and new_status != "done":
            _err("--archive is only valid when moving to done.")
            return 1

        # Blocker enforcement when moving to doing.
        if new_status == "doing":
            all_cards = list(store.iter_cards(include_archived=True))
            by_id = {c.id: c for c in all_cards}
            unmet: list[str] = []
            for bid in card.blocked_by:
                b = by_id.get(bid)
                if b is None:
                    unmet.append(f"#{bid} (missing)")
                elif b.status != "done":
                    unmet.append(f"#{bid} ({b.status})")
            if unmet:
                print(
                    f"error: cannot move #{card_id} to doing; unmet blockers:",
                    file=sys.stderr,
                )
                for u in unmet:
                    print(f"  - {u}", file=sys.stderr)
                print(
                    "hint: finish the listed blockers first, or remove them from blocked_by.",
                    file=sys.stderr,
                )
                return 2

        now = _now_iso()
        card.status = new_status
        if new_status == "doing" and not card.started_at:
            card.started_at = now
        if new_status == "done" and not card.done_at:
            card.done_at = now

        note = f" {args.note.strip()}" if args.note else ""
        by = args.by or "@claude"
        try:
            card.append_narrative(f"moved {old_status} → {new_status}.{note}",
                                  at=now, by=by)
            store.save_existing(card)
        except (CardError, StoreError, parse.UnsafeValueError) as e:
            _err(str(e))
            return 1

        if args.archive and new_status == "done" and not card.archived:
            try:
                store.archive(card)
            except StoreError as e:
                _err(str(e))
                return 1

        print(f"moved #{card.id} {old_status} -> {new_status} ({card.path})")
        return 0


# ------------------------------------------------------------------ claim --


def cmd_claim(args: argparse.Namespace) -> int:
    """Atomically claim card `<id>` for assignee `--as` (default @claude).

    Replaces the hand-rolled read-check-write-reread pattern in role prompts.
    Held under the per-card fcntl lock so concurrent claims serialise; only
    the first claimer wins. A re-claim by the existing assignee is a no-op
    success.
    """
    store = _open_store(args.kanban)
    if store is None:
        return 1

    try:
        card_id = int(args.id)
    except (TypeError, ValueError):
        _err(f"card id must be an integer, got {args.id!r}")
        return 1

    who = args.as_who or "@claude"
    try:
        parse.ensure_safe_string(who)
    except parse.UnsafeValueError as e:
        _err(f"--as: {e}")
        return 1

    with store.card_lock(card_id):
        card = store.find_by_id(card_id)
        if card is None:
            _err(f"card #{card_id} not found.")
            return 1
        if card.archived:
            _err(f"#{card_id} is archived; cannot claim")
            return 1

        existing = card.assignee or ""
        if existing and existing != who:
            print(
                f"error: #{card_id} already claimed by {existing}",
                file=sys.stderr,
            )
            return 1

        if existing == who:
            # No-op success: idempotent re-claim.
            print(f"claimed #{card_id} as {who}")
            return 0

        try:
            card.assignee = who
            card.append_narrative(f"claimed by {who}", at=_now_iso(), by=who)
            store.save_existing(card)
        except (CardError, StoreError, parse.UnsafeValueError) as e:
            _err(str(e))
            return 1

        print(f"claimed #{card_id} as {who}")
        return 0


# ---------------------------------------------------------------- validate --


def cmd_validate(args: argparse.Namespace) -> int:
    store = _open_store(args.kanban)
    if store is None:
        return 1

    errors: list[str] = []
    warnings: list[str] = []

    # We need to surface load failures (missing id/status, bad enum, bad id)
    # which Card.load raises CardError for. Iterate paths directly so we can
    # capture exceptions per-file without the Store filtering them out.
    paths: list[tuple[Path, bool]] = []
    for p in sorted(store.dir.glob("*.md")):
        if p.name.startswith("."):
            continue
        paths.append((p, False))
    if store.archived_dir.is_dir():
        for p in sorted(store.archived_dir.glob("*.md")):
            if p.name.startswith("."):
                continue
            paths.append((p, True))

    cards: list[Card] = []
    for path, is_archived in paths:
        # Filename kebab-case warning.
        stem = path.stem
        if not re.match(r"^[a-z0-9]+(-[a-z0-9]+)*$", stem):
            warnings.append(f"{path}: filename not kebab-case")

        try:
            text = path.read_text(encoding="utf-8")
            card = Card.load(text, filename=path.name, archived=is_archived)
        except CardError as e:
            # Report with a stable prefix so the test substring matches succeed.
            errors.append(f"{path}: {e}")
            continue
        card.path = path
        cards.append(card)

    # Duplicate ids (active + archived).
    seen: dict[int, list[Path]] = {}
    for c in cards:
        seen.setdefault(c.id, []).append(c.path or Path("<no-path>"))
    for cid, plist in sorted(seen.items()):
        if len(plist) > 1:
            errors.append(
                f"duplicate id {cid}: " + ", ".join(str(p) for p in plist)
            )

    by_id: dict[int, Card] = {}
    for c in cards:
        by_id.setdefault(c.id, c)

    for c in cards:
        # Archived must be done.
        if c.archived and c.status != "done":
            errors.append(
                f"{c.path}: archived card has status {c.status!r} (must be done)"
            )
        # Doing with unfinished blocker; dangling blockers.
        for bid in c.blocked_by:
            b = by_id.get(bid)
            if b is None:
                errors.append(
                    f"{c.path}: blocked_by references non-existent id {bid}"
                )
                continue
            if c.status == "doing" and b.status != "done":
                errors.append(
                    f"#{c.id} ({c.path}): status doing but blocker "
                    f"#{bid} is {b.status!r} (not done)"
                )

    # Cycle detection on blocked_by (edges: card -> blocker).
    state: dict[int, int] = {c.id: 0 for c in cards}  # 0 unvisited, 1 in-stack, 2 done
    cycle_path = ""

    def dfs(cid: int) -> bool:
        nonlocal cycle_path
        state[cid] = 1
        node = by_id.get(cid)
        if node:
            for bid in node.blocked_by:
                if bid not in state:
                    continue  # dangling already reported
                if state[bid] == 1:
                    cycle_path = f"{cid} -> {bid}"
                    return False
                if state[bid] == 0 and not dfs(bid):
                    return False
        state[cid] = 2
        return True

    for c in cards:
        if state.get(c.id) == 0:
            if not dfs(c.id):
                errors.append(f"cycle detected in blocked_by graph: {cycle_path}")
                break

    out: list[str] = []
    if not args.quiet:
        for e in errors:
            out.append(f"ERROR: {e}")
        for w in warnings:
            out.append(f"WARN: {w}")
    out.append(f"{len(errors)} errors, {len(warnings)} warnings")
    print("\n".join(out))
    return 0 if not errors else 1


# ------------------------------------------------------------------- search --


def cmd_search(args: argparse.Namespace) -> int:
    store = _open_store(args.kanban)
    if store is None:
        return 1

    cards = _sorted_by_id(store.iter_cards(include_archived=args.all))

    matches: list[Card] = []
    if args.tag is not None:
        target = args.tag.lower()
        for c in cards:
            for t in c.tags:
                if t.lower() == target:
                    matches.append(c)
                    break
    else:
        if not args.term:
            _err("search: term is required (or --tag)")
            return 1
        needle = args.term.lower()
        for c in cards:
            haystack = "\n".join([
                c.title,
                c.body or "",
                c.assignee or "",
                ",".join(c.tags),
            ]).lower()
            if needle in haystack:
                matches.append(c)

    if not matches:
        print("(no matches)")
        return 0
    for c in matches:
        print(f"#{c.id} [{c.status}] {c.title}")
    return 0


# --------------------------------------------------------------------- tags --


def cmd_tags(args: argparse.Namespace) -> int:
    store = _open_store(args.kanban)
    if store is None:
        return 1
    counts: dict[str, int] = {}
    for c in store.iter_cards(include_archived=args.all):
        for t in c.tags:
            counts[t] = counts.get(t, 0) + 1
    # Sort: count desc, then tag alpha.
    items = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    for tag, count in items:
        print(f"{count:>3}  {tag}")
    return 0


# --------------------------------------------------------------------- list --


def cmd_list(args: argparse.Namespace) -> int:
    store = _open_store(args.kanban)
    if store is None:
        return 1
    if not args.no_header:
        print("# id|status|priority|assignee|blocked_by|tags|title")
    cards = _sorted_by_id(store.iter_cards(include_archived=args.all))
    for c in cards:
        row = "|".join([
            str(c.id),
            c.status,
            c.priority,
            c.assignee or "",
            ",".join(str(b) for b in c.blocked_by),
            ",".join(c.tags),
            _escape_pipe(c.title),
        ])
        print(row)
    return 0


# ------------------------------------------------------------------ plan ingest


def cmd_plan_ingest(args: argparse.Namespace) -> int:
    try:
        from . import plan as _plan  # type: ignore
    except ImportError:
        # TODO: kanban_ai.plan is being implemented in parallel; until it lands
        # the ingest subcommand is a stub. Tests gate on its presence via skip.
        _err("plan ingest: kanban_ai.plan module not available yet")
        return 1

    store = _open_store(args.kanban)
    if store is None:
        return 1

    by = args.by or "@claude"
    try:
        text = Path(args.file).read_text(encoding="utf-8")
        plan = _plan.Plan.load(text)
        result = _plan.ingest(
            plan, store, by=by, dry_run=args.dry_run, now=_now_iso(),
        )
    except FileNotFoundError as e:
        _err(str(e))
        return 1
    except (CardError, StoreError, parse.UnsafeValueError) as e:
        _err(str(e))
        return 1
    except Exception as e:  # pragma: no cover - plan-specific errors
        # Surface plan-level errors uniformly.
        _err(str(e))
        return 1

    prefix = "would create" if args.dry_run else "created"
    created = getattr(result, "created", []) or []
    skipped = getattr(result, "skipped", []) or []
    plan_id = getattr(plan, "plan_id", "?")

    for entry in created:
        # `entry` may be a Card or (Card, path) — handle both.
        if isinstance(entry, tuple):
            card, path = entry
        else:
            card = entry
            path = getattr(card, "path", "")
        print(f"{prefix} #{card.id} {card.title} -> {path}")

    print(f"plan {plan_id}: {len(created)} created, {len(skipped)} skipped")
    return 0


# ------------------------------------------------------------ plan draft --


def cmd_plan_draft(args: argparse.Namespace) -> int:
    """Generate a plan-template skeleton from a free-form requirements doc.

    Deterministic; does not call an LLM. Claude or the user fills in the
    `<TBD>` placeholders before running `kanban plan ingest`.
    """
    from . import draft as _draft

    req_path = Path(args.file)
    try:
        text = req_path.read_text(encoding="utf-8")
    except FileNotFoundError as e:
        _err(str(e))
        return 1

    drafted = _draft.parse_requirements(text, fallback_title=req_path.stem)
    date_prefix = _now_iso()[:10]  # YYYY-MM-DD

    rendered = _draft.render_plan(drafted, date_prefix=date_prefix)

    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
    else:
        plans_dir = Path(args.kanban) / "plans"
        plans_dir.mkdir(parents=True, exist_ok=True)
        out_path = plans_dir / f"{date_prefix}-{drafted.plan_id}.md"

    out_path.write_text(rendered, encoding="utf-8")

    if drafted.used_placeholder:
        print(
            f"warn: no bullets / task lines found in {req_path}; "
            "wrote a single placeholder task.",
            file=sys.stderr,
        )

    print(f"drafted plan -> {out_path}")
    print("next steps:")
    print("  1. open the file and replace <TBD> placeholders "
          "(esp. Files: and Acceptance:)")
    print(f"  2. kanban lint --plan {out_path} to find issues")
    print(f"  3. kanban plan ingest {out_path} when ready")
    return 0


# ------------------------------------------------------------------ stats --


def cmd_stats(args: argparse.Namespace) -> int:
    store = _open_store(args.kanban)
    if store is None:
        return 1

    cards = list(store.iter_cards(include_archived=args.all))

    # Late-binding `now_iso` lookup: tests monkeypatch
    # `kanban_ai._time.now_iso`, so we must resolve through the module each
    # call (rather than capturing the original at import time).
    def _now() -> str:
        return _time_mod.now_iso()

    report = _stats_mod.compute_stats(
        cards, stalled_days=args.stalled_days, now_fn=_now,
    )

    if args.format == "json":
        print(json.dumps(report))
    else:
        sys.stdout.write(_stats_mod.render_human(report))
    return 0


# -------------------------------------------------------------------- lint --


def cmd_lint(args: argparse.Namespace) -> int:
    store = _open_store(args.kanban)
    if store is None:
        return 1

    findings: list[_lint_mod.Finding] = []

    if args.card is not None:
        # Lint just one card.
        all_cards = list(store.iter_cards(include_archived=True))
        by_id = {c.id: c for c in all_cards}
        target = by_id.get(args.card)
        if target is None:
            _err(f"card #{args.card} not found.")
            return 1
        findings.extend(_lint_mod.lint_card(target, by_id))
    else:
        # Lint every (active, optionally archived) card.
        all_cards = list(store.iter_cards(include_archived=True))
        by_id = {c.id: c for c in all_cards}
        scope = [c for c in all_cards if args.all or not c.archived]
        for c in scope:
            findings.extend(_lint_mod.lint_card(c, by_id))

    if args.plan:
        try:
            text = Path(args.plan).read_text(encoding="utf-8")
        except FileNotFoundError as e:
            _err(str(e))
            return 1
        findings.extend(_lint_mod.lint_plan_text(text, args.plan))

    if not args.quiet:
        for f in findings:
            print(f.render())
    print(f"{len(findings)} warning{'' if len(findings) == 1 else 's'}")
    return 0 if not findings else 1


# ------------------------------------------------------------------- split --


def cmd_split(args: argparse.Namespace) -> int:
    """Assist Claude in splitting a story into smaller cards.

    Modes:
      - no --pattern: print the full splitting reference and instruct the
        caller to re-run with `--pattern X`.
      - --pattern X: print only that pattern's section plus a starter
        markdown template with N empty child task headings (N defaults to 3).
      - --into N --commit: actually create N child cards (status=backlog,
        type=task, parent_id=<id>, titles "<parent> — part K").

    Without --commit, no files are written; the printed output describes what
    *would* be created.
    """
    store = _open_store(args.kanban)
    if store is None:
        return 1

    try:
        card_id = int(args.id)
    except (TypeError, ValueError):
        _err(f"card id must be an integer, got {args.id!r}")
        return 1

    n = args.into if getattr(args, "into", None) is not None else 3
    if n < 1:
        _err(f"--into must be >= 1, got {n}")
        return 1

    # Acquire id_lock for the duration so any allocated child IDs are atomic
    # vs. concurrent creators (the lock is also re-entered in commit mode).
    with store.id_lock():
        parent = store.find_by_id(card_id)
        if parent is None:
            _err(f"card #{card_id} not found.")
            return 1

        if parent.type != "story":
            print(
                f"warn: #{card_id} type is {parent.type!r}, not 'story'; "
                "splitting anyway.",
                file=sys.stderr,
            )

        # Mode 1: no --pattern → dump the reference and stop.
        if not args.pattern:
            try:
                ref = _split.load_reference()
            except OSError as e:
                _err(f"could not read splitting-patterns reference: {e}")
                return 1
            print(ref.rstrip("\n"))
            print()
            aliases = ", ".join(_split.list_pattern_aliases())
            print(
                f"Re-run with `kanban split {card_id} --pattern <name>` to see a "
                f"single pattern plus a starter template.\nAvailable patterns: {aliases}"
            )
            return 0

        # Mode 2 & 3: --pattern given.
        try:
            ref = _split.load_reference()
        except OSError as e:
            _err(f"could not read splitting-patterns reference: {e}")
            return 1

        section = _split.extract_pattern_section(ref, args.pattern)
        if section is None:
            valid = ", ".join(_split.list_pattern_aliases())
            _err(
                f"unknown pattern {args.pattern!r}; valid patterns: {valid}"
            )
            return 1

        print(section.rstrip("\n"))
        print()
        print(_split.starter_template(parent.title, n))

        titles = _split.child_titles(parent.title, n)

        # Mode 3: --commit → actually create the children.
        if args.commit:
            created_paths: list[Path] = []
            try:
                for title in titles:
                    new_id = store.next_id()
                    now = _now_iso()
                    body = (
                        f"\n# {title}\n\n"
                        f"## Narrative\n"
                        f"- {now}: created via split of #{parent.id}. (by {args.by or '@claude'})\n"
                    )
                    child = Card(
                        id=new_id,
                        status="backlog",
                        title=title,
                        type="task",
                        parent_id=parent.id,
                        body=body,
                    )
                    path = store.save_new(child, slug_hint=slugify(title))
                    created_paths.append(path)
            except (CardError, StoreError, parse.UnsafeValueError) as e:
                _err(str(e))
                return 1

            print()
            for p in created_paths:
                print(f"created -> {p}")
            return 0

        # Mode 2 (no --commit): describe what would happen.
        print()
        print(f"would create {n} child card(s) under #{parent.id}:")
        for title in titles:
            print(f"  - {title}")
        print(f"re-run with --commit to actually create them.")
        return 0


# -------------------------------------------------------------------- role --


def cmd_role(args: argparse.Namespace) -> int:
    """`kanban role <list|show|spawn>` — surface subagent role prompts.

    Resolves prompts from `<skill-dir>/prompts/<slug>.md`. `spawn` does NOT
    actually start a subagent (Python can't); it prints a JSON envelope an
    orchestrator can hand to the Claude Code Agent tool.
    """
    from . import roles as _roles  # lazy import so prompts/ is optional

    sub = args.role_cmd
    if sub == "list":
        try:
            roles = _roles.list_roles()
        except _roles.RoleError as e:
            _err(str(e))
            return 1
        for r in roles:
            print(f"{r.name} | {r.description} | {r.tools}")
        return 0

    if sub == "show":
        try:
            role = _roles.load_role(args.name)
        except _roles.RoleError as e:
            _err(str(e))
            return 1
        sys.stdout.write(role.body if role.body.endswith("\n") else role.body + "\n")
        return 0

    if sub == "spawn":
        try:
            role = _roles.load_role(args.name)
        except _roles.RoleError as e:
            _err(str(e))
            return 1

        card_context: Optional[str] = None
        if args.card is not None:
            store = _open_store(args.kanban)
            if store is None:
                return 1
            try:
                card_id = int(args.card)
            except (TypeError, ValueError):
                _err(f"--card must be an integer, got {args.card!r}")
                return 1
            card = store.find_by_id(card_id)
            if card is None:
                _err(f"card #{card_id} not found.")
                return 1
            card_context = _roles.render_card_context(card)

        envelope = _roles.build_envelope(
            role, card_context=card_context, task=args.task,
        )
        print(json.dumps(envelope))
        return 0

    _err(f"unknown role subcommand: {sub!r}")
    return 1


# ------------------------------------------------------------------- serve --


def cmd_serve(args: argparse.Namespace) -> int:
    try:
        from . import server as _server  # type: ignore
    except ImportError:
        # TODO: kanban_ai.server is being implemented in parallel.
        _err("serve: kanban_ai.server module not available yet")
        return 1
    return _server.run(  # type: ignore[no-any-return]
        kanban_dir=args.kanban,
        host=args.host,
        port=args.port,
        include_archived=args.include_archived,
    )


# ----------------------------------------------------------------- argparse --


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="kanban",
        description="Kanban board CLI — manage markdown card files.",
    )
    sub = p.add_subparsers(dest="cmd", metavar="<command>")
    sub.required = True

    def _add_kanban(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--kanban", default="kanban", metavar="DIR",
                        help="kanban directory (default: kanban)")

    # board
    sp = sub.add_parser("board", help="show cards grouped by status")
    sp.add_argument("--all", action="store_true", help="include archived cards")
    sp.add_argument("--stalled", action="store_true",
                    help="show only doing cards started >= --stalled-days days ago")
    sp.add_argument("--stalled-days", dest="stalled_days", type=int, default=1,
                    help="age threshold in days for --stalled (default 1)")
    _add_kanban(sp)
    sp.set_defaults(func=cmd_board)

    # next
    sp = sub.add_parser("next", help="show the next eligible card")
    sp.add_argument("--assignee", default=None,
                    help="also include cards assigned to this person")
    sp.add_argument("--tag", action="append", default=None, metavar="TAG",
                    help="restrict to cards with this tag (exact, case-insensitive); "
                         "repeatable. Default semantics: any of (OR).")
    sp.add_argument("--all-tags", dest="all_tags", action="store_true",
                    help="require every --tag to be present (AND) instead of OR")
    sp.add_argument("--format", default="human",
                    choices=["human", "id", "path", "json"])
    _add_kanban(sp)
    sp.set_defaults(func=cmd_next)

    # blocked
    sp = sub.add_parser("blocked",
                        help="show active cards still waiting on a blocker")
    _add_kanban(sp)
    sp.set_defaults(func=cmd_blocked)

    # unblocks
    sp = sub.add_parser("unblocks",
                        help="show what becomes ready when a card finishes")
    g = sp.add_mutually_exclusive_group(required=True)
    g.add_argument("id", nargs="?", type=int, default=None)
    g.add_argument("--all", action="store_true",
                   help="for every active card, show what it would unblock")
    _add_kanban(sp)
    sp.set_defaults(func=cmd_unblocks)

    # create
    sp = sub.add_parser("create", help="create a new card")
    sp.add_argument("--title", required=True)
    sp.add_argument("--status", default="backlog")
    sp.add_argument("--priority", default="Normal")
    sp.add_argument("--assignee", default=None)
    sp.add_argument("--due", default=None,
                    help="due date YYYY-MM-DD")
    sp.add_argument("--tags", default=None,
                    help="comma-separated list of tags")
    sp.add_argument("--blocked-by", dest="blocked_by", default=None,
                    help="comma-separated list of blocker ids")
    sp.add_argument("--by", default=None,
                    help="author for narrative entry (default @claude)")
    sp.add_argument("--type", default=None, choices=list(TYPES),
                    help=f"card type: one of {TYPES}")
    sp.add_argument("--story-format", dest="story_format", default="free",
                    choices=["free", "connextra", "job"],
                    help="prepend a story template to the body "
                         "(connextra/job also defaults --type to story)")
    _add_kanban(sp)
    sp.set_defaults(func=cmd_create)

    # move
    sp = sub.add_parser("move", help="move a card between statuses")
    sp.add_argument("id")
    sp.add_argument("status")
    sp.add_argument("--note", default=None)
    sp.add_argument("--archive", action="store_true",
                    help="if moving to done, also archive the file")
    sp.add_argument("--by", default=None)
    _add_kanban(sp)
    sp.set_defaults(func=cmd_move)

    # claim
    sp = sub.add_parser("claim",
                        help="atomically claim a card for an assignee")
    sp.add_argument("id", help="card id to claim")
    sp.add_argument("--as", dest="as_who", default=None, metavar="@WHO",
                    help="assignee handle to claim as (default @claude)")
    _add_kanban(sp)
    sp.set_defaults(func=cmd_claim)

    # validate
    sp = sub.add_parser("validate",
                        help="run integrity checks across the board")
    sp.add_argument("--quiet", action="store_true")
    _add_kanban(sp)
    sp.set_defaults(func=cmd_validate)

    # search
    sp = sub.add_parser("search", help="search by tag or content")
    sp.add_argument("term", nargs="?", default=None,
                    help="search term (substring match across title/body/etc.)")
    sp.add_argument("--tag", default=None,
                    help="exact (case-insensitive) tag match instead of substring search")
    sp.add_argument("--all", action="store_true", help="include archived cards")
    _add_kanban(sp)
    sp.set_defaults(func=cmd_search)

    # tags
    sp = sub.add_parser("tags", help="show tag usage histogram")
    sp.add_argument("--all", action="store_true", help="include archived cards")
    _add_kanban(sp)
    sp.set_defaults(func=cmd_tags)

    # list
    sp = sub.add_parser("list",
                        help="pipe-delimited card listing for machine consumption")
    sp.add_argument("--all", action="store_true", help="include archived cards")
    sp.add_argument("--no-header", action="store_true",
                    help="omit the header line")
    _add_kanban(sp)
    sp.set_defaults(func=cmd_list)

    # plan
    sp = sub.add_parser("plan", help="plan operations")
    plan_sub = sp.add_subparsers(dest="plan_cmd", metavar="<plan-cmd>")
    plan_sub.required = True
    sp_ing = plan_sub.add_parser("ingest", help="ingest a plan file")
    sp_ing.add_argument("file", help="path to a plan file")
    sp_ing.add_argument("--dry-run", action="store_true")
    sp_ing.add_argument("--by", default=None)
    _add_kanban(sp_ing)
    sp_ing.set_defaults(func=cmd_plan_ingest)

    sp_draft = plan_sub.add_parser(
        "draft",
        help="scaffold a plan template from a free-form requirements doc")
    sp_draft.add_argument("file", help="path to a requirements markdown file")
    sp_draft.add_argument("--out", default=None, metavar="FILE",
                          help="output plan path (default: kanban/plans/<plan_id>.md)")
    sp_draft.add_argument("--by", default=None,
                          help="author tag for narrative entries (default @claude)")
    _add_kanban(sp_draft)
    sp_draft.set_defaults(func=cmd_plan_draft)

    # stats
    sp = sub.add_parser("stats", help="flow metrics: WIP, cycle time, throughput")
    sp.add_argument("--all", action="store_true", help="include archived cards")
    sp.add_argument("--format", default="human", choices=["human", "json"])
    sp.add_argument("--stalled-days", dest="stalled_days", type=int, default=7,
                    help="WIP card is STALLED if started more than N days ago "
                         "(default 7)")
    _add_kanban(sp)
    sp.set_defaults(func=cmd_stats)

    # lint
    sp = sub.add_parser("lint", help="advisory INVEST/DoR/placeholder checks")
    sp.add_argument("--plan", default=None, metavar="FILE",
                    help="also lint a plan markdown file")
    sp.add_argument("--card", default=None, type=int, metavar="ID",
                    help="lint just one card by id")
    sp.add_argument("--all", action="store_true", help="include archived cards")
    sp.add_argument("--quiet", action="store_true",
                    help="print only the summary line")
    _add_kanban(sp)
    sp.set_defaults(func=cmd_lint)

    # split
    sp = sub.add_parser("split",
                        help="assist Claude in splitting a story into smaller cards")
    sp.add_argument("id", help="card id to split")
    sp.add_argument("--pattern", default=None,
                    help="splitting pattern alias (workflow, rules, happy, "
                         "data, interfaces, performance, operations, criteria, "
                         "spike, roles)")
    sp.add_argument("--into", type=int, default=None, metavar="N",
                    help="number of child cards (default 3)")
    sp.add_argument("--commit", action="store_true",
                    help="actually create the child cards on disk")
    sp.add_argument("--by", default=None,
                    help="author for narrative entry on created children")
    _add_kanban(sp)
    sp.set_defaults(func=cmd_split)

    # role
    sp = sub.add_parser("role",
                        help="list / show / spawn subagent role prompts")
    role_sub = sp.add_subparsers(dest="role_cmd", metavar="<role-cmd>")
    role_sub.required = True

    sp_list = role_sub.add_parser("list", help="list available roles")
    _add_kanban(sp_list)
    sp_list.set_defaults(func=cmd_role)

    sp_show = role_sub.add_parser("show", help="print a role's full prompt body")
    sp_show.add_argument("name", help="role slug (e.g. implementer)")
    _add_kanban(sp_show)
    sp_show.set_defaults(func=cmd_role)

    sp_spawn = role_sub.add_parser(
        "spawn",
        help="emit a JSON envelope for the Claude Code Agent tool")
    sp_spawn.add_argument("name", help="role slug (e.g. implementer)")
    sp_spawn.add_argument("--card", default=None,
                          help="include this card's details in the prompt context")
    sp_spawn.add_argument("--task", default=None,
                          help="explicit task instruction to append to the prompt")
    _add_kanban(sp_spawn)
    sp_spawn.set_defaults(func=cmd_role)

    # serve
    sp = sub.add_parser("serve", help="run the local viewer HTTP server")
    sp.add_argument("--port", type=int, default=8765)
    sp.add_argument("--host", default="127.0.0.1")
    sp.add_argument("--include-archived", action="store_true")
    _add_kanban(sp)
    sp.set_defaults(func=cmd_serve)

    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    func = getattr(args, "func", None)
    if func is None:
        parser.print_help()
        return 1
    return int(func(args))


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
