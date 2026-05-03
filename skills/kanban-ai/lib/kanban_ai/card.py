"""Card dataclass: validation, load, dump, narrative append.

A Card is a markdown file with a typed YAML frontmatter header and a free-form
body. Validation is strict at construction time so invalid state never reaches
disk.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from . import parse

STATUSES = ("backlog", "todo", "doing", "done")
PRIORITIES = ("Normal", "High")
TYPES = ("epic", "story", "task", "bug", "spike")
DEFAULT_TYPE = "task"
MAX_TITLE = 200
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ISO_DATETIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


class CardError(ValueError):
    """Raised for any invalid card field, format, or operation."""


@dataclass
class Card:
    id: int
    status: str
    title: str
    priority: str = "Normal"
    blocked_by: list[int] = field(default_factory=list)
    assignee: Optional[str] = None
    due_date: Optional[str] = None
    tags: list[str] = field(default_factory=list)
    started_at: Optional[str] = None
    done_at: Optional[str] = None
    plan_id: Optional[str] = None
    plan_task: Optional[int] = None
    type: str = DEFAULT_TYPE
    parent_id: Optional[int] = None
    body: str = ""
    # The on-disk path, set by Store on load. Not serialised.
    path: Optional[Path] = None
    # True when this card lives under kanban/archived/. Not serialised.
    archived: bool = False

    def __post_init__(self) -> None:
        self._validate()

    # -- validation ----------------------------------------------------------

    def _validate(self) -> None:
        if not isinstance(self.id, int) or self.id < 1:
            raise CardError(f"id must be a positive integer, got {self.id!r}")
        if self.status not in STATUSES:
            raise CardError(
                f"status must be one of {STATUSES}, got {self.status!r}"
            )
        if self.priority not in PRIORITIES:
            raise CardError(
                f"priority must be one of {PRIORITIES}, got {self.priority!r}"
            )
        self._validate_title()
        self._validate_text("assignee", self.assignee)
        self._validate_text("plan_id", self.plan_id)
        if self.due_date is not None and not _DATE_RE.match(self.due_date):
            raise CardError(
                f"due_date must be YYYY-MM-DD, got {self.due_date!r}"
            )
        for ts_field in ("started_at", "done_at"):
            ts = getattr(self, ts_field)
            if ts is not None and not _ISO_DATETIME_RE.match(ts):
                raise CardError(
                    f"{ts_field} must be ISO-8601 UTC (YYYY-MM-DDTHH:MM:SSZ), got {ts!r}"
                )
        if self.blocked_by:
            for b in self.blocked_by:
                if not isinstance(b, int) or b < 1:
                    raise CardError(
                        f"blocked_by entries must be positive integers, got {b!r}"
                    )
        if self.plan_task is not None:
            if not isinstance(self.plan_task, int) or self.plan_task < 1:
                raise CardError(
                    f"plan_task must be a positive integer, got {self.plan_task!r}"
                )
        if self.type not in TYPES:
            raise CardError(f"type must be one of {TYPES}, got {self.type!r}")
        if self.parent_id is not None:
            if not isinstance(self.parent_id, int) or self.parent_id < 1:
                raise CardError(
                    f"parent_id must be a positive integer, got {self.parent_id!r}"
                )
            if self.parent_id == self.id:
                raise CardError(f"parent_id cannot equal id ({self.id})")
        for tag in self.tags:
            self._validate_text("tag", tag)

    def _validate_title(self) -> None:
        if not isinstance(self.title, str) or not self.title.strip():
            raise CardError("title must be a non-empty string")
        if _CONTROL_RE.search(self.title):
            raise CardError(f"title contains control characters: {self.title!r}")
        if "\n" in self.title or "\r" in self.title:
            raise CardError("title contains line breaks")
        if len(self.title) > MAX_TITLE:
            raise CardError(
                f"title exceeds max length {MAX_TITLE} (got {len(self.title)})"
            )

    def _validate_text(self, field_name: str, value: Optional[str]) -> None:
        if value is None:
            return
        if not isinstance(value, str):
            raise CardError(f"{field_name} must be a string, got {type(value).__name__}")
        try:
            parse.ensure_safe_string(value)
        except parse.UnsafeValueError as e:
            raise CardError(f"{field_name}: {e}") from e

    # -- I/O ------------------------------------------------------------------

    @classmethod
    def load(cls, text: str, filename: str, archived: bool = False) -> "Card":
        """Construct a Card from raw file text."""
        fm, body = parse.split_frontmatter(text)
        try:
            id_val = int(fm["id"])
        except KeyError as e:
            raise CardError(f"{filename}: missing required field 'id'") from e
        except (ValueError, TypeError) as e:
            raise CardError(f"{filename}: id must be an integer") from e

        status = fm.get("status")
        if not status:
            raise CardError(f"{filename}: missing required field 'status'")

        blocked_raw = fm.get("blocked_by", []) or []
        try:
            blocked = [int(b) for b in blocked_raw]
        except (ValueError, TypeError) as e:
            raise CardError(f"{filename}: blocked_by must be integer ids") from e

        plan_task_raw = fm.get("plan_task")
        plan_task = int(plan_task_raw) if plan_task_raw not in (None, "") else None

        parent_raw = fm.get("parent_id")
        parent_id = int(parent_raw) if parent_raw not in (None, "") else None

        type_val = (fm.get("type") or DEFAULT_TYPE).strip()

        tags = list(fm.get("tags", []) or [])
        title = parse.get_title(body, fallback=Path(filename).stem)

        return cls(
            id=id_val,
            status=status,
            title=title,
            priority=fm.get("priority", "Normal") or "Normal",
            blocked_by=blocked,
            assignee=fm.get("assignee") or None,
            due_date=fm.get("due_date") or None,
            tags=tags,
            started_at=fm.get("started_at") or None,
            done_at=fm.get("done_at") or None,
            plan_id=fm.get("plan_id") or None,
            plan_task=plan_task,
            type=type_val,
            parent_id=parent_id,
            body=body,
            archived=archived,
        )

    def dump(self) -> str:
        """Render the card as the raw file text (frontmatter + body)."""
        fm: dict = {
            "id": self.id,
            "status": self.status,
            "priority": self.priority,
            "blocked_by": self.blocked_by,
        }
        if self.assignee:
            fm["assignee"] = self.assignee
        if self.due_date:
            fm["due_date"] = self.due_date
        if self.tags:
            fm["tags"] = self.tags
        if self.started_at:
            fm["started_at"] = self.started_at
        if self.done_at:
            fm["done_at"] = self.done_at
        if self.plan_id:
            fm["plan_id"] = self.plan_id
        if self.plan_task is not None:
            fm["plan_task"] = self.plan_task
        if self.type and self.type != DEFAULT_TYPE:
            fm["type"] = self.type
        if self.parent_id is not None:
            fm["parent_id"] = self.parent_id

        head = parse.dump_frontmatter(fm)
        body = self.body or ""
        # Always lead the body with the H1 title.
        if not body.lstrip().startswith("# "):
            body = f"\n# {self.title}\n" + (body if body.startswith("\n") else "\n" + body if body else "")
        return head + body

    # -- narrative ------------------------------------------------------------

    def append_narrative(self, message: str, at: str, by: str = "@claude") -> None:
        """Append `- <at>: <message>. (by <by>)` inside the ## Narrative section.

        If a section after Narrative exists (e.g. `## Concerns`, `## Lint`), the
        entry is inserted just before it — not after the trailing section. This
        preserves Narrative as a contiguous, ordered log even when downstream
        tooling appends new sections.

        Creates the section if absent. Mutates `self.body` in place.
        """
        parse.ensure_safe_string(message)
        parse.ensure_safe_string(by)
        entry = f"- {at}: {message}. (by {by})\n"

        marker = "## Narrative"
        idx = self.body.find(marker)
        if idx == -1:
            sep = "" if self.body.endswith("\n") or not self.body else "\n"
            self.body = (self.body or "") + sep + "\n" + marker + "\n" + entry
            return

        # Find the next H2 section after the Narrative header, if any, so we can
        # insert before it.
        rest = self.body[idx + len(marker):]
        # Walk lines past the marker; first `^## ` at column 0 ends the section.
        next_section_offset = -1
        cursor = 0
        for line in rest.split("\n"):
            if line.startswith("## "):
                next_section_offset = cursor
                break
            cursor += len(line) + 1  # +1 for the newline split removed

        if next_section_offset == -1:
            # Narrative is the last section — append to the end of file.
            self.body = self.body.rstrip("\n") + "\n" + entry
        else:
            # Insert just before the next section, preserving its blank-line
            # separation.
            insert_at = idx + len(marker) + next_section_offset
            head = self.body[:insert_at].rstrip("\n") + "\n" + entry + "\n"
            tail = self.body[insert_at:]
            self.body = head + tail
