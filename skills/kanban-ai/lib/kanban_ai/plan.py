"""Plan parsing and ingestion into kanban cards.

A "plan" is a single markdown file with YAML frontmatter declaring defaults
plus a body containing `### N. Title` task headings. Each task block may
declare marker lines (`**Depends:**`, `**Priority:**`, `**Tags:**`,
`**Assignee:**`, `**Files:**`, `**Acceptance:**`) followed by free-form
description text.

`ingest()` turns each task into a backlog card, allocates IDs under
`Store.id_lock()`, resolves within-plan `Depends:` references to the
freshly-assigned card IDs, and is idempotent on re-runs (matching by
`plan_id` + `plan_task` frontmatter).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import NamedTuple, Optional

from . import parse
from .card import Card
from .store import Store


class PlanError(ValueError):
    """Raised when a plan document is malformed or internally inconsistent."""


# A task heading: `### 1. Title text`. The number is captured as a string and
# converted later so we can quote it back in error messages verbatim.
_TASK_HEADING_RE = re.compile(r"^###\s+(\d+)\.\s+(.+?)\s*$")

# A marker line: `**Field:** value`. Field name is one of the recognised tokens.
_MARKER_RE = re.compile(
    r"^\s*\*\*(Depends|Priority|Tags|Assignee|Files|Acceptance):\*\*\s*(.*?)\s*$"
)

# Comma split, with leading/trailing whitespace trimmed and empty entries dropped.
def _split_csv(s: str) -> list[str]:
    return [p.strip() for p in s.split(",") if p.strip()]


from ._time import now_iso as _now_iso  # noqa: E402,F401


@dataclass
class PlanTask:
    num: int
    title: str
    priority: str
    tags: list[str] = field(default_factory=list)
    assignee: Optional[str] = None
    depends: list[int] = field(default_factory=list)
    files: Optional[str] = None
    acceptance: Optional[str] = None
    description: str = ""


@dataclass
class Plan:
    plan_id: str
    goal: Optional[str] = None
    priority_default: str = "Normal"
    tags_default: list[str] = field(default_factory=list)
    assignee_default: Optional[str] = None
    tasks: list[PlanTask] = field(default_factory=list)
    body_intro: str = ""

    # ------------------------------------------------------------------ load

    @classmethod
    def load(cls, text: str) -> "Plan":
        fm, body = parse.split_frontmatter(text)

        plan_id = fm.get("plan_id")
        if not plan_id:
            raise PlanError("plan frontmatter missing required 'plan_id'")

        goal = fm.get("goal") or None
        priority_default = fm.get("priority_default") or "Normal"
        assignee_default = fm.get("assignee_default") or None

        tags_raw = fm.get("tags_default", []) or []
        if isinstance(tags_raw, str):
            tags_default = _split_csv(tags_raw)
        else:
            tags_default = [str(t).strip() for t in tags_raw if str(t).strip()]

        body_intro, raw_tasks = _split_body_into_tasks(body)
        if not raw_tasks:
            raise PlanError(
                "plan has no tasks (expected '### N. Title' headings under '## Tasks')"
            )

        tasks: list[PlanTask] = []
        for num, title, block in raw_tasks:
            tasks.append(
                _parse_task_block(
                    num=num,
                    title=title,
                    block=block,
                    priority_default=priority_default,
                    tags_default=tags_default,
                    assignee_default=assignee_default,
                )
            )

        # Validate Depends: references — every dep must point at a real task num.
        known = {t.num for t in tasks}
        for t in tasks:
            for d in t.depends:
                if d not in known:
                    raise PlanError(
                        f"task {t.num} depends on unknown task number: {d}"
                    )

        return cls(
            plan_id=str(plan_id),
            goal=goal,
            priority_default=str(priority_default),
            tags_default=tags_default,
            assignee_default=assignee_default,
            tasks=tasks,
            body_intro=body_intro,
        )


# --------------------------------------------------------------------- helpers


def _split_body_into_tasks(body: str) -> tuple[str, list[tuple[int, str, str]]]:
    """Split body into (intro, [(num, title, block_text), ...]).

    `block_text` excludes the `### N. Title` heading line itself.
    """
    lines = body.split("\n")
    intro_lines: list[str] = []
    tasks: list[tuple[int, str, list[str]]] = []
    current: Optional[tuple[int, str, list[str]]] = None

    for line in lines:
        m = _TASK_HEADING_RE.match(line)
        if m:
            if current is not None:
                tasks.append(current)
            num = int(m.group(1))
            title = m.group(2).strip()
            current = (num, title, [])
        elif current is not None:
            current[2].append(line)
        else:
            intro_lines.append(line)

    if current is not None:
        tasks.append(current)

    intro = "\n".join(intro_lines).strip("\n")
    return intro, [(n, t, "\n".join(ls)) for n, t, ls in tasks]


def _parse_task_block(
    *,
    num: int,
    title: str,
    block: str,
    priority_default: str,
    tags_default: list[str],
    assignee_default: Optional[str],
) -> PlanTask:
    """Extract markers + free-form description from one task block."""
    priority: Optional[str] = None
    tags: Optional[list[str]] = None
    assignee: Optional[str] = None
    depends: list[int] = []
    files: Optional[str] = None
    acceptance: Optional[str] = None
    description_lines: list[str] = []

    for line in block.split("\n"):
        m = _MARKER_RE.match(line)
        if not m:
            description_lines.append(line)
            continue
        field_name, value = m.group(1), m.group(2).strip()
        if field_name == "Priority":
            priority = value or None
        elif field_name == "Tags":
            tags = _split_csv(value) if value else []
        elif field_name == "Assignee":
            assignee = value or None
        elif field_name == "Depends":
            for part in _split_csv(value):
                try:
                    depends.append(int(part))
                except ValueError as e:
                    raise PlanError(
                        f"task {num} has non-numeric Depends entry: {part!r}"
                    ) from e
        elif field_name == "Files":
            files = value or None
        elif field_name == "Acceptance":
            acceptance = value or None

    description = "\n".join(description_lines).strip("\n")

    return PlanTask(
        num=num,
        title=title,
        priority=priority if priority is not None else priority_default,
        tags=tags if tags is not None else list(tags_default),
        assignee=assignee if assignee is not None else assignee_default,
        depends=depends,
        files=files,
        acceptance=acceptance,
        description=description,
    )


# --------------------------------------------------------------------- ingest


class IngestResult(NamedTuple):
    created: list[Card]
    skipped: list[Card]
    dry_run: bool


def ingest(
    plan: Plan,
    store: Store,
    by: str = "@claude",
    dry_run: bool = False,
    now: Optional[str] = None,
) -> IngestResult:
    """Convert each task in `plan` into a backlog card under `store`.

    Idempotent: tasks with a card already on disk (matched by `plan_id` +
    `plan_task` frontmatter) go into `skipped` instead of `created`. Within a
    single ingest run, `Depends:` references are resolved to the IDs assigned
    by *this* run; across runs they resolve to the IDs already on disk.

    Holds `store.id_lock()` for the entire run so concurrent ingests can't
    race on `next_id()`.
    """
    timestamp = now if now is not None else _now_iso()

    created: list[Card] = []
    skipped: list[Card] = []

    with store.id_lock():
        # Map plan_task -> existing card id (for skip detection + dep resolution).
        existing_by_task: dict[int, Card] = {}
        for c in store.iter_cards(include_archived=True):
            if c.plan_id == plan.plan_id and c.plan_task is not None:
                existing_by_task[c.plan_task] = c

        # Pre-allocate IDs for new tasks. We deliberately allocate sequentially
        # off `store.next_id()` so the assignment order matches task order in
        # the plan even when some tasks are skipped.
        next_id = store.next_id()
        assigned: dict[int, int] = {}  # task_num -> card id (new or existing)
        for task in plan.tasks:
            if task.num in existing_by_task:
                assigned[task.num] = existing_by_task[task.num].id
            else:
                assigned[task.num] = next_id
                next_id += 1

        for task in plan.tasks:
            if task.num in existing_by_task:
                skipped.append(existing_by_task[task.num])
                continue

            blocked_by = [assigned[d] for d in task.depends]
            body = _build_card_body(task)

            card = Card(
                id=assigned[task.num],
                status="backlog",
                title=task.title,
                priority=task.priority,
                blocked_by=blocked_by,
                assignee=task.assignee,
                tags=list(task.tags),
                plan_id=plan.plan_id,
                plan_task=task.num,
                body=body,
            )
            card.append_narrative(
                f"ingested from plan {plan.plan_id} task {task.num}",
                at=timestamp,
                by=by,
            )

            if not dry_run:
                store.save_new(card, slug_hint=card.title)

            created.append(card)

    return IngestResult(created=created, skipped=skipped, dry_run=dry_run)


def _build_card_body(task: PlanTask) -> str:
    """Construct the markdown body for a card from a parsed task.

    Layout: `# Title`, optional `**Files:**` line, optional `**Acceptance:**`
    line, then any free-form description. The Narrative section is appended
    by the caller via `Card.append_narrative`.
    """
    parts: list[str] = [f"# {task.title}", ""]
    if task.files:
        parts.append(f"**Files:** {task.files}")
    if task.acceptance:
        parts.append(f"**Acceptance:** {task.acceptance}")
    if task.description:
        # Blank line between markers and description for readability.
        if task.files or task.acceptance:
            parts.append("")
        parts.append(task.description)
    # Trailing newline so append_narrative's section header sits cleanly.
    return "\n".join(parts) + "\n"
