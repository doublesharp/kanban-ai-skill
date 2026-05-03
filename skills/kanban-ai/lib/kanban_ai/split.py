"""Helpers for `kanban split` — story-splitting assistant.

The split subcommand reads a reference document
(`skills/kanban-ai/references/splitting-patterns.md`) and either:

  - prints the full reference (when no --pattern is given),
  - prints a single pattern's section plus a starter template, or
  - actually creates N empty child cards (with `--commit`).

The pattern-section parser is forgiving: any H2 heading whose lowercased
text contains the pattern keyword is considered a match. The keywords are
defined in PATTERN_KEYWORDS and stay in sync with the headings of the
reference doc.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional


# Map a CLI --pattern alias to the substring we look for in H2 headings of
# splitting-patterns.md (lowercased match). Keep aliases in lockstep with
# the reference doc; tests assert every alias resolves.
PATTERN_KEYWORDS: dict[str, str] = {
    "workflow": "workflow",
    "rules": "rules",
    "happy": "happy",
    "data": "variations in data",
    "interfaces": "interfaces",
    "performance": "performance",
    "operations": "operations",
    "criteria": "acceptance criteria",
    "spike": "spike",
    "roles": "roles",
}


def reference_path() -> Path:
    """Absolute path to the bundled splitting-patterns.md reference."""
    # cli.py lives at .../lib/kanban_ai/cli.py; references at .../references/.
    # __file__ here is .../lib/kanban_ai/split.py — same depth as cli.py.
    return Path(__file__).parent.parent.parent / "references" / "splitting-patterns.md"


def load_reference() -> str:
    return reference_path().read_text(encoding="utf-8")


def list_pattern_aliases() -> list[str]:
    return sorted(PATTERN_KEYWORDS.keys())


def extract_pattern_section(text: str, alias: str) -> Optional[str]:
    """Return the H2 section in `text` whose heading matches `alias`.

    A "section" runs from its `## ` header up to (not including) the next
    `## ` header (or end of document, or the `## Sources` footer).

    Returns None if no matching heading is found.
    """
    keyword = PATTERN_KEYWORDS.get(alias.lower())
    if keyword is None:
        return None

    lines = text.splitlines(keepends=True)
    sections: list[tuple[int, int, str]] = []  # (start, end, header_text)
    cur_start: Optional[int] = None
    cur_header = ""
    for i, line in enumerate(lines):
        if line.startswith("## "):
            if cur_start is not None:
                sections.append((cur_start, i, cur_header))
            cur_start = i
            cur_header = line[3:].strip()
    if cur_start is not None:
        sections.append((cur_start, len(lines), cur_header))

    for start, end, header in sections:
        if header.lower() == "sources":
            continue
        if keyword in header.lower():
            return "".join(lines[start:end]).rstrip("\n") + "\n"
    return None


def starter_template(parent_title: str, n: int) -> str:
    """Render an N-part markdown skeleton for a parent story."""
    out = ["", f"### Starter template — split `{parent_title}` into {n} parts", ""]
    for i in range(1, n + 1):
        out.append(f"#### Part {i}: <title>")
        out.append("")
        out.append("- Acceptance:")
        out.append("- Notes:")
        out.append("")
    return "\n".join(out)


def child_titles(parent_title: str, n: int) -> list[str]:
    """Title for each generated child card. Uses an em-dash separator."""
    return [f"{parent_title} — part {i}" for i in range(1, n + 1)]
