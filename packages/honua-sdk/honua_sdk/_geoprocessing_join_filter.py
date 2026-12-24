"""The SQL filter that a spatial join applies to its join layer."""

from __future__ import annotations

import re

from ._geoprocessing_models import LayerReference

_SQL_QUOTED_RE = re.compile(r"'(?:[^']|'')*'" r'|"(?:[^"]|"")*"')
_OR_RE = re.compile(r"\bOR\b", re.IGNORECASE)


def join_filter(join_layer: LayerReference, join_where: str | None) -> str | None:
    """The one SQL filter the server applies to the join layer."""
    selected = join_layer.to_inputs()
    unsupported = sorted(set(selected) - {"layerId", "where"})
    if unsupported:
        raise ValueError(
            f"The server filters the join layer of a spatial join by SQL only, so it cannot apply {unsupported!r} "
            "from its selection. Use LayerSelection(where=...)."
        )
    clauses = [_join_clause(clause) for clause in (selected.get("where"), join_where) if clause and clause.strip()]
    return " AND ".join(clauses) or None


def _join_clause(clause: str) -> str:
    """*clause* without the brackets around all of it, which the server does not read."""
    clause = clause.strip()
    masked = _SQL_QUOTED_RE.sub(lambda quoted: " " * len(quoted.group()), clause)
    if _OR_RE.search(masked):
        raise ValueError(
            f"The server filters the join layer of a spatial join by comparisons joined by AND only, so it cannot "
            f"apply {clause!r}."
        )
    closing = _closing_brackets(masked)
    if closing is None or "'" in masked or '"' in masked:
        raise ValueError(f"The join filter {clause!r} has a bracket or a quotation mark without its pair.")
    is_wrapped = closing.get(0) == len(clause) - 1 and clause[1:-1].strip()
    return _join_clause(clause[1:-1]) if is_wrapped else clause


def _closing_brackets(text: str) -> dict[int, int] | None:
    """Where each bracket of *text* closes, by where it opens, or ``None`` when one has no pair."""
    opened: list[int] = []
    pairs: dict[int, int] = {}
    for position, character in enumerate(text):
        if character == "(":
            opened.append(position)
        elif character == ")":
            if not opened:
                return None
            pairs[opened.pop()] = position
    return None if opened else pairs
