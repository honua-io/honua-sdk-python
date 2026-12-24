#!/usr/bin/env python3
"""What the server's process descriptions say in words, and a check of a tool's request against it.

``scripts/process_contract.py`` holds the names, types and required inputs of every process. This module adds, in
``process-rules.json``, which values an input allows, and which inputs hold a stored layer, a filter, columns or
feature ids. The live job compares the file with the server. After a server pin changes, refresh that file, then
this one::

    HONUA_BASE_URL=http://localhost:8080 HONUA_API_KEY=... HONUA_SERVER_COMMIT=... python -m eval.process_rules
"""

from __future__ import annotations

import json
import os
import re
import sys
from collections.abc import Mapping
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Any

_REPOSITORY = str(Path(__file__).resolve().parents[3])
if _REPOSITORY not in sys.path:
    sys.path.append(_REPOSITORY)

from scripts.process_contract import CANONICAL_PROCESS_ID, ProcessRejectedError, check_execution  # noqa: E402

if TYPE_CHECKING:  # pragma: no cover - typing only
    from honua_sdk import HonuaClient

RULES_PATH = Path(__file__).with_name("process-rules.json")

_ALLOWED_VALUES = re.compile(r"Allowed values: (.+?)(?:\.\s|\.?$)")
_REMARK = re.compile(r"\s*\([^)]*\)")
_WORDINGS = {
    "layer": re.compile(r"(?:Target|Join|Source) layer identifier"),
    "filter": re.compile(r"(?:Optional )?\S+ SQL filter applied to the"),
    "ids": re.compile(r"Comma-separated feature identifiers"),
    "columns": re.compile(r"Comma-separated (?:[\w-]+ )*(?:columns|names|attributes|fields)\b"),
}
_SPELLINGS = {
    "layer": re.compile(r".+/\d+"),
    "columns": re.compile(r"[^,;]+(?:,[^,;]+)*"),
    "ids": re.compile(r"\d+(?:,\d+)*"),
}
_VALUE = r"(?:'(?:''|[^'])*'|-?\d+(?:\.\d+)?)"
_FIELD = r"[a-z_]\w*(?:->>'[^']+')?"
_COMPARISON = re.compile(
    rf"1\s*=\s*1|TRUE|{_FIELD}\s+IS\s+(?:NOT\s+)?NULL|{_FIELD}\s+IN\s*\({_VALUE}(?:\s*,\s*{_VALUE})*\)|"
    rf"{_FIELD}\s*(?:NOT\s+LIKE|LIKE|[<>!]=|<>|[=<>])\s*{_VALUE}",
    re.IGNORECASE,
)
_QUOTED = re.compile(r"'(?:''|[^'])*'")


@cache
def rules() -> dict[str, dict[str, dict[str, Any]]]:
    """The rule of each input that has one, by process id and input name."""

    recorded: dict[str, dict[str, dict[str, Any]]] = json.loads(RULES_PATH.read_text(encoding="utf-8"))["processes"]
    return recorded


def check_request(process_id: str, inputs: Mapping[str, Any]) -> None:
    """Raise ``ProcessRejectedError`` unless *inputs* agree with everything the process description says."""

    check_execution(process_id, inputs)
    if process_id == CANONICAL_PROCESS_ID:
        (step,) = inputs["plan"]["steps"]
        check_request(step["processId"], step["inputs"])
        return
    for name, rule in rules().get(process_id, {}).items():
        if name in inputs and not _follows(rule, str(inputs[name])):
            raise ProcessRejectedError(f"Input '{name}' of process '{process_id}' does not follow {json.dumps(rule)}.")


def _follows(rule: Mapping[str, Any], value: str) -> bool:
    if "allowedValues" in rule:
        allowed = {option.lower() for option in rule["allowedValues"]}
        chosen = value.split(",") if rule.get("isList") else [value]
        return {item.strip().lower() for item in chosen} <= allowed
    if rule["holds"] in _SPELLINGS:
        return _SPELLINGS[rule["holds"]].fullmatch(value) is not None
    return all(_COMPARISON.fullmatch(part.strip()) for part in _split_on_and(value))


def _split_on_and(clause: str) -> list[str]:
    """Split at each ``AND`` outside quotes."""

    masked = _QUOTED.sub(lambda quoted: "'" + "x" * (len(quoted.group()) - 2) + "'", clause)
    edges = [0, *(edge for match in re.finditer(r"\bAND\b", masked, re.IGNORECASE) for edge in match.span())]
    return [clause[start:end] for start, end in zip(edges[::2], [*edges[1::2], len(clause)], strict=True)]


def rule_of(description: str) -> dict[str, Any] | None:
    """The rule that the wording of an input's *description* states."""

    allowed = _ALLOWED_VALUES.search(_REMARK.sub("", description))
    if allowed:
        rule = {"allowedValues": [value.strip() for value in allowed.group(1).split(",")]}
        return {**rule, "isList": True} if description.startswith("Comma-separated") else rule
    return next(({"holds": kind} for kind, wording in _WORDINGS.items() if wording.match(description)), None)


def published_rules(client: HonuaClient) -> dict[str, dict[str, dict[str, Any]]]:
    """Read the rules of every process a running server publishes."""

    root = "/ogc/processes/processes"
    listed = client._request_json("GET", root, params={"limit": 1000})["processes"]
    published = {}
    for process_id in sorted(process["id"] for process in listed):
        described = client._request_json("GET", f"{root}/{process_id}")["inputs"]
        found = {name: rule_of(described[name].get("description", "")) for name in sorted(described)}
        published[process_id] = {name: rule for name, rule in found.items() if rule}
    return {process_id: inputs for process_id, inputs in published.items() if inputs}


def main() -> None:
    from honua_sdk import HonuaClient

    with HonuaClient(os.environ["HONUA_BASE_URL"], api_key=os.environ["HONUA_API_KEY"]) as client:
        lines = (f"    {json.dumps(name)}: {json.dumps(entry)}" for name, entry in published_rules(client).items())
        commit = json.dumps(os.environ["HONUA_SERVER_COMMIT"])
        text = f'{{\n  "serverCommit": {commit},\n  "processes": {{\n' + ",\n".join(lines) + "\n  }\n}\n"
    RULES_PATH.write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
