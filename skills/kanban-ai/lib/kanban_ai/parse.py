"""Strict YAML frontmatter parser & emitter for kanban cards.

We support a constrained YAML subset (single-line key:value, inline lists with
square brackets, optional double-quoted strings). This is a deliberate choice:
the emitter refuses values that could inject new fields (newlines, CR), so
hostile or accidental input cannot escape its key on round-trip.
"""
from __future__ import annotations

import re
from typing import Any

# Characters disallowed inside any value we emit. A newline or carriage
# return would terminate the value and inject the rest as new YAML.
_UNSAFE_RE = re.compile(r"[\r\n]")

# Characters that force quoting in the emitter (otherwise the parser
# wouldn't round-trip them cleanly): leading whitespace/sigils, embedded
# colons, brackets, comments, the empty string.
_NEEDS_QUOTING_RE = re.compile(
    r"""(
        ^$                         # empty
        | ^[\s'"\[\]{}@&*?|>!%#`,] # leading sigil / whitespace / quote
        | [:#]\s                   # colon-space or hash-space (YAML key/comment)
        | [\[\],"]                 # brackets, comma, dquote
        | \s$                      # trailing whitespace
    )""",
    re.VERBOSE,
)

# Keys are unrestricted in YAML but we lock them to a sane subset.
_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]*$")


class UnsafeValueError(ValueError):
    """Raised when a string value cannot be safely emitted as YAML frontmatter."""


def ensure_safe_string(s: str) -> None:
    """Raise UnsafeValueError if `s` would corrupt frontmatter on emit."""
    if _UNSAFE_RE.search(s):
        raise UnsafeValueError(
            f"value contains newline or carriage return: {s!r}"
        )


def _strip_bom(text: str) -> str:
    return text.lstrip("﻿")


def split_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """Split a markdown document into (frontmatter dict, body string).

    Returns ({}, text) if no leading `---` block is present. Recognises CRLF.
    Body is returned without the trailing/leading frontmatter markers but
    otherwise verbatim.
    """
    text = _strip_bom(text)
    # Normalise newlines so the line-based parser is uniform; we re-split
    # on these normalised lines, but keep the body raw.
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")

    if not lines or lines[0].strip() != "---":
        return {}, text

    fm: dict[str, Any] = {}
    end_idx = None
    for i in range(1, len(lines)):
        line = lines[i]
        if line.strip() == "---":
            end_idx = i
            break
        if not line.strip():
            continue
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_-]*):\s*(.*?)\s*$", line)
        if not m:
            continue
        key, raw = m.group(1), m.group(2)
        fm[key] = _parse_value(raw)

    if end_idx is None:
        # Open-ended frontmatter — treat as malformed; return what we have plus full text as body.
        return fm, text

    body = "\n".join(lines[end_idx + 1 :])
    # Trim a single leading blank line for cosmetic purity.
    if body.startswith("\n"):
        body = body[1:]
    return fm, body


def _parse_value(raw: str) -> Any:
    """Parse a single YAML value (string, quoted string, or inline list)."""
    raw = raw.strip()
    if raw.startswith("[") and raw.endswith("]"):
        inner = raw[1:-1].strip()
        if not inner:
            return []
        items = []
        for item in _split_inline_list(inner):
            item = item.strip()
            items.append(_unquote(item))
        return items
    return _unquote(raw)


def _split_inline_list(inner: str) -> list[str]:
    """Split `a, "b, c", d` into ['a', '"b, c"', 'd'] — comma-aware of quotes."""
    out, cur, in_quote = [], [], False
    for ch in inner:
        if ch == '"':
            in_quote = not in_quote
            cur.append(ch)
        elif ch == "," and not in_quote:
            out.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    out.append("".join(cur))
    return out


def _unquote(s: str) -> str:
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        return s[1:-1]
    return s


def get_title(body: str, fallback: str) -> str:
    """First H1 (`# ...`) in `body`, or `fallback` if none. Trims trailing whitespace."""
    for line in body.split("\n"):
        if line.startswith("# "):
            return line[2:].rstrip()
    return fallback


def dump_frontmatter(fm: dict[str, Any]) -> str:
    """Emit a YAML frontmatter block. Field order is the dict's insertion order.

    Refuses to emit values containing newlines or carriage returns.
    Quotes any string that would not round-trip cleanly.
    """
    lines = ["---"]
    for key, value in fm.items():
        if not _KEY_RE.match(key):
            raise ValueError(f"invalid frontmatter key: {key!r}")
        lines.append(f"{key}: {_emit_value(value)}")
    lines.append("---")
    return "\n".join(lines) + "\n"


def _emit_value(v: Any) -> str:
    if isinstance(v, list):
        return "[" + ", ".join(_emit_scalar(item) for item in v) + "]"
    return _emit_scalar(v)


def _emit_scalar(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    s = str(v)
    ensure_safe_string(s)
    if _NEEDS_QUOTING_RE.search(s) or " " in s and any(c in s for c in (":", "[", "]", ",", '"')):
        # Escape embedded quotes and emit double-quoted.
        return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return s
