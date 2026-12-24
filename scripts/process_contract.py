#!/usr/bin/env python3
"""The process inputs the pinned Honua Server declares, and a check that refuses what the server refuses.

``conformance/process-contract.json`` holds the inputs of every process the pinned server publishes. The offline
test servers check each execution against it, so a request the server would answer with 400 or 404 fails there too.
The conformance job compares the file with the live server. After a server pin changes, refresh it::

    HONUA_BASE_URL=http://localhost:8080 HONUA_API_KEY=... python -m scripts.process_contract --refresh
"""

from __future__ import annotations

import argparse
import base64
import binascii
import json
import math
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import cache
from http import HTTPStatus
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover - typing only
    from honua_sdk import HonuaClient

CONTRACT_PATH = Path(__file__).resolve().parents[1] / "conformance" / "process-contract.json"
CANONICAL_PROCESS_ID = "honua-geoprocessing"

_GEOJSON_MEDIA_TYPE = "application/geo+json"
_FEATURE_URI_SCHEMES = ("data:", "honua-feature-stream:", "http:", "https:")
_GEOJSON_GEOMETRY_TYPES = frozenset({
    "Point", "MultiPoint", "LineString", "MultiLineString", "Polygon", "MultiPolygon", "GeometryCollection",
    "Feature", "FeatureCollection",
})
_JSON_ARRAY_INPUTS = frozenset({"groupKeys"})
_JSON_TEXT_INPUTS = frozenset({"outStatistics", "geometry"})


@dataclass
class ProcessRejectedError(Exception):
    """An execution request that the server answers with an error."""

    detail: str
    title: str = "Invalid process input"
    status_code: int = HTTPStatus.BAD_REQUEST

    def __str__(self) -> str:
        return self.detail

    @property
    def problem(self) -> dict[str, Any]:
        return {"type": "about:blank", "title": self.title, "status": int(self.status_code), "detail": self.detail}


@cache
def contract() -> dict[str, dict[str, Any]]:
    """The declared contract of every published process, keyed by process id."""
    processes: dict[str, dict[str, Any]] = json.loads(CONTRACT_PATH.read_text(encoding="utf-8"))
    return processes


def condensed(description: Mapping[str, Any]) -> dict[str, Any]:
    """Keep the part of a process description that a request must agree with."""
    return {
        "jobControlOptions": sorted(description["jobControlOptions"]),
        "inputs": {
            name: {"minOccurs": declared.get("minOccurs", 1), "schema": declared["schema"]}
            for name, declared in sorted(description["inputs"].items())
        },
        "outputs": sorted(description["outputs"]),
    }


def description_of(process_id: str) -> dict[str, Any]:
    """The process description the server would return, without its prose."""
    declared = _declared(process_id)
    outputs = {name: {"schema": {"type": "object"}} for name in declared["outputs"]}
    return {"id": process_id, "title": process_id, "version": "1.0.0", **declared, "outputs": outputs}


def check_execution(process_id: str, inputs: Mapping[str, Any]) -> None:
    """Raise :class:`ProcessRejectedError` unless the pinned server would accept *inputs*."""
    declared = _declared(process_id)["inputs"]
    for name, value in inputs.items():
        if name not in declared:
            raise ProcessRejectedError(f"Unknown input '{name}' for process '{process_id}'.")
        if value is None:
            raise ProcessRejectedError(f"Input '{name}' must not be null.")
    for name, rule in declared.items():
        _check_input(process_id, (name, rule), inputs.get(name))
    if process_id == CANONICAL_PROCESS_ID:
        _check_plan(inputs["plan"])


def _declared(process_id: str) -> dict[str, Any]:
    declared = contract().get(process_id)
    if declared is None:
        detail = f"Process '{process_id}' does not exist."
        raise ProcessRejectedError(detail, title="No such process", status_code=HTTPStatus.NOT_FOUND)
    return declared


def _check_input(process_id: str, declared: tuple[str, Mapping[str, Any]], value: Any) -> None:
    name, rule = declared
    if value is None or (isinstance(value, str) and not value.strip()):
        if rule["minOccurs"]:
            raise _invalid_plan(f"MISSING_REQUIRED_PARAMETER: '{name}' of process '{process_id}'.")
        return
    if not _matches(name, rule["schema"], value):
        raise _invalid_plan(f"INVALID_PARAMETER_VALUE: '{name}' of process '{process_id}'.")


def _invalid_plan(detail: str) -> ProcessRejectedError:
    return ProcessRejectedError(f"Plan failed catalog validation: {detail}", title="Invalid analysis plan")


def _check_plan(plan: Any) -> None:
    steps = plan.get("steps") if isinstance(plan, Mapping) else None
    if isinstance(plan, Mapping) and not isinstance(plan.get("planId"), str):
        raise ProcessRejectedError("The analysis plan must contain a string 'planId' property.")
    if not isinstance(steps, list) or not steps:
        raise _invalid_plan("a plan needs steps.")
    if len(steps) > 1:
        raise _invalid_plan("Multi-step plans are not executable on the direct submit path.")
    check_execution(steps[0]["processId"], steps[0]["inputs"])


def _matches(name: str, schema: Mapping[str, Any], value: Any) -> bool:
    options = schema.get("oneOf")
    if options is None:
        return _TYPE_CHECKS[schema["type"]](name, value)
    takes_wkb = any(option.get("format") == "byte" for option in options)
    if isinstance(value, Mapping):
        accepted = _GEOJSON_GEOMETRY_TYPES if takes_wkb else {"FeatureCollection"}
        return value.get("type") in accepted
    if not isinstance(value, str):
        return False
    return _is_base64_wkb(value) if takes_wkb else value.startswith(_FEATURE_URI_SCHEMES)


def _is_base64_wkb(value: Any) -> bool:
    try:
        encoded = base64.b64decode(value, validate=True)
    except (binascii.Error, TypeError, ValueError):
        return False
    return encoded[:1] in (b"\x00", b"\x01")


def _is_number(name: str, value: Any) -> bool:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return False
    is_allowed = math.isfinite(number) and not (name == "distance" and number < 0)
    return is_allowed and not isinstance(value, bool)


def _is_integer(name: str, value: Any) -> bool:
    return _is_number(name, value) and float(value).is_integer() and "." not in str(value)


def _is_boolean(_name: str, value: Any) -> bool:
    return isinstance(value, bool) or str(value).lower() in {"true", "false"}


def _is_text(name: str, value: Any) -> bool:
    if name in _JSON_ARRAY_INPUTS:
        return _json_list(value) is not None
    # The server reads a list or an object sent as text by its JSON spelling, which only these inputs understand.
    return name in _JSON_TEXT_INPUTS or not isinstance(value, (list, Mapping))


def _is_wkb_array(_name: str, value: Any) -> bool:
    items = _json_list(value)
    return bool(items) and all(_is_base64_wkb(item) for item in items or ())


def _json_list(value: Any) -> list[Any] | None:
    try:
        items = json.loads(value) if isinstance(value, str) else value
    except json.JSONDecodeError:
        return None
    return items if isinstance(items, list) else None


def _is_object(_name: str, value: Any) -> bool:
    return isinstance(value, Mapping)


_TYPE_CHECKS: dict[str, Callable[[str, Any], bool]] = {
    "number": _is_number,
    "integer": _is_integer,
    "boolean": _is_boolean,
    "string": _is_text,
    "array": _is_wkb_array,
    "object": _is_object,
}


def published_contract(client: HonuaClient) -> dict[str, dict[str, Any]]:
    """Read the contract of every process a running server publishes."""
    root = "/ogc/processes/processes"
    listed = client._request_json("GET", root, params={"limit": 1000})["processes"]
    return {
        process_id: condensed(client._request_json("GET", f"{root}/{process_id}"))
        for process_id in sorted(process["id"] for process in listed)
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--refresh", action="store_true", required=True, help="Rewrite the file from the server.")
    parser.parse_args()
    from honua_sdk import HonuaClient

    with HonuaClient(os.environ["HONUA_BASE_URL"], api_key=os.environ["HONUA_API_KEY"]) as client:
        processes = published_contract(client)
    lines = (f"{json.dumps(name)}: {json.dumps(entry, sort_keys=True)}" for name, entry in processes.items())
    CONTRACT_PATH.write_text("{\n" + ",\n".join(lines) + "\n}\n", encoding="utf-8")


if __name__ == "__main__":
    main()
