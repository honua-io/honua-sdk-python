"""Write the filters of a layer as the one filter that honua-server's processes read.

A process reads comparisons joined by ``AND``, without brackets, ``OR`` or ``BETWEEN``. A layer query reads more, so
a filter that a cursor accepts can be one that a process cannot apply.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

from ._errors import HonuaGpConfigurationError

_VALUE = r"(?:'(?:''|[^'])*'|-?\d+(?:\.\d+)?)"
_FIELD = r"[^\s\d'()<>=!,;][^\s'()<>=!,;]*(?:->>'[^']+')?"
_ALWAYS_TRUE = re.compile(r"1\s*=\s*1|TRUE", re.IGNORECASE)
_COMPARISON = re.compile(
    rf"{_FIELD}(?:"
    rf"\s*(?:NOT\s+LIKE|LIKE|>=|<=|!=|<>|=|>|<)\s*{_VALUE}"
    r"|\s+IS\s+(?:NOT\s+)?NULL"
    rf"|\s+IN\s*\({_VALUE}(?:\s*,\s*{_VALUE})*\))",
    re.IGNORECASE,
)
_TOKEN = re.compile(r"'(?:''|[^'])*'|[^\s'()]+|\s+|['()]")


def process_filter(label: str, *clauses: str | None) -> str | None:
    """Join *clauses* into one process filter, refusing a clause that a process cannot read."""

    parts = [part for clause in clauses if clause and clause.strip() for part in _comparisons(clause)]
    comparisons = [part for part in parts if not _ALWAYS_TRUE.fullmatch(part)]
    refused = next((part for part in comparisons if not _COMPARISON.fullmatch(part)), None)
    if refused is not None:
        raise HonuaGpConfigurationError(
            f"{label} has the filter {refused!r}, which honua-server's processes cannot apply. Use comparisons "
            "joined by AND, such as \"name = 'value' AND age > 18\". For any other filter, make a layer without it "
            "and select the features with SelectLayerByAttribute."
        )
    return " AND ".join(comparisons) or None


def _comparisons(clause: str) -> Iterator[str]:
    """The parts of *clause* between its outer ``AND`` words, each without the brackets around it."""

    for part in _outer_and_parts(clause):
        inner = _without_outer_brackets(part)
        if inner == part:
            yield part
        else:
            yield from _comparisons(inner)


def _outer_and_parts(clause: str) -> list[str]:
    parts = [""]
    depth = 0
    for word in _TOKEN.findall(clause):
        depth += {"(": 1, ")": -1}.get(word, 0)
        if depth == 0 and word.upper() == "AND":
            parts.append("")
        else:
            parts[-1] += word
    return [part.strip() for part in parts]


def _without_outer_brackets(part: str) -> str:
    depth = 0
    read = 0
    for symbol in _TOKEN.findall(part):
        depth += {"(": 1, ")": -1}.get(symbol, 0)
        read += len(symbol)
        if depth == 0:
            is_enclosed = part.startswith("(") and read == len(part)
            return part[1:-1].strip() if is_enclosed else part
    return part


__all__ = ["process_filter"]
