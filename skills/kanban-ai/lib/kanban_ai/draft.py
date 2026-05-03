"""Deterministic plan-template scaffolding for `kanban plan draft`.

Reads a free-form requirements document and emits a plan-template skeleton
with placeholder tasks. No LLM involved; the heuristic is purely structural.
Claude (or the user) fills in `Files:` / `Acceptance:` afterwards via the
template's `<TBD>` markers.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

from . import parse
from .store import slugify


# A markdown bullet line: `-`, `*`, or `1.` style.
_BULLET_RE = re.compile(r"^\s*(?:[-*]|\d+\.)\s+(.+?)\s*$")
_H1_RE = re.compile(r"^#\s+(.+?)\s*$")
_H2_RE = re.compile(r"^##\s+(.+?)\s*$")

# Headings whose bullets we treat as task-bearing when present.
_TASK_SECTION_NAMES = ("tasks", "requirements", "features", "steps")
# Sections we copy verbatim into the output (under their own H2 heading).
_COPY_SECTION_NAMES = ("goal", "architecture", "tech stack")


@dataclass
class DraftedPlan:
    title: str
    plan_id: str
    goal: Optional[str] = None
    extra_sections: list[tuple[str, str]] = field(default_factory=list)
    tasks: list[str] = field(default_factory=list)
    used_placeholder: bool = False


def _split_h2_sections(body_lines: list[str]) -> list[tuple[Optional[str], list[str]]]:
    """Split body lines into [(heading_name|None, lines), ...].

    The leading chunk before any `## ` header is returned with `None` as its
    heading. `heading_name` is the raw heading text (lower-cased on lookup),
    not including the `## `.
    """
    sections: list[tuple[Optional[str], list[str]]] = []
    current_name: Optional[str] = None
    current_lines: list[str] = []
    for line in body_lines:
        m = _H2_RE.match(line)
        if m:
            sections.append((current_name, current_lines))
            current_name = m.group(1).strip()
            current_lines = []
        else:
            current_lines.append(line)
    sections.append((current_name, current_lines))
    return sections


def _bullets_in(lines: list[str]) -> list[str]:
    out: list[str] = []
    for line in lines:
        m = _BULLET_RE.match(line)
        if m:
            text = m.group(1).strip()
            if text:
                out.append(text)
    return out


def _section_text(lines: list[str]) -> str:
    return "\n".join(lines).strip("\n")


def parse_requirements(text: str, fallback_title: str) -> DraftedPlan:
    """Parse a requirements document into a `DraftedPlan` skeleton.

    Heuristic:
      - Title = first H1, else `fallback_title`.
      - Tasks = bullets under any `## Tasks|Requirements|Features|Steps`
        section if present; otherwise every bullet in the document body.
      - Verbatim sections: `## Goal`, `## Architecture`, `## Tech Stack`.
    """
    lines = text.splitlines()

    title: Optional[str] = None
    body_start = 0
    for i, line in enumerate(lines):
        m = _H1_RE.match(line)
        if m:
            title = m.group(1).strip()
            body_start = i + 1
            break
    if title is None:
        title = fallback_title

    body = lines[body_start:]
    sections = _split_h2_sections(body)

    # Find task-bearing sections.
    task_section_lines: list[str] = []
    for name, sect_lines in sections:
        if name and name.lower() in _TASK_SECTION_NAMES:
            task_section_lines.extend(sect_lines)

    if task_section_lines:
        task_titles = _bullets_in(task_section_lines)
    else:
        task_titles = _bullets_in(body)

    # Extract copy-through sections.
    goal: Optional[str] = None
    extras: list[tuple[str, str]] = []
    for name, sect_lines in sections:
        if not name:
            continue
        norm = name.lower()
        if norm == "goal":
            goal = _section_text(sect_lines).strip() or None
        elif norm in _COPY_SECTION_NAMES:
            extras.append((name, _section_text(sect_lines)))

    used_placeholder = False
    if not task_titles:
        task_titles = ["Describe the first concrete task"]
        used_placeholder = True

    plan_id = slugify(title)

    return DraftedPlan(
        title=title,
        plan_id=plan_id,
        goal=goal,
        extra_sections=extras,
        tasks=task_titles,
        used_placeholder=used_placeholder,
    )


def render_plan(drafted: DraftedPlan, *, date_prefix: str) -> str:
    """Render a `DraftedPlan` as a plan markdown document.

    `date_prefix` is the `YYYY-MM-DD` string prepended to the slug to form the
    final `plan_id`.
    """
    full_plan_id = f"{date_prefix}-{drafted.plan_id}"

    fm: dict = {
        "plan_id": full_plan_id,
        "priority_default": "Normal",
        "tags_default": [],
    }
    if drafted.goal:
        # The plan parser strips quotes; ensure the goal is a single line so
        # frontmatter survives the round-trip.
        single_line = " ".join(drafted.goal.splitlines()).strip()
        try:
            parse.ensure_safe_string(single_line)
        except parse.UnsafeValueError:
            single_line = single_line.replace("\r", " ").replace("\n", " ")
        fm["goal"] = single_line

    head = parse.dump_frontmatter(fm)

    body_parts: list[str] = ["", f"# {drafted.title}", ""]
    for name, content in drafted.extra_sections:
        body_parts.append(f"## {name}")
        body_parts.append("")
        if content:
            body_parts.append(content)
            body_parts.append("")
    body_parts.append("## Tasks")
    body_parts.append("")
    for i, task_title in enumerate(drafted.tasks, start=1):
        body_parts.append(f"### {i}. {task_title}")
        body_parts.append("**Files:** <TBD>")
        body_parts.append("**Acceptance:** <TBD>")
        body_parts.append("")

    return head + "\n".join(body_parts).rstrip() + "\n"
