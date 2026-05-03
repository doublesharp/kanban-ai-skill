"""Advisory quality checks against INVEST, Definition-of-Ready, and
forbidden-placeholder rules.

Pure module — no I/O. Callers pass already-loaded `Card`s and (optionally)
plan markdown text; we return a flat list of `Finding`s. The CLI layer
formats and prints them.

Findings are advisory (`WARN:` prefix); structural errors are
`kanban validate`'s job.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, Optional

from .card import Card


@dataclass(frozen=True)
class Finding:
    """One lint warning. `path` is a string (filename or plan path). `line` is
    1-based when available, else None for whole-file findings.
    """
    path: str
    line: Optional[int]
    message: str

    def render(self) -> str:
        if self.line is not None:
            return f"WARN: {self.path}:{self.line}: {self.message}"
        return f"WARN: {self.path}: {self.message}"


# ---------------------------------------------------- rule 1: placeholders --

# (pattern, label) pairs.  The label is what we surface in the warning message
# so users can grep for it. We compile case-insensitive at use site.
_PLACEHOLDERS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"\bTBD\b", re.IGNORECASE), 'TBD'),
    (re.compile(r"\bTODO\b", re.IGNORECASE), 'TODO'),
    (re.compile(r"fill in", re.IGNORECASE), 'fill in'),
    (re.compile(r"handle edge cases", re.IGNORECASE), 'handle edge cases'),
    (re.compile(r"appropriate error handling", re.IGNORECASE),
     'appropriate error handling'),
    (re.compile(r"\bas needed\b", re.IGNORECASE), 'as needed'),
    # `etc.` at end of line (allow trailing whitespace).
    (re.compile(r"\betc\.\s*$", re.IGNORECASE | re.MULTILINE), 'etc.'),
    (re.compile(r"similar to task", re.IGNORECASE), 'similar to task'),
    (re.compile(r"similar to #", re.IGNORECASE), 'similar to #'),
    (re.compile(r"placeholder", re.IGNORECASE), 'placeholder'),
]


def _placeholder_findings(text: str, path: str) -> list[Finding]:
    """Scan `text` line-by-line for forbidden placeholder strings."""
    out: list[Finding] = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        for pat, label in _PLACEHOLDERS:
            if pat.search(line):
                out.append(Finding(
                    path=path,
                    line=line_no,
                    message=f'forbidden placeholder "{label}"',
                ))
    return out


# --------------------------------------------- rule 2: missing acceptance --


_ACCEPT_INLINE_RE = re.compile(r"^\s*\*\*Acceptance:\*\*", re.MULTILINE)
_ACCEPT_HEADER_RE = re.compile(r"^##\s+Acceptance\b", re.MULTILINE)


def _has_acceptance(body: str) -> bool:
    return bool(_ACCEPT_INLINE_RE.search(body) or _ACCEPT_HEADER_RE.search(body))


# --------------------------------------- rule 3: missing verification on done --


_VERIFICATION_HINTS = ("verified", "passed", "PR #", "commit", "tested")


def _narrative_section(body: str) -> str:
    """Return the text of the `## Narrative` section (everything until next H2)."""
    m = re.search(r"^##\s+Narrative\b", body, re.MULTILINE)
    if not m:
        return ""
    rest = body[m.end():]
    next_section = re.search(r"^##\s+\S", rest, re.MULTILINE)
    return rest if next_section is None else rest[:next_section.start()]


def _has_verification(body: str) -> bool:
    narr = _narrative_section(body)
    if not narr:
        return False
    lowered = narr.lower()
    for hint in _VERIFICATION_HINTS:
        if hint.lower() in lowered:
            return True
    return False


# ----------------------------------------------------- rule 4: INVEST flags --


_BULLET_RE = re.compile(r"^\s*-\s+", re.MULTILINE)


def _acceptance_bullet_count(body: str) -> int:
    """Count `- ...` bullets inside the `## Acceptance` section, if present."""
    m = re.search(r"^##\s+Acceptance\b", body, re.MULTILINE)
    if not m:
        return 0
    rest = body[m.end():]
    next_section = re.search(r"^##\s+\S", rest, re.MULTILINE)
    section = rest if next_section is None else rest[:next_section.start()]
    return len(_BULLET_RE.findall(section))


def _invest_findings(card: Card, path: str) -> list[Finding]:
    out: list[Finding] = []
    if card.status not in ("todo", "doing"):
        return out
    body = card.body or ""

    # Small (too large)
    if len(body) > 4000:
        out.append(Finding(
            path=path, line=None,
            message=f"body length {len(body)} chars exceeds 4000 — consider split (INVEST: Small)",
        ))
    bullets = _acceptance_bullet_count(body)
    if bullets > 8:
        out.append(Finding(
            path=path, line=None,
            message=f"acceptance has {bullets} bullets (>8) — too many, consider split (INVEST: Small)",
        ))

    # Estimable (too short, no acceptance)
    if len(body) < 80 and not _has_acceptance(body):
        out.append(Finding(
            path=path, line=None,
            message="body is short and missing acceptance — add more detail (INVEST: Estimable)",
        ))

    # Independent (too many blockers)
    if len(card.blocked_by) > 3:
        out.append(Finding(
            path=path, line=None,
            message=(f"blocked_by has {len(card.blocked_by)} entries — "
                     "consider grouping into a story (INVEST: Independent)"),
        ))

    return out


# --------------------------------------------- rule 6: type / parent rules --


_VALID_PARENT_TYPES = {
    "story": {"epic"},
    "task": {"epic", "story"},
    "bug": {"epic", "story"},
    "spike": {"epic", "story"},
    # `epic` cannot have a parent; we surface that as "wrong-level" too.
}


def _type_parent_findings(card: Card, by_id: dict, path: str) -> list[Finding]:
    out: list[Finding] = []
    if card.parent_id is None:
        return out
    parent = by_id.get(card.parent_id)
    if parent is None:
        out.append(Finding(
            path=path, line=None,
            message=f"parent_id {card.parent_id} does not exist",
        ))
        return out

    valid = _VALID_PARENT_TYPES.get(card.type)
    if valid is None:
        # epic with a parent: flag.
        out.append(Finding(
            path=path, line=None,
            message=f"type={card.type!r} card has parent — epics cannot have parents",
        ))
        return out
    if parent.type not in valid:
        out.append(Finding(
            path=path, line=None,
            message=(f"parent #{parent.id} has type {parent.type!r}; "
                     f"a {card.type!r} card requires parent of type "
                     f"{'/'.join(sorted(valid))}"),
        ))
    return out


# ------------------------------------------------------- per-card driver --


def lint_card(card: Card, by_id: dict) -> list[Finding]:
    """Run every card-level rule. `by_id` indexes the full known-card set."""
    path = str(card.path) if card.path else f"#{card.id}"
    out: list[Finding] = []

    # Rule 1 — placeholders in body.
    out.extend(_placeholder_findings(card.body or "", path))

    # Rule 2 — missing acceptance for non-backlog non-epic cards.
    if card.status in ("todo", "doing", "done") and card.type != "epic":
        if not _has_acceptance(card.body or ""):
            out.append(Finding(
                path=path, line=None,
                message=f"missing acceptance criteria (status={card.status})",
            ))

    # Rule 3 — done card without verification language.
    if card.status == "done":
        if not _has_verification(card.body or ""):
            out.append(Finding(
                path=path, line=None,
                message="status=done but narrative lacks verification entry "
                        "(verified/passed/PR #/commit/tested)",
            ))

    # Rule 4 — INVEST.
    out.extend(_invest_findings(card, path))

    # Rule 6 — type/parent.
    out.extend(_type_parent_findings(card, by_id, path))

    return out


# ----------------------------------------------------- plan-mode driver --


_TASK_HEADING_RE = re.compile(r"^###\s+(\d+)\.\s+(.+?)\s*$", re.MULTILINE)


def lint_plan_text(text: str, path: str) -> list[Finding]:
    """Plan-mode checks. Operates on plan markdown text."""
    out: list[Finding] = []
    out.extend(_placeholder_findings(text, path))

    lines = text.split("\n")
    # Locate task headings + their line numbers + their body slice.
    task_starts: list[tuple[int, int, str]] = []  # (line_no, num, title)
    for idx, line in enumerate(lines, start=1):
        m = re.match(r"^###\s+(\d+)\.\s+(.+?)\s*$", line)
        if m:
            task_starts.append((idx, int(m.group(1)), m.group(2)))

    # Duplicate task numbers.
    seen: dict[int, list[int]] = {}
    for line_no, num, _title in task_starts:
        seen.setdefault(num, []).append(line_no)
    for num, locs in seen.items():
        if len(locs) > 1:
            for ln in locs:
                out.append(Finding(
                    path=path, line=ln,
                    message=(f"duplicate task number {num} — "
                             "tasks must share no numbers"),
                ))

    # Per-task **Files:** / **Acceptance:** / Small heuristic.
    for i, (line_no, num, title) in enumerate(task_starts):
        # Body of the task = lines until the next task heading or EOF.
        body_start = line_no  # 1-based; lines[line_no-1] is the heading
        body_end = (task_starts[i + 1][0] - 1) if i + 1 < len(task_starts) else len(lines)
        body_lines = lines[body_start:body_end]
        body = "\n".join(body_lines)

        if "**Files:**" not in body:
            out.append(Finding(
                path=path, line=line_no,
                message=f"task {num} missing **Files:**",
            ))
        if "**Acceptance:**" not in body:
            out.append(Finding(
                path=path, line=line_no,
                message=f"task {num} missing **Acceptance:**",
            ))
        if len(body) > 4000:
            out.append(Finding(
                path=path, line=line_no,
                message=f"task {num} description > 4000 chars — consider split (INVEST: Small)",
            ))

    return out


# ---------------------------------------------------------------- top-level --


def lint_cards(cards: Iterable[Card]) -> list[Finding]:
    """Convenience: run `lint_card` over an iterable, sharing one `by_id` index."""
    cards = list(cards)
    by_id = {c.id: c for c in cards}
    out: list[Finding] = []
    for c in cards:
        out.extend(lint_card(c, by_id))
    return out
