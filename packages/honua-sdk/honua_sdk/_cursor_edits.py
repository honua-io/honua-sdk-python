"""Shared request, response and buffering rules for feature write cursors."""

from __future__ import annotations

from collections import deque
from collections.abc import Awaitable, Callable, Iterator, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, replace
from typing import Any, Generic, Self, TypeVar

from ._edit_features import EditFeatures, encode_adds, encode_geometry, is_whole_feature
from ._feature_reference import feature_reference, geometry_reference
from ._source_query import _coerce_query
from .errors import HonuaError, HonuaInvalidFeatureError
from .models import ApplyEditsResult, QueryFeature
from .models._edits import _object_id_field, _object_id_value
from .models._features import _GeoServicesAttributes


def _chunk_overrides(stream_kwargs: Mapping[str, Any], object_ids: Sequence[int]) -> dict[str, Any]:
    """Query overrides that re-fetch one snapshot chunk by object id.

    The original predicate stays applied, so rows edited elsewhere since the
    snapshot drop out, and any caller offset is reset so it cannot skip rows
    inside the chunk.
    """
    query = _coerce_query(stream_kwargs.get("query"), extra_params=stream_kwargs.get("extra_params"))
    extra_params = dict(query.extra_params)
    # Raw GeoServices parameters take precedence over canonical query fields.
    extra_params.pop("objectIds", None)
    extra_params.pop("resultOffset", None)
    return {"ids": object_ids, "offset": 0, "extra_params": extra_params}


def _row_id_field(feature: QueryFeature) -> str:
    attrs = feature.properties
    field = attrs.object_id_field if isinstance(attrs, _GeoServicesAttributes) else "OBJECTID"
    return _object_id_field(attrs, field) or field


def _row_object_id(feature: QueryFeature) -> int | None:
    value = feature.properties.get(_row_id_field(feature))
    feature_id = feature.id
    if isinstance(feature_id, str) and not feature_id.strip().removeprefix("-").isdecimal():
        feature_id = None
    oid = _object_id_value(feature_id) if feature_id is not None else None
    if value is None:
        return oid
    attr_id = _object_id_value(value)
    if oid is not None and oid != attr_id:
        raise ValueError("Conflicting OBJECTID and feature id on cursor row.")
    return attr_id


@dataclass(frozen=True)
class _CursorEdit:
    payload: dict[str, Any]
    object_id: int | None


def _edit(attributes: Mapping[str, Any], geometry: Any, encoded: dict[str, Any] | None) -> _CursorEdit:
    """Return the edit of *attributes*, and the *encoded* geometry if the caller gave a *geometry*, even empty."""
    feature: dict[str, Any] = {"attributes": deepcopy(dict(attributes))}
    return _CursorEdit(feature if geometry is None else {**feature, "geometry": encoded}, None)


def _inserted_feature(row: Any, geometry: Any) -> _CursorEdit:
    """Build the insert for *row*: a whole feature, or attribute values with a separate geometry."""
    if is_whole_feature(row):
        if geometry is not None:
            raise HonuaInvalidFeatureError("The inserted feature carries its own geometry. Omit the geometry argument.")
        return _CursorEdit(encode_adds([row])[0], None)
    if not isinstance(row, Mapping):
        raise HonuaInvalidFeatureError(
            f"Expected a feature or a mapping of attribute values, not {type(row).__name__}."
            " Use insert_rows() for a list of features or a GeoDataFrame."
        )
    return _edit(row, geometry, encode_geometry(geometry))


def _inserted_features(rows: EditFeatures) -> list[_CursorEdit]:
    return [_CursorEdit(feature, None) for feature in encode_adds(rows)]


def _update_feature(
    feature: QueryFeature,
    attributes: Mapping[str, Any] | None,
    geometry: Any,
) -> _CursorEdit:
    oid = _row_object_id(feature)
    if oid is None:
        raise ValueError("Cannot update a row without an object id (OBJECTID).")
    changes = dict(attributes or {})
    field = _row_id_field(feature)
    key = _object_id_field(changes, field)
    if key is not None and _object_id_value(changes.pop(key)) != oid:
        raise ValueError("Cannot change a cursor row's OBJECTID.")
    # Both transports preserve omitted fields. Replaying the read snapshot
    # would undo an earlier write when the same row is used again.
    changes[field] = oid
    return replace(_edit(changes, geometry, _encode_row_geometry(feature, geometry)), object_id=oid)


def _encode_row_geometry(row: QueryFeature, geometry: Any) -> dict[str, Any] | None:
    """Encode the new *geometry* of *row*. One that states no system is in the system that the row was read in."""
    reference = feature_reference(row)
    is_shaped_like_row = isinstance(geometry, Mapping) and "type" in geometry and "type" in (row.geometry or {})
    if is_shaped_like_row and geometry_reference(geometry) is None and reference is not None:
        geometry = {**geometry, "spatialReference": reference}
    return encode_geometry(geometry, reference)


_Result = TypeVar("_Result")


class _BaseWriteCursor(Generic[_Result]):
    _operation: str

    def __init__(self, apply_edits: Callable[..., _Result], *, batch_size: int) -> None:
        if batch_size <= 0:
            raise ValueError("batch_size must be greater than zero.")
        self._apply_edits = apply_edits
        self._batch_size = batch_size
        self._pending: deque[_CursorEdit] = deque()
        self._results: list[ApplyEditsResult] = []

    @property
    def results(self) -> tuple[ApplyEditsResult, ...]:
        """All :class:`ApplyEditsResult` envelopes returned by flushed batches."""
        return tuple(self._results)

    def _batches(self) -> Iterator[list[_CursorEdit]]:
        # Never replay a submitted batch with an uncertain outcome. Later
        # batches stay queued until the caller resumes an interrupted flush.
        while self._pending:
            size = min(self._batch_size, len(self._pending))
            yield [self._pending.popleft() for _ in range(size)]

    def _matches_batch(self, result: ApplyEditsResult, batch: list[_CursorEdit]) -> bool:
        if result.error is not None or result.delete_results:
            return False
        if self._operation == "adds":
            return len(result.add_results) == len(batch) and not result.update_results
        if result.add_results or len(result.update_results) != len(batch):
            return False
        return all(
            not receipt.success or receipt.object_id is None or receipt.object_id == row.object_id
            for receipt, row in zip(result.update_results, batch, strict=True)
        )

    def _record_result(self, result: ApplyEditsResult, batch: list[_CursorEdit]) -> None:
        if not self._matches_batch(result, batch):
            message = f"Uncertain applyEdits outcome for {len(batch)} {self._operation}. Reconcile before retrying."
            self._results.append(replace(result, error=result.error or {"message": message}))
            raise HonuaError(message)
        self._results.append(result)
        if not result.all_succeeded:
            groups = (result.add_results, result.update_results)
            failed = sum(not item.success for group in groups for item in group)
            raise HonuaError(f"applyEdits reported {failed} failed row operation(s).")


class _SyncWriteCursor(_BaseWriteCursor[ApplyEditsResult]):
    def _queue(self, feature: _CursorEdit) -> None:
        self._pending.append(feature)
        if len(self._pending) >= self._batch_size:
            self.flush()

    def flush(self) -> ApplyEditsResult | None:
        """Write pending edits and return the last result, or ``None`` if empty."""
        result: ApplyEditsResult | None = None
        for batch in self._batches():
            result = self._apply_edits(**{self._operation: [edit.payload for edit in batch]})
            self._record_result(result, batch)
        return result

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: Any) -> None:
        try:
            if exc[0] is None:
                self.flush()
        finally:
            self._pending.clear()


class _AsyncWriteCursor(_BaseWriteCursor[Awaitable[ApplyEditsResult]]):
    async def flush(self) -> ApplyEditsResult | None:
        """Write in bounded batches. Return the last result and keep each in ``results``."""
        result: ApplyEditsResult | None = None
        for batch in self._batches():
            result = await self._apply_edits(**{self._operation: [edit.payload for edit in batch]})
            self._record_result(result, batch)
        return result

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc: Any) -> None:
        try:
            if exc[0] is None:
                await self.flush()
        finally:
            self._pending.clear()
