"""Diff edited GeoDataFrames against a baseline and send only changed rows."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import geopandas as gpd

from .models import ApplyEditsResult


@dataclass(frozen=True, slots=True)
class FrameChanges:
    """Minimal edit payload produced by comparing an edited GeoDataFrame to its baseline."""

    adds: tuple[dict[str, Any], ...] = ()
    updates: tuple[dict[str, Any], ...] = ()
    deletes: tuple[int, ...] = ()

    @property
    def is_empty(self) -> bool:
        """Whether there are no adds, updates, or deletes to send."""
        return not (self.adds or self.updates or self.deletes)


_ALLOWED_SAVE_OPTIONS = frozenset(
    {"id_field", "batch_size", "rollback_on_failure", "idempotency_key", "timeout", "extra_headers"}
)


def _is_missing_id(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, float):
        return math.isnan(value)
    if isinstance(value, (int, bool, str, bytes, Mapping, list, tuple, set)):
        return False
    try:
        import pandas as pd  # noqa: PLC0415 -- optional dependency

        return bool(pd.isna(value))
    except (ImportError, TypeError, ValueError):
        return False


def _normalize_id(value: Any, id_field: str) -> int:
    if isinstance(value, bool):
        raise ValueError(f"Object ID column {id_field!r} must hold integers, got {value!r}.")
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer():
            raise ValueError(f"Object ID column {id_field!r} must hold integers, got {value!r}.")
        return int(value)
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Object ID column {id_field!r} must hold integers, got {value!r}.") from exc


def _values_equal(left: Any, right: Any) -> bool:
    if left is right:
        return True
    if isinstance(left, bool) != isinstance(right, bool):
        return False
    if _is_missing_id(left) and _is_missing_id(right):
        return True
    if isinstance(left, Mapping) and isinstance(right, Mapping):
        return left.keys() == right.keys() and all(_values_equal(left[k], right[k]) for k in left)
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(_values_equal(a, b) for a, b in zip(left, right, strict=True))
    return bool(left == right)


def _features_equal(before: Mapping[str, Any], after: Mapping[str, Any]) -> bool:
    return _values_equal(before.get("attributes") or {}, after.get("attributes") or {}) and _values_equal(
        before.get("geometry"), after.get("geometry")
    )


def _index_edited_features(
    features: list[dict[str, Any]],
    id_field: str,
) -> tuple[dict[int, dict[str, Any]], list[dict[str, Any]]]:
    indexed: dict[int, dict[str, Any]] = {}
    new_rows: list[dict[str, Any]] = []
    for feature in features:
        attrs = feature.get("attributes") or {}
        if id_field not in attrs:
            raise ValueError(f"Object ID column {id_field!r} is missing from feature attributes.")
        raw_id = attrs[id_field]
        if _is_missing_id(raw_id):
            new_rows.append(feature)
            continue
        oid = _normalize_id(raw_id, id_field)
        if oid in indexed:
            raise ValueError(f"Duplicate object ID {oid} in column {id_field!r}.")
        indexed[oid] = feature
    return indexed, new_rows


def _index_baseline_features(
    features: list[dict[str, Any]],
    id_field: str,
) -> dict[int, dict[str, Any]]:
    indexed, missing = _index_edited_features(features, id_field)
    if missing:
        raise ValueError(f"Baseline object ID column {id_field!r} contains a missing ID.")
    return indexed


def diff_geodataframes(
    original: gpd.GeoDataFrame,
    edited: gpd.GeoDataFrame,
    *,
    id_field: str | None = None,
) -> FrameChanges:
    """Compare *edited* against *original* and return only added, changed, and deleted rows."""
    from .geopandas import geodataframe_to_features, sdk_object_id_field  # noqa: PLC0415 -- optional dependency

    resolved_id = id_field or sdk_object_id_field(original) or sdk_object_id_field(edited)
    if not resolved_id:
        raise ValueError("Pass id_field=... when the baseline GeoDataFrame has no recorded object ID column.")
    if resolved_id not in original.columns or resolved_id not in edited.columns:
        raise ValueError(f"Object ID column {resolved_id!r} must exist in both original and edited frames.")

    before_map = _index_baseline_features(geodataframe_to_features(original), resolved_id)
    after_map, missing_id_adds = _index_edited_features(geodataframe_to_features(edited), resolved_id)

    adds = list(missing_id_adds)
    updates: list[dict[str, Any]] = []
    for oid, feature in after_map.items():
        if oid not in before_map:
            adds.append(feature)
        elif not _features_equal(before_map[oid], feature):
            updates.append(feature)
    deletes = [oid for oid in before_map if oid not in after_map]
    return FrameChanges(adds=tuple(adds), updates=tuple(updates), deletes=tuple(deletes))


def _chunk_edits(changes: FrameChanges, batch_size: int) -> list[dict[str, Any]]:
    if isinstance(batch_size, bool) or not isinstance(batch_size, int) or batch_size <= 0:
        raise ValueError(f"batch_size must be a positive integer; got {batch_size!r}.")
    batches: list[dict[str, Any]] = []
    for start in range(0, len(changes.adds), batch_size):
        batches.append({"adds": list(changes.adds[start : start + batch_size])})
    for start in range(0, len(changes.updates), batch_size):
        batches.append({"updates": list(changes.updates[start : start + batch_size])})
    for start in range(0, len(changes.deletes), batch_size):
        batches.append({"deletes": list(changes.deletes[start : start + batch_size])})
    return batches


def _batch_options(options: Mapping[str, Any], index: int, total: int) -> dict[str, Any]:
    common = {
        key: options[key]
        for key in ("rollback_on_failure", "timeout", "extra_headers")
        if key in options
    }
    key = options.get("idempotency_key")
    if key is not None:
        common["idempotency_key"] = key if total == 1 else f"{key}:{index}"
    return common


def _validate_save_options(options: Mapping[str, Any]) -> int:
    unexpected = sorted(set(options) - _ALLOWED_SAVE_OPTIONS)
    if unexpected:
        raise TypeError(f"save_edits() got an unexpected keyword argument {unexpected[0]!r}")
    batch_size = options.get("batch_size", 500)
    if isinstance(batch_size, bool) or not isinstance(batch_size, int) or batch_size <= 0:
        raise ValueError(f"batch_size must be a positive integer; got {batch_size!r}.")
    return batch_size


def save_edits_sync(
    source: Any,
    frames: tuple[gpd.GeoDataFrame, gpd.GeoDataFrame],
    options: Mapping[str, Any],
) -> tuple[ApplyEditsResult, ...]:
    """Diff *(original, edited)* and send only changed rows via ``source.apply_edits`` in batches."""
    batch_size = _validate_save_options(options)
    original, edited = frames
    changes = diff_geodataframes(original, edited, id_field=options.get("id_field"))
    if changes.is_empty:
        return ()
    batches = _chunk_edits(changes, batch_size)
    return tuple(
        source.apply_edits(**batch, **_batch_options(options, idx, len(batches)))
        for idx, batch in enumerate(batches)
    )


async def save_edits_async(
    source: Any,
    frames: tuple[gpd.GeoDataFrame, gpd.GeoDataFrame],
    options: Mapping[str, Any],
) -> tuple[ApplyEditsResult, ...]:
    """Async counterpart to :func:`save_edits_sync`."""
    batch_size = _validate_save_options(options)
    original, edited = frames
    changes = diff_geodataframes(original, edited, id_field=options.get("id_field"))
    if changes.is_empty:
        return ()
    batches = _chunk_edits(changes, batch_size)
    return tuple(
        [
            await source.apply_edits(**batch, **_batch_options(options, idx, len(batches)))
            for idx, batch in enumerate(batches)
        ]
    )
