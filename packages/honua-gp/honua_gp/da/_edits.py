"""Convert cursor geometry tokens and verify submitted batches against SDK receipts."""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from typing import Any

from honua_sdk import ApplyEditsResult

from honua_gp._compat import anchor_for
from honua_gp._errors import ExecuteError, HonuaGpConfigurationError

_MAX_EDIT_FAILURE_SUMMARY = 5
_POINT_DIMENSIONS = 2
_COORDINATE_TOKENS = frozenset({"SHAPE@X", "SHAPE@Y"})
_POINT_WRITE_TOKENS = frozenset({"SHAPE@XY", "SHAPE@X", "SHAPE@Y"})
_NON_POINT_GEOMETRY_MARKERS = ("line", "polyline", "polygon")
_EditResponse = Mapping[str, Any] | ApplyEditsResult


def _reject_centroid_write(columns: Sequence[str], geometry_type: str | None) -> None:
    """Refuse writing SHAPE@XY/X/Y point centroids into a line or polygon layer."""

    if not geometry_type:
        return
    lowered = geometry_type.lower()
    if not any(marker in lowered for marker in _NON_POINT_GEOMETRY_MARKERS):
        return
    bad = sorted({col.upper() for col in columns if col.upper() in _POINT_WRITE_TOKENS})
    if bad:
        raise HonuaGpConfigurationError(
            f"Cannot write centroid token(s) {', '.join(bad)} to {geometry_type} layer; "
            "use SHAPE@ or SHAPE@JSON to preserve full geometry."
        )


def _point(value: Any) -> dict[str, float]:
    if not isinstance(value, (tuple, list)) or len(value) != _POINT_DIMENSIONS:
        raise HonuaGpConfigurationError("SHAPE@XY requires a pair of coordinates.")
    if any(isinstance(n, bool) or not isinstance(n, (int, float)) or not math.isfinite(n) for n in value):
        raise HonuaGpConfigurationError("Point coordinates must be finite numbers.")
    return {"x": value[0], "y": value[1]}


def _changed_geometry(tokens: Mapping[str, Any], current: Mapping[str, Any]) -> Any:
    """The geometry to write over *current*, or ``None`` when the row keeps the one it was read with."""

    changed = {token: value for token, value in tokens.items() if _as_read(token, value) != current.get(token)}
    if changed.keys() <= _COORDINATE_TOKENS:
        changed = {token: tokens[token] for token in _COORDINATE_TOKENS & tokens.keys()} if changed else {}
    geometry = _geometry_for_write(changed)
    if geometry is None and any(current.get(token) is not None for token in changed):
        raise HonuaGpConfigurationError(
            "The shape of a row cannot be set to None: the server keeps the geometry of an existing feature. "
            "Delete the row and insert it again without a geometry."
        )
    return geometry


def _as_read(column: str, value: Any) -> Any:
    """The value as a cursor reads it, which gives a coordinate pair as a tuple."""

    return tuple(value) if column == "SHAPE@XY" and isinstance(value, list) else value


def _geometry_for_write(tokens: Mapping[str, Any]) -> Any:
    if all(value is None for value in tokens.values()):
        return None
    if tokens.keys() == {"SHAPE@X", "SHAPE@Y"}:
        return _point((tokens["SHAPE@X"], tokens["SHAPE@Y"]))
    if tokens.keys() == {"SHAPE@XY"}:
        return _point(tokens["SHAPE@XY"])
    if tokens.keys() == {"SHAPE@"}:
        return tokens["SHAPE@"]
    if tokens.keys() == {"SHAPE@JSON"}:
        value = tokens["SHAPE@JSON"]
        try:
            return json.loads(value) if isinstance(value, str) else value
        except ValueError as error:
            raise HonuaGpConfigurationError("SHAPE@JSON requires valid JSON.") from error
    raise HonuaGpConfigurationError(
        "Use one of SHAPE@, SHAPE@JSON, SHAPE@XY or paired SHAPE@X and SHAPE@Y for cursor edits."
    )


def _failure_detail(error: Any) -> str:
    if isinstance(error, Mapping):
        parts = (error.get("code"), error.get("description") or error.get("message"))
        error = ": ".join(str(part) for part in parts if part is not None and str(part))
    return f" ({error})" if error else ""


def _receipt_failures(
    result: ApplyEditsResult, expected: Mapping[str, Sequence[Any]]
) -> list[str]:
    failures = []
    for bucket, receipts in (
        ("addResults", result.add_results),
        ("updateResults", result.update_results),
        ("deleteResults", result.delete_results),
    ):
        ids = expected.get(bucket, ())
        if len(receipts) != len(ids):
            failures.append(f"{bucket} expected {len(ids)} receipts, received {len(receipts)}")
        for index, receipt in enumerate(receipts):
            if receipt.success is not True or receipt.error is not None:
                detail = _failure_detail(receipt.error or receipt.raw.get("error"))
                failures.append(f"{bucket}[{index}]{detail}")
            elif index < len(ids) and ids[index] is not None and receipt.object_id is not None:
                if str(receipt.object_id) != str(ids[index]):
                    failures.append(f"{bucket}[{index}] returned a different object ID")
    if not failures and not result.all_succeeded:
        failures.append("apply_edits reported one or more failed edit operations")
    return failures


def _check_apply_edits_result(
    result: Any, expected: Mapping[str, Sequence[Any]], *, qualified_name: str
) -> _EditResponse:
    """Match each operation and returned target ID to the detached request."""
    response = getattr(result, "to_dict", lambda: result)()
    if isinstance(response, Mapping):
        parsed = ApplyEditsResult.from_dict(response)
    elif isinstance(response, ApplyEditsResult):
        parsed = response
    else:
        parsed = ApplyEditsResult()
    failures = _receipt_failures(parsed, expected)
    if not failures and getattr(result, "all_succeeded", None) is False:
        failures.append("apply_edits reported one or more failed edit operations")
    if failures:
        summary = "; ".join(failures[:_MAX_EDIT_FAILURE_SUMMARY])
        if len(failures) > _MAX_EDIT_FAILURE_SUMMARY:
            summary += f"; ... ({len(failures)} total failures)"
        raise ExecuteError(
            f"{qualified_name} apply_edits failed: {summary}. Reconcile the outcome before retrying.",
            function=qualified_name,
            error_kind="apply_edits_failed",
            compat_anchor=anchor_for(qualified_name),
        )
    return response if isinstance(response, Mapping) else parsed
