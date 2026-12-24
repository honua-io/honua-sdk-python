"""SQL filters in the form that a server process reads: comparisons joined by ``AND``, without brackets around them."""

from __future__ import annotations

import re

from ._geoprocessing_models import LayerReference

_SQL_QUOTED_RE = re.compile(r"'(?:[^']|'')*'" r'|"(?:[^"]|"")*"')
_OR_RE = re.compile(r"\bOR\b", re.IGNORECASE)
_ENDS_IN_AND_RE = re.compile(r"\bAND$", re.IGNORECASE)
#: The letters of ``AND`` and the one before it, which tells it from the end of a longer word.
_WORD_BEFORE_AND = 4
_PRECEDES_AND_RE = re.compile(r"\s*(?:$|\)|AND\b)", re.IGNORECASE)


def join_filter(join_layer: LayerReference, join_where: str | None) -> str | None:
    """The one SQL filter the server applies to the join layer."""
    selected = join_layer.to_inputs()
    unsupported = sorted(set(selected) - {"layerId", "where"})
    if unsupported:
        raise ValueError(
            f"The server filters the join layer of a spatial join by SQL only, so it cannot apply {unsupported!r} "
            "from its selection. Use LayerSelection(where=...)."
        )
    return process_filter(selected.get("where"), join_where)


def process_filter(*clauses: str | None) -> str | None:
    """Join *clauses* with ``AND`` into one filter that a server process accepts, or return ``None`` without any."""
    return " AND ".join(_comparisons(clause.strip()) for clause in clauses if clause and clause.strip()) or None


def _comparisons(clause: str) -> str:
    """*clause* without the brackets that only group comparisons, which the server does not read."""
    masked = _SQL_QUOTED_RE.sub(lambda quoted: "." * len(quoted.group()), clause)
    if _OR_RE.search(masked):
        raise ValueError(
            f"A server process filters by comparisons joined by AND only, so it cannot apply {clause!r}."
        )
    closing = _closing_brackets(masked)
    if closing is None or "'" in masked or '"' in masked:
        raise ValueError(f"The filter {clause!r} has a bracket or a quotation mark without its pair.")
    grouping = {
        position
        for opened, closed in closing.items()
        if _follows_and(masked[:opened].rstrip())
        and _PRECEDES_AND_RE.match(masked, closed + 1)
        and masked[opened + 1 : closed].strip()
        for position in (opened, closed)
    }
    return "".join(
        text if position not in grouping else _space_between(clause, position) for position, text in enumerate(clause)
    ).strip()


def _follows_and(before: str) -> bool:
    """Whether what comes after *before* is a whole condition: the first one, or one joined by ``AND``."""
    return before[-1:] in ("", "(") or _ENDS_IN_AND_RE.search(before[-_WORD_BEFORE_AND:]) is not None


def _space_between(clause: str, position: int) -> str:
    """What replaces the bracket at *position*: a space where it alone kept two words apart."""
    around = clause[max(position - 1, 0)] + clause[min(position + 1, len(clause) - 1)]
    return "" if any(map(str.isspace, around)) else " "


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
