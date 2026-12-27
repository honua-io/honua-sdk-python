"""The page on where each tool runs lists every tool, its process and the right totals."""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

import eval._stub  # noqa: F401 -- puts the repository's scripts on the import path
from scripts.process_contract import CANONICAL_PROCESS_ID, contract

from honua_gp._compat import COMPAT

_PAGE = (Path(__file__).parents[1] / "docs" / "where-each-tool-runs.md").read_text(encoding="utf-8")
_ROWS = {
    tool: (where, set(re.findall(r"`([^`]+)`", processes)))
    for tool, where, processes in re.findall(r"^\| `([^`]+)` \| ([^|]+) \| ([^|]+) \|", _PAGE, re.MULTILINE)
}


def _names_under(heading: str) -> list[str]:
    section = _PAGE.split(f"## {heading}\n")[1].split("\n## ")[0]
    return [name for name in re.findall(r"`([^`]+)`", section) if name != CANONICAL_PROCESS_ID]


def test_the_page_lists_every_tool_with_its_process() -> None:
    working = {name: entry for name, entry in COMPAT.items() if entry.status != "stub"}

    assert set(_ROWS) == set(working)
    for tool, entry in working.items():
        assert _ROWS[tool][1] >= ({entry.process_id} if entry.process_id else set()), tool
    assert sorted(_names_under("Tools that raise an error")) == sorted(set(COMPAT) - set(working))


def test_the_totals_are_those_of_the_table() -> None:
    totals = dict(re.findall(r"^\| ((?:Server|Client) only|Mixed) \| (\d+) \|$", _PAGE, re.MULTILINE))

    assert {where: int(total) for where, total in totals.items()} == Counter(where for where, _ in _ROWS.values())


def test_the_page_lists_every_process_without_a_tool() -> None:
    used = {CANONICAL_PROCESS_ID}.union(*(processes for _, processes in _ROWS.values()))
    unused = _names_under("Server processes without a tool")

    assert sorted(unused) == sorted(set(contract()) - used)
    assert f"publishes {len(contract())} processes. The tools use {len(used)}," in _PAGE
    assert f"These {len(unused)} have no tool" in _PAGE
