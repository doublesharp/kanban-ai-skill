"""Role-prompt loader and prompt-envelope builder.

Each role is a Markdown subagent definition under
`skills/kanban-ai/prompts/<slug>.md` with YAML frontmatter:

    ---
    name: kanban-<slug>
    description: ...
    tools: Read, Edit, ...
    model: inherit
    ---

This module:
  - resolves the prompts directory relative to this file's install location
  - lists the available roles (frontmatter view)
  - loads the full body for a single role
  - assembles the JSON envelope used by `kanban role spawn`

Stdlib only. The orchestrator that consumes the envelope is responsible for
actually invoking a Claude Code subagent — Python cannot do that itself.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from . import parse


# Directory layout: this file is at
#   skills/kanban-ai/lib/kanban_ai/roles.py
# So .parent.parent.parent puts us at skills/kanban-ai/, where the
# `prompts/` directory lives alongside `lib/`.
PROMPTS_DIR = Path(__file__).resolve().parent.parent.parent / "prompts"


@dataclass(frozen=True)
class Role:
    """A loaded role prompt: frontmatter view + raw body."""

    slug: str          # e.g. "implementer"
    name: str          # frontmatter `name`, e.g. "kanban-implementer"
    description: str   # frontmatter `description`
    tools: str         # frontmatter `tools` (raw comma-sep string)
    model: str         # frontmatter `model`
    body: str          # everything after the closing ---
    path: Path         # source file


class RoleError(ValueError):
    """Raised when a role file is missing, malformed, or referenced incorrectly."""


def _prompts_dir() -> Path:
    return PROMPTS_DIR


def _slug_from_path(p: Path) -> str:
    return p.stem


def list_roles() -> list[Role]:
    """Return all roles found under PROMPTS_DIR, sorted by slug.

    Raises RoleError if the directory is missing.
    """
    d = _prompts_dir()
    if not d.is_dir():
        raise RoleError(f"prompts directory not found: {d}")
    roles: list[Role] = []
    for path in sorted(d.glob("*.md")):
        if path.name.startswith("."):
            continue
        try:
            roles.append(load_role(_slug_from_path(path)))
        except RoleError:
            # Skip malformed files in `list`; `show`/`spawn` will surface
            # the specific error.
            continue
    return roles


def load_role(slug: str) -> Role:
    """Load a single role by its slug (filename stem).

    Raises RoleError on missing file or missing frontmatter fields.
    """
    d = _prompts_dir()
    path = d / f"{slug}.md"
    if not path.is_file():
        raise RoleError(f"role not found: {slug!r} (looked at {path})")
    text = path.read_text(encoding="utf-8")
    fm, body = parse.split_frontmatter(text)

    name = fm.get("name") or ""
    if not name:
        raise RoleError(f"{path}: missing `name` in frontmatter")
    description = fm.get("description") or ""
    if not description:
        raise RoleError(f"{path}: missing `description` in frontmatter")

    tools_raw = fm.get("tools")
    if isinstance(tools_raw, list):
        tools = ", ".join(str(t) for t in tools_raw)
    else:
        tools = str(tools_raw or "")
    if not tools.strip():
        raise RoleError(f"{path}: missing `tools` in frontmatter")

    model = str(fm.get("model") or "inherit")

    return Role(
        slug=slug,
        name=name,
        description=description,
        tools=tools,
        model=model,
        body=body,
        path=path,
    )


def build_envelope(role: Role,
                   card_context: Optional[str] = None,
                   task: Optional[str] = None) -> dict:
    """Assemble the JSON-friendly envelope for `kanban role spawn`.

    The orchestrator (Claude in the parent session, or another dispatcher)
    feeds this into the Claude Code Agent tool. We do not invoke the agent
    here — Python cannot — we just shape the prompt.

    Returns a dict with keys:
      - `description`: short string from frontmatter, used as the Agent
        tool's `description` argument.
      - `subagent_type`: the role's frontmatter `name`.
      - `prompt`: the role body plus an appended CONTEXT block listing the
        card details (if any) and the task instruction.
    """
    parts: list[str] = [role.body.rstrip()]

    context_lines: list[str] = []
    if card_context:
        context_lines.append("CONTEXT — CARD DETAILS")
        context_lines.append(card_context.rstrip())
    if task:
        if context_lines:
            context_lines.append("")
        context_lines.append("CONTEXT — TASK INSTRUCTION")
        context_lines.append(task.rstrip())

    if context_lines:
        parts.append("")
        parts.append("---")
        parts.append("")
        parts.extend(context_lines)

    return {
        "description": role.description,
        "subagent_type": role.name,
        "prompt": "\n".join(parts) + "\n",
    }


def render_card_context(card) -> str:
    """Format a Card as a short markdown CONTEXT block.

    Caller passes a `kanban_ai.card.Card`; we read fields directly so the
    helper has no I/O of its own. Returns plain markdown the orchestrator
    will paste into the prompt.
    """
    lines = [
        f"- id: #{card.id}",
        f"- title: {card.title}",
        f"- status: {card.status}",
        f"- type: {card.type}",
        f"- priority: {card.priority}",
    ]
    if card.assignee:
        lines.append(f"- assignee: {card.assignee}")
    if card.tags:
        lines.append(f"- tags: {', '.join(card.tags)}")
    if card.blocked_by:
        lines.append(f"- blocked_by: {', '.join(str(b) for b in card.blocked_by)}")
    if card.parent_id is not None:
        lines.append(f"- parent_id: #{card.parent_id}")
    if card.path is not None:
        lines.append(f"- path: {card.path}")
    body_excerpt = (card.body or "").strip()
    if body_excerpt:
        lines.append("")
        lines.append("CARD BODY:")
        lines.append(body_excerpt)
    return "\n".join(lines)
