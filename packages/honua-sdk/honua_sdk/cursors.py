"""da-style cursor ergonomics over the canonical Source facade.

Desktop GIS scripting APIs read and write rows with a ``da`` cursor set —
``SearchCursor`` to iterate rows lazily, ``InsertCursor`` / ``UpdateCursor`` to
write rows back. The Honua SDK already exposes a streaming query and a batched
``apply_edits`` helper; this module wraps them into the familiar cursor shape so
a GP tool can "iterate rows, edit, write back" without re-implementing batching.

The cursors are thin: :class:`SearchCursor` defers entirely to
``Source.stream`` (lazy, never materializing the full result), and
:class:`UpdateCursor` / :class:`InsertCursor` accumulate edits and flush them
through ``Source.apply_edits`` in batches. Geometry on a row is exposed as a
Shapely geometry via the feature's first-class ``__geo_interface__`` bridge,
matching the scripting-API ``row[0] is SHAPE`` convention.
"""

from __future__ import annotations

from collections.abc import (
    AsyncIterator,
    Iterator,
    Mapping,
    Sequence,
)
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Any

from ._cursor_edits import (
    _AsyncWriteCursor,
    _chunk_overrides,
    _inserted_feature,
    _inserted_features,
    _row_object_id,
    _SyncWriteCursor,
    _update_feature,
)
from ._edit_features import EditFeature, EditFeatures
from .models import QueryFeature

if TYPE_CHECKING:  # pragma: no cover - typing only
    from shapely.geometry.base import BaseGeometry

    from .source import AsyncSource, Source

#: Pseudo-field name selecting a row's geometry, mirroring the scripting API's
#: ``"SHAPE@"`` token. When present in a cursor's ``fields`` it maps to the
#: row's Shapely geometry rather than an attribute.
SHAPE_TOKEN = "SHAPE@"  # noqa: S105 -- a geometry field token, not a credential


@dataclass(frozen=True)
class Row:
    """A single cursor row: a feature's geometry plus its attribute mapping.

    Mirrors a ``da`` cursor row. :meth:`values` projects the row onto a
    requested field tuple (with the ``"SHAPE@"`` token selecting geometry),
    giving the positional-tuple ergonomic GP tools expect.
    """

    feature: QueryFeature

    @property
    def attributes(self) -> Mapping[str, Any]:
        """The feature's attribute mapping (GeoJSON ``properties``)."""
        return self.feature.properties

    @property
    def geometry(self) -> "BaseGeometry | None":
        """The row geometry as a Shapely geometry (``None`` when absent)."""
        return self.feature.geometry_shape

    @property
    def object_id(self) -> int | None:
        return _row_object_id(self.feature)

    def values(self, fields: Sequence[str]) -> tuple[Any, ...]:
        """Project the row onto *fields* as a positional tuple.

        The ``"SHAPE@"`` token yields the Shapely geometry; every other name is
        looked up in the attribute mapping (``None`` when missing).
        """
        out: list[Any] = []
        for name in fields:
            if name == SHAPE_TOKEN:
                out.append(self.geometry)
            else:
                out.append(self.feature.properties.get(name))
        return tuple(out)


def _search_kwargs(
    query_kwargs: Mapping[str, Any],
    where: str | None,
    geometry_filter: Mapping[str, Any] | None,
    fields: tuple[str, ...] | None,
) -> dict[str, Any]:
    kwargs = dict(query_kwargs)
    if where is not None:
        kwargs.setdefault("where", where)
    if geometry_filter is not None:
        kwargs.setdefault("spatial_filter", {"geometry": geometry_filter})
    if fields is not None:
        attr_fields = [f for f in fields if f != SHAPE_TOKEN]
        if attr_fields and "fields" not in kwargs:
            kwargs["fields"] = attr_fields
    return kwargs


def _snapshot_object_id(row: Row) -> int:
    object_id = row.object_id
    if object_id is None:
        raise ValueError("UpdateCursor rows need an object id (OBJECTID) to snapshot the query.")
    return object_id


class SearchCursor:
    """Lazy row iterator over a source query (``da.SearchCursor`` analogue).

    Wraps :meth:`Source.stream`, yielding :class:`Row` objects one at a time so
    a tool never materializes the whole result. Pass ``fields`` to iterate
    positional value tuples (with ``"SHAPE@"`` selecting geometry) instead of
    rows. Supports the context-manager and iterator protocols.
    """

    def __init__(
        self,
        source: "Source",
        *,
        fields: Sequence[str] | None = None,
        where: str | None = None,
        geometry_filter: Mapping[str, Any] | None = None,
        **query_kwargs: Any,
    ) -> None:
        self._source = source
        self._fields = tuple(fields) if fields is not None else None
        self._where = where
        self._geometry_filter = geometry_filter
        self._query_kwargs = query_kwargs

    @property
    def fields(self) -> tuple[str, ...] | None:
        return self._fields

    def _stream_kwargs(self) -> dict[str, Any]:
        return _search_kwargs(self._query_kwargs, self._where, self._geometry_filter, self._fields)

    def _rows(self, **overrides: Any) -> Iterator[Row]:
        for feature in self._source.stream(**{**self._stream_kwargs(), **overrides}):
            yield Row(feature=feature)

    def __iter__(self) -> Iterator[Any]:
        for row in self._rows():
            yield row.values(self._fields) if self._fields is not None else row

    def rows(self) -> Iterator[Row]:
        """Iterate :class:`Row` objects regardless of the ``fields`` selection."""
        yield from self._rows()

    def __enter__(self) -> "SearchCursor":
        return self

    def __exit__(self, *exc: Any) -> None:
        return None


class InsertCursor(_SyncWriteCursor):
    """Batched feature inserts (``da.InsertCursor`` analogue).

    Accumulate rows with :meth:`insert_row`; they are flushed to the source via
    ``Source.apply_edits(adds=...)`` once ``batch_size`` is reached, on
    :meth:`flush`, or when the context manager exits.
    """

    _operation = "adds"

    def __init__(
        self,
        source: "Source",
        *,
        batch_size: int = 200,
        rollback_on_failure: bool = True,
    ) -> None:
        super().__init__(partial(source.apply_edits, rollback_on_failure=rollback_on_failure), batch_size=batch_size)

    def insert_row(
        self,
        attributes: EditFeature,
        geometry: "Mapping[str, Any] | BaseGeometry | None" = None,
    ) -> None:
        """Queue one feature for insertion, flushing when the batch fills.

        ``attributes`` is a mapping of attribute values, or a whole feature: a ``Feature``, a
        ``QueryFeature``, a GeoJSON Feature or a mapping with ``attributes`` and ``geometry``.
        ``geometry`` is a GeoServices or GeoJSON mapping or a Shapely geometry. A Shapely
        geometry carries no CRS and must be in the coordinates of the layer.
        """
        self._queue(_inserted_feature(attributes, geometry))

    def insert_rows(self, features: EditFeatures) -> None:
        """Queue every feature of a list or GeoDataFrame, flushing when a batch fills."""
        for feature in _inserted_features(features):
            self._queue(feature)


class UpdateCursor(_SyncWriteCursor):
    """Iterate rows and write edits back (``da.UpdateCursor`` analogue).

    Iterating yields :class:`Row` objects (lazily, via a search cursor). Call
    :meth:`update_row` with new attributes/geometry to queue an update keyed by
    the row's object id; queued updates flush in batches through
    ``Source.apply_edits(updates=...)`` on :meth:`flush` / context-manager exit.
    """

    _operation = "updates"

    def __init__(
        self,
        source: "Source",
        *,
        fields: Sequence[str] | None = None,
        where: str | None = None,
        geometry_filter: Mapping[str, Any] | None = None,
        batch_size: int = 200,
        rollback_on_failure: bool = True,
        **query_kwargs: Any,
    ) -> None:
        super().__init__(partial(source.apply_edits, rollback_on_failure=rollback_on_failure), batch_size=batch_size)
        self._search = SearchCursor(
            source,
            fields=fields,
            where=where,
            geometry_filter=geometry_filter,
            **query_kwargs,
        )

    def __iter__(self) -> Iterator[Row]:
        # Snapshot the matching object ids (geometry-free) before allowing
        # writes: a batch flush can otherwise change the predicate while an
        # offset-paged search is still advancing. Full rows are then fetched
        # lazily one batch of ids at a time, so memory stays bounded.
        object_ids = [_snapshot_object_id(row) for row in self._search._rows(include_geometry=False)]
        stream_kwargs = self._search._stream_kwargs()
        for start in range(0, len(object_ids), self._batch_size):
            chunk = object_ids[start : start + self._batch_size]
            # Finish paging the chunk before a caller can edit its selection.
            wanted = set(chunk)
            rows = []
            for row in self._search._rows(**_chunk_overrides(stream_kwargs, chunk)):
                if row.object_id in wanted:
                    wanted.remove(row.object_id)
                    rows.append(row)
                    if not wanted:
                        break
            yield from rows

    def update_row(
        self,
        row: Row,
        *,
        attributes: Mapping[str, Any] | None = None,
        geometry: "Mapping[str, Any] | BaseGeometry | None" = None,
    ) -> None:
        """Queue only the supplied attributes and geometry for *row*.

        A Shapely *geometry*, or one that states no ``spatialReference``, is in the
        coordinate system that *row* was read in.
        """
        self._queue(_update_feature(row.feature, attributes, geometry))


# Async cursor variants


class AsyncSearchCursor:
    """Async lazy row iterator over a source query (``SearchCursor`` analogue)."""

    def __init__(
        self,
        source: "AsyncSource",
        *,
        fields: Sequence[str] | None = None,
        where: str | None = None,
        geometry_filter: Mapping[str, Any] | None = None,
        **query_kwargs: Any,
    ) -> None:
        self._source = source
        self._fields = tuple(fields) if fields is not None else None
        self._where = where
        self._geometry_filter = geometry_filter
        self._query_kwargs = query_kwargs

    @property
    def fields(self) -> tuple[str, ...] | None:
        return self._fields

    def _stream_kwargs(self) -> dict[str, Any]:
        return _search_kwargs(self._query_kwargs, self._where, self._geometry_filter, self._fields)

    async def _rows(self, **overrides: Any) -> AsyncIterator[Row]:
        async for feature in self._source.stream(**{**self._stream_kwargs(), **overrides}):
            yield Row(feature=feature)

    async def __aiter__(self) -> AsyncIterator[Any]:
        async for row in self._rows():
            yield row.values(self._fields) if self._fields is not None else row

    async def rows(self) -> AsyncIterator[Row]:
        """Iterate :class:`Row` objects regardless of the ``fields`` selection."""
        async for row in self._rows():
            yield row

    async def __aenter__(self) -> "AsyncSearchCursor":
        return self

    async def __aexit__(self, *exc: Any) -> None:
        return None


class AsyncInsertCursor(_AsyncWriteCursor):
    """Async batched feature inserts (``InsertCursor`` analogue)."""

    _operation = "adds"

    def __init__(
        self,
        source: "AsyncSource",
        *,
        batch_size: int = 200,
        rollback_on_failure: bool = True,
    ) -> None:
        super().__init__(partial(source.apply_edits, rollback_on_failure=rollback_on_failure), batch_size=batch_size)

    def insert_row(
        self,
        attributes: EditFeature,
        geometry: "Mapping[str, Any] | BaseGeometry | None" = None,
    ) -> None:
        """Queue one feature for insertion (flush is explicit on the async cursor).

        ``attributes`` is a mapping of attribute values, or a whole feature: a ``Feature``, a
        ``QueryFeature``, a GeoJSON Feature or a mapping with ``attributes`` and ``geometry``.
        ``geometry`` is a GeoServices or GeoJSON mapping or a Shapely geometry. A Shapely
        geometry carries no CRS and must be in the coordinates of the layer.
        """
        self._pending.append(_inserted_feature(attributes, geometry))

    def insert_rows(self, features: EditFeatures) -> None:
        """Queue every feature of a list or GeoDataFrame (flush is explicit on the async cursor)."""
        self._pending.extend(_inserted_features(features))


class AsyncUpdateCursor(_AsyncWriteCursor):
    """Async iterate-and-write-back cursor (``UpdateCursor`` analogue)."""

    _operation = "updates"

    def __init__(
        self,
        source: "AsyncSource",
        *,
        fields: Sequence[str] | None = None,
        where: str | None = None,
        geometry_filter: Mapping[str, Any] | None = None,
        batch_size: int = 200,
        rollback_on_failure: bool = True,
        **query_kwargs: Any,
    ) -> None:
        super().__init__(partial(source.apply_edits, rollback_on_failure=rollback_on_failure), batch_size=batch_size)
        self._search = AsyncSearchCursor(
            source,
            fields=fields,
            where=where,
            geometry_filter=geometry_filter,
            **query_kwargs,
        )

    async def __aiter__(self) -> AsyncIterator[Row]:
        # See UpdateCursor.__iter__: snapshot ids, then fetch rows per batch.
        object_ids = [_snapshot_object_id(row) async for row in self._search._rows(include_geometry=False)]
        stream_kwargs = self._search._stream_kwargs()
        for start in range(0, len(object_ids), self._batch_size):
            chunk = object_ids[start : start + self._batch_size]
            # Finish paging the chunk before a caller can edit its selection.
            wanted = set(chunk)
            rows = []
            async for row in self._search._rows(**_chunk_overrides(stream_kwargs, chunk)):
                if row.object_id in wanted:
                    wanted.remove(row.object_id)
                    rows.append(row)
                    if not wanted:
                        break
            for match in rows:
                yield match

    def update_row(
        self,
        row: Row,
        *,
        attributes: Mapping[str, Any] | None = None,
        geometry: "Mapping[str, Any] | BaseGeometry | None" = None,
    ) -> None:
        """Queue only the supplied attributes and geometry for *row*.

        A Shapely *geometry*, or one that states no ``spatialReference``, is in the
        coordinate system that *row* was read in.
        """
        self._pending.append(_update_feature(row.feature, attributes, geometry))


__all__ = [
    "SHAPE_TOKEN",
    "AsyncInsertCursor",
    "AsyncSearchCursor",
    "AsyncUpdateCursor",
    "InsertCursor",
    "Row",
    "SearchCursor",
    "UpdateCursor",
]
