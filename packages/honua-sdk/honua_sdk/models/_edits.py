"""applyEdits response model dataclasses."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from ._helpers import _first_present, _optional_str


def _object_id_field(attributes: Mapping[str, Any], field_name: str = "OBJECTID") -> str | None:
    keys = [name for name in attributes if name.casefold() == field_name.casefold()]
    if len(keys) > 1:
        raise ValueError(f"Ambiguous OBJECTID fields for {field_name}.")
    return keys[0] if keys else None


def _object_id_value(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise ValueError("OBJECTID must be an integer.")
    if isinstance(value, str) and not value.strip().removeprefix("-").isdecimal():
        raise ValueError("OBJECTID must be an integer.")
    return int(value)


def _read_object_id(item: Mapping[str, Any]) -> int | None:
    key = _object_id_field(item)
    return _object_id_value(item[key]) if key is not None else None


@dataclass(frozen=True)
class EditOperationResult:
    """One add, update, or delete result from applyEdits."""

    success: bool
    object_id: int | None = None
    global_id: str | None = None
    error: Mapping[str, Any] | None = None
    raw: Mapping[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "EditOperationResult":
        try:
            object_id = _read_object_id(payload)
        except ValueError:
            object_id = None
            success = False
        else:
            success = payload.get("success") is True and payload.get("error") is None
        return cls(
            success=success,
            object_id=object_id,
            global_id=_optional_str(_first_present(payload, "globalId", "globalid")),
            error=dict(payload["error"]) if isinstance(payload.get("error"), Mapping) else None,
            raw=dict(payload),
        )


@dataclass(frozen=True)
class ApplyEditsResult:
    """Typed applyEdits response grouped by operation."""

    add_results: tuple[EditOperationResult, ...] = ()
    update_results: tuple[EditOperationResult, ...] = ()
    delete_results: tuple[EditOperationResult, ...] = ()
    raw: Mapping[str, Any] = field(default_factory=dict)
    error: Mapping[str, Any] | None = None

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "ApplyEditsResult":
        raw_error = payload.get("error")
        adds, valid_adds = _edit_results(payload.get("addResults"))
        updates, valid_updates = _edit_results(payload.get("updateResults"))
        deletes, valid_deletes = _edit_results(payload.get("deleteResults"))
        success = payload.get("success", True)
        row_failure = success is False and any(not item.success for group in (adds, updates, deletes) for item in group)
        if not isinstance(raw_error, Mapping) and (
            raw_error is not None
            or (success is not True and not row_failure)
            or not (valid_adds and valid_updates and valid_deletes)
        ):
            raw_error = {"message": "Malformed applyEdits receipts. Reconcile the outcome before retrying."}
        return cls(
            add_results=adds,
            update_results=updates,
            delete_results=deletes,
            raw=dict(payload),
            error=dict(raw_error) if isinstance(raw_error, Mapping) else None,
        )

    @property
    def all_succeeded(self) -> bool:
        if self.error is not None:
            return False
        results = [*self.add_results, *self.update_results, *self.delete_results]
        return bool(results) and all(result.success is True and result.error is None for result in results)


def _edit_results(value: Any) -> tuple[tuple[EditOperationResult, ...], bool]:
    # Services can return null for operations omitted from the request.
    # Write cursors separately verify the requested operation and row count.
    if value is None:
        return (), True
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        return (), False
    results = tuple(EditOperationResult.from_dict(item) for item in value if isinstance(item, Mapping))
    # A malformed ID or conflicting error downgrades a claimed success.
    valid = len(results) == len(value) and all(item.raw.get("success") is item.success for item in results)
    return results, valid
