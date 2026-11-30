"""Shared minimal YAML frontmatter parser for repository documentation and skill gates."""

from __future__ import annotations

import re

SCALAR_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_-]*):\s*(.*)$")


def _unquote(raw: str) -> str:
    value = raw.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        return value[1:-1]
    return value


def _split_frontmatter_lines(text: str) -> tuple[list[str] | None, str, str | None]:
    """Split leading ``---`` frontmatter lines from the remaining document body."""
    if not text.startswith("---\n") and not text.startswith("---\r\n"):
        return None, text, None
    lines = text.splitlines(keepends=True)
    header: list[str] = []
    for index, raw in enumerate(lines[1:], start=1):
        if raw.strip() == "---":
            return header, "".join(lines[index + 1 :]), None
        header.append(raw.rstrip("\r\n"))
    return header, "", "frontmatter fence was never closed"


def parse_scalar_frontmatter(text: str) -> tuple[dict[str, str] | None, str | None]:
    """Parse scalar-only ``key: value`` frontmatter for OKF bundle pages."""
    header, _, error = _split_frontmatter_lines(text)
    if header is None:
        return None, None
    fields: dict[str, str] = {}
    for offset, raw in enumerate(header, start=2):
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        match = SCALAR_RE.match(raw)
        if not match:
            return fields, f"line {offset} is not a `key: value` scalar: {raw.strip()!r}"
        fields[match.group(1)] = _unquote(match.group(2))
    return fields, error


def parse_skill_frontmatter(text: str) -> tuple[dict[str, str | list[str]] | None, str, str | None]:
    """Parse scalar and inline-list frontmatter for SKILL.md files."""
    header, body, error = _split_frontmatter_lines(text)
    if header is None:
        return None, "", "missing YAML frontmatter (must start with '---')"
    fields: dict[str, str | list[str]] = {}
    for offset, raw in enumerate(header, start=2):
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        match = SCALAR_RE.match(raw)
        if not match:
            return None, "", f"line {offset} is not a `key: value` entry: {raw.strip()!r}"
        key, val = match.group(1), match.group(2).strip()
        if val.startswith("[") and val.endswith("]"):
            inner = val[1:-1].strip()
            fields[key] = [] if not inner else [_unquote(item) for item in inner.split(",")]
        else:
            fields[key] = _unquote(val)
    if error:
        return None, "", error
    return fields, body, None
