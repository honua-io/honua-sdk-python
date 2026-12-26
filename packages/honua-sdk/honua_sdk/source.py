"""Canonical Source/Query/Result facade shared across SDKs."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator, Mapping, Sequence
from contextlib import aclosing
from dataclasses import replace
from typing import TYPE_CHECKING, Any, Unpack, cast

if TYPE_CHECKING:
    import duckdb
    import geopandas as gpd
    import httpx
    import polars as pl
    import pyarrow as pa

    from .cursors import (
        AsyncInsertCursor,
        AsyncSearchCursor,
        AsyncUpdateCursor,
        InsertCursor,
        SearchCursor,
        UpdateCursor,
    )

from . import _notebook as _nb
from . import _source_columnar as _col
from . import _source_grpc as _grpc
from . import _source_grpc_edits as _grpc_edits
from ._edit_features import EditFeatures
from ._geodataframe_diff import save_edits_async, save_edits_sync
from ._grpc_calls import GrpcCallOptions
from ._odata_crs import layer_with_requested_crs, require_stored_crs
from ._selection_batches import SelectionBatches
from ._source_columnar import QueryOptions
from ._source_protocol import AsyncSourceClientProtocol, QueryCallOptions, SourceClientProtocol
from ._source_query import (
    _NORMALIZED_QUERY_PROTOCOLS,
    _feature_query_for_source,
    _result_from_legacy,
    _split_query_call,
    split_grpc_call,
)
from ._source_statistics import build_count_query, build_statistics_query, extract_count
from ._source_verify import (
    call_opts,
    iter_pages_async,
    iter_pages_sync,
    run_verified_query_async,
    run_verified_query_sync,
)
from .errors import HonuaCapabilityNotSupportedError
from .models import (
    ApplyEditsResult,
    Capability,
    LayerSchema,
    Protocol,
    Query,
    QueryFeature,
    Result,
    ServiceAddress,
    SourceDescriptor,
    StatisticSpec,
    normalize_capability,
    normalize_protocol,
)
from .models._sources import _service_reference

__all__ = [
    "AsyncSource",
    "AsyncSourceClientProtocol",
    "Source",
    "SourceClientProtocol",
]

_FACADE_CAPABILITY_PROTOCOLS = {
    "query": _NORMALIZED_QUERY_PROTOCOLS,
    "stream": _NORMALIZED_QUERY_PROTOCOLS,
    "applyEdits": frozenset(("geoservices-feature-service", "grpc")),
}


def _schema_from_ogc_queryables(collection_id: str, payload: Mapping[str, Any]) -> LayerSchema:
    raw_props = payload.get("properties")
    metadata: dict[str, Any] = dict(payload)
    metadata.setdefault("name", payload.get("title") or collection_id)
    if "fields" not in metadata and isinstance(raw_props, Mapping):
        metadata["fields"] = raw_props
    return LayerSchema.from_metadata(metadata)


def _of_layer(descriptor: SourceDescriptor, layer_id: int | None) -> SourceDescriptor:
    """Return *descriptor*, addressed to another layer of its service when *layer_id* names one."""
    resolved = _layer_id(descriptor) if layer_id is None else layer_id
    return replace(descriptor, locator=replace(descriptor.locator, layer_id=resolved))


def _unsupported_schema_error(descriptor: SourceDescriptor) -> HonuaCapabilityNotSupportedError:
    return HonuaCapabilityNotSupportedError(
        "schema",
        descriptor.protocol,
        source_id=descriptor.id,
        reason=(
            f"Source.schema() is supported for 'grpc', 'geoservices-feature-service', and 'ogc-features' "
            f"sources, not {descriptor.protocol!r}."
        ),
    )


def _dispatch_apply_edits_sync(source: Source, edit_params: Mapping[str, Any]) -> ApplyEditsResult:
    source._require("applyEdits")
    if source.descriptor.protocol == "grpc":
        return _grpc_edits.grpc_apply_edits_sync(source._client, source.descriptor, edit_params)
    return source._client.apply_edits_result(
        _service_id(source.descriptor), _layer_id(source.descriptor), **edit_params
    )


async def _dispatch_apply_edits_async(source: AsyncSource, edit_params: Mapping[str, Any]) -> ApplyEditsResult:
    source._require("applyEdits")
    if source.descriptor.protocol == "grpc":
        return await _grpc_edits.grpc_apply_edits_async(source._client, source.descriptor, edit_params)
    return await source._client.apply_edits_result(
        _service_id(source.descriptor), _layer_id(source.descriptor), **edit_params
    )


class Source:
    """Source-bound facade over the shared query API and protocol escape hatches.

    Binds a :class:`SourceDescriptor` to a :class:`HonuaClient` so callers
    can issue protocol-neutral :class:`Query` requests (``query``,
    ``stream``) without rebuilding the source identifier on each call.
    Routes requests through the canonical query dispatcher and exposes
    capability introspection via :meth:`supports`; falls back to the
    underlying protocol clients (``feature_server``, ``ogc_features``,
    ``stac``, ``odata``) when callers need protocol-specific escape
    hatches. Construct via :meth:`HonuaClient.source` rather than
    directly.

    Attributes:
        descriptor: The normalized :class:`SourceDescriptor` describing
            this source's protocol, addressing fields, and advertised
            capabilities.
    """

    def __init__(
        self,
        client: SourceClientProtocol,
        descriptor: SourceDescriptor | Mapping[str, Any],
    ) -> None:
        self._client = client
        self.descriptor = _coerce_descriptor(descriptor)

    @property
    def id(self) -> str:
        return self.descriptor.id

    @property
    def protocol_id(self) -> str:
        return self.descriptor.protocol

    def supports(self, capability: Capability | str) -> bool:
        return _source_facade_supports(self.descriptor, capability)

    def query(
        self,
        query: Query | Mapping[str, Any] | None = None,
        *,
        verify: bool = False,
        **options: Unpack[QueryOptions],
    ) -> Result[QueryFeature]:
        """Run a canonical source query and collect normalized features.

        Accepts a :class:`Query` (or mapping) plus canonical keyword overrides
        from :class:`QueryOptions`. It reads every page of
        the result up to ``limit``. Use :meth:`stream` or :meth:`pages` to
        process a large result without holding all of it.
        """
        query_model, timeout, extra_headers, idempotency_key = _split_query_call(query, options)
        self._require("query")
        if verify:
            return run_verified_query_sync(self, query_model, call_opts(timeout, extra_headers, idempotency_key))
        if self.descriptor.protocol == "grpc":
            return _grpc.grpc_query_sync(
                self, query_model, GrpcCallOptions.for_read(timeout, extra_headers, idempotency_key)
            )
        self._require_answerable_crs(query_model, timeout, extra_headers)
        batches = SelectionBatches(query_model, self.descriptor.protocol)
        for batch in batches:
            feature_query = _feature_query_for_source(self.descriptor, batch)
            legacy_result = self._client.query(
                feature_query, timeout=timeout, extra_headers=extra_headers, idempotency_key=idempotency_key
            )
            batches.add(_result_from_legacy(legacy_result, self.descriptor, batch))
        return batches.result()

    def pages(
        self, query: Query | Mapping[str, Any] | None = None, **options: Unpack[QueryOptions]
    ) -> Iterator[Result[QueryFeature]]:
        """Yield page-sized :class:`Result` batches without loading the whole layer into memory."""
        query_model, timeout, extra_headers, idempotency_key = _split_query_call(query, options)
        self._require("stream")
        yield from iter_pages_sync(self, query_model, call_opts(timeout, extra_headers, idempotency_key))

    def _require_answerable_crs(
        self, query: Query, timeout: float | httpx.Timeout | None, extra_headers: Mapping[str, str] | None
    ) -> None:
        layer_id = layer_with_requested_crs(self.descriptor, query)
        if layer_id is not None:
            odata = self._client.odata()
            path = f"{odata.root}/Layers({layer_id})"
            layer = odata._read(path, None, timeout=timeout, extra_headers=extra_headers)
            require_stored_crs(self.descriptor, query, layer)

    def query_all(
        self,
        query: Query | Mapping[str, Any] | None = None,
        **options: Unpack[QueryOptions],
    ) -> tuple[QueryFeature, ...]:
        """Return all normalized features for a canonical source query."""
        result = self._collect(query, **options)
        return result.features

    def count(self, where: str | None = None, **options: Unpack[QueryCallOptions]) -> int:
        """Return the number of matching features using a count-only server request."""
        return extract_count(self.id, self.query(build_count_query(where), **options))

    def statistics(
        self,
        stats: Sequence[StatisticSpec],
        *,
        group_by: str | Sequence[str] | None = None,
        where: str | None = None,
        **options: Unpack[QueryCallOptions],
    ) -> Result[QueryFeature]:
        """Compute typed server-side summary statistics without downloading raw features."""
        return self.query(build_statistics_query(stats, group_by=group_by, where=where), **options)

    def _collect(
        self,
        query: Query | Mapping[str, Any] | None,
        **options: Unpack[QueryOptions],
    ) -> Result[QueryFeature]:
        if self.descriptor.protocol != "grpc":
            return self.query(query, **options)
        query_model, call_options = split_grpc_call(query, options)
        self._require("query")
        return _grpc.grpc_collect_sync(self, query_model, call_options)

    def stream(
        self,
        query: Query | Mapping[str, Any] | None = None,
        **options: Unpack[QueryOptions],
    ) -> Iterator[QueryFeature]:
        """Stream normalized features for a canonical source query."""
        query_model, timeout, extra_headers, idempotency_key = _split_query_call(query, options)
        self._require("stream")
        if self.descriptor.protocol == "grpc":
            yield from _grpc.grpc_stream_sync(
                self, query_model, GrpcCallOptions.for_read(timeout, extra_headers, idempotency_key)
            )
            return
        self._require_answerable_crs(query_model, timeout, extra_headers)
        batches = SelectionBatches(query_model, self.descriptor.protocol)
        for batch in batches:
            feature_query = _feature_query_for_source(self.descriptor, batch)
            for feature in self._client.iter_query(
                feature_query, timeout=timeout, extra_headers=extra_headers, idempotency_key=idempotency_key
            ):
                batches.count_rows(1)
                yield replace(feature, protocol=self.descriptor.protocol, source=self.descriptor.id)

    def iter_features(
        self,
        query: Query | Mapping[str, Any] | None = None,
        **options: Unpack[QueryOptions],
    ) -> Iterator[QueryFeature]:
        """Alias for ``stream()`` using a Python iterator name."""
        yield from self.stream(query, **options)

    def save_edits(
        self, original: "gpd.GeoDataFrame", edited: "gpd.GeoDataFrame", **options: Any
    ) -> tuple[ApplyEditsResult, ...]:
        """Compare *edited* with *original* and send only added, changed, and deleted rows."""
        return save_edits_sync(self, (original, edited), options)

    def apply_edits(  # noqa: PLR0913 -- mirrors the public client signature
        self,
        *,
        adds: EditFeatures | None = None,
        updates: EditFeatures | None = None,
        deletes: Sequence[int] | str | None = None,
        rollback_on_failure: bool = True,
        idempotency_key: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> ApplyEditsResult:
        """Apply edits for source protocols that expose a normalized edit helper.

        Args:
            adds: Features to insert: SDK features, GeoJSON features, mappings
                with ``attributes`` and ``geometry``, or a GeoDataFrame.
            updates: Features to update, in the same shapes, each with its
                object ID.
            deletes: Either a sequence of object ids or a comma-string of
                ids to delete.
            rollback_on_failure: Whether the server should roll the entire
                batch back if any individual edit fails.
            idempotency_key: Stripe-style ``Idempotency-Key`` header value.
            timeout: Per-request timeout forwarded to the transport layer.
            extra_headers: Additional HTTP headers merged onto the request.
        """
        return _dispatch_apply_edits_sync(
            self,
            {
                "adds": adds,
                "updates": updates,
                "deletes": deletes,
                "rollback_on_failure": rollback_on_failure,
                "idempotency_key": idempotency_key,
                "timeout": timeout,
                "extra_headers": extra_headers,
            },
        )

    def protocol(self, kind: Protocol | str | None = None) -> Any:
        """Return the native protocol client for source-specific operations."""
        return _protocol_client(self._client, self.descriptor, kind)

    def schema(self, layer_id: int | None = None) -> LayerSchema:
        """Return a typed :class:`LayerSchema` for this source's layer or collection.

        Routes by protocol: gRPC uses a zero-row metadata query,
        ``geoservices-feature-service`` reads layer metadata, and
        ``ogc-features`` reads ``/queryables``. Protocols without a normalized
        schema endpoint raise :class:`HonuaCapabilityNotSupportedError`.
        """
        protocol = self.descriptor.protocol
        if protocol == "grpc":
            return _grpc.grpc_schema_sync(self._client, _of_layer(self.descriptor, layer_id))
        if protocol == "geoservices-feature-service":
            resolved = _layer_id(self.descriptor) if layer_id is None else layer_id
            return cast(LayerSchema, self.protocol("geoservices-feature-service").schema(resolved))
        if protocol == "ogc-features":
            collection_id = self.descriptor.locator.collection_id or self.descriptor.id
            payload = self._client.ogc_features().queryables(collection_id)
            return _schema_from_ogc_queryables(collection_id, payload)
        raise _unsupported_schema_error(self.descriptor)

    def search_cursor(
        self,
        fields: Sequence[str] | None = None,
        *,
        where: str | None = None,
        geometry_filter: Mapping[str, Any] | None = None,
        **query_kwargs: Any,
    ) -> "SearchCursor":
        """Open a lazy :class:`~honua_sdk.cursors.SearchCursor` over this source.

        The ``da.SearchCursor`` analogue — iterate ``(geometry, attrs)``
        rows lazily without materializing the whole result.
        """
        from .cursors import SearchCursor

        return SearchCursor(
            self,
            fields=fields,
            where=where,
            geometry_filter=geometry_filter,
            **query_kwargs,
        )

    def iter_rows(
        self,
        fields: Sequence[str] | None = None,
        *,
        where: str | None = None,
        geometry_filter: Mapping[str, Any] | None = None,
        **query_kwargs: Any,
    ) -> "Iterator[Any]":
        """Lazily iterate cursor rows (alias for ``search_cursor(...)`` iteration)."""
        yield from self.search_cursor(
            fields,
            where=where,
            geometry_filter=geometry_filter,
            **query_kwargs,
        )

    def update_cursor(
        self,
        fields: Sequence[str] | None = None,
        *,
        where: str | None = None,
        geometry_filter: Mapping[str, Any] | None = None,
        batch_size: int = 200,
        rollback_on_failure: bool = True,
        **query_kwargs: Any,
    ) -> "UpdateCursor":
        """Open an :class:`~honua_sdk.cursors.UpdateCursor` (iterate + batched write-back)."""
        from .cursors import UpdateCursor

        return UpdateCursor(
            self,
            fields=fields,
            where=where,
            geometry_filter=geometry_filter,
            batch_size=batch_size,
            rollback_on_failure=rollback_on_failure,
            **query_kwargs,
        )

    def insert_cursor(
        self,
        *,
        batch_size: int = 200,
        rollback_on_failure: bool = True,
    ) -> "InsertCursor":
        """Open an :class:`~honua_sdk.cursors.InsertCursor` (batched feature inserts)."""
        from .cursors import InsertCursor

        return InsertCursor(self, batch_size=batch_size, rollback_on_failure=rollback_on_failure)

    def to_geodataframe(
        self,
        query: Query | Mapping[str, Any] | None = None,
        *,
        format: str | None = None,
        source: str | None = None,
        **query_kwargs: Unpack[QueryOptions],
    ) -> "gpd.GeoDataFrame":
        """Run a query and return its features as a GeoPandas ``GeoDataFrame``."""
        return cast("gpd.GeoDataFrame", _col.source_to_geodataframe(self, query, {"format": format, "source": source, **query_kwargs}))

    def to_arrow(self, query: Query | Mapping[str, Any] | None = None, **query_kwargs: Unpack[QueryOptions]) -> "pa.Table":
        """Run a query and return its features as a :class:`pyarrow.Table`."""
        return _col.source_to_arrow(self, query, query_kwargs)

    def iter_arrow(self, query: Query | Mapping[str, Any] | None = None, **query_kwargs: Unpack[QueryOptions]) -> Iterator["pa.Table"]:
        """Yield paginated GeoArrow :class:`pyarrow.Table` batches from this source."""
        yield from _col.source_iter_arrow(self, query, query_kwargs)

    def to_polars(self, query: Query | Mapping[str, Any] | None = None, **query_kwargs: Unpack[QueryOptions]) -> "pl.DataFrame":
        """Run a query and return its features as a Polars ``DataFrame``."""
        return cast("pl.DataFrame", _col.source_to_polars(self, query, query_kwargs))

    def to_duckdb(
        self,
        query: Query | Mapping[str, Any] | None = None,
        *,
        connection: Any = None,
        **query_kwargs: Unpack[QueryOptions],
    ) -> "duckdb.DuckDBPyRelation":
        """Run a query and return its features as a DuckDB relation."""
        return cast("duckdb.DuckDBPyRelation", _col.source_to_duckdb(self, query, {"connection": connection, **query_kwargs}))

    def explore(self, query: Query | Mapping[str, Any] | None = None, **kwargs: Any) -> Any:
        """Run a query and display an interactive map preview."""
        return _col.source_explore(self, query, kwargs)

    def _repr_html_(self) -> str:
        return _nb.render_source_html(self)

    def _require(self, capability: Capability | str) -> None:
        normalized = normalize_capability(capability)
        if not self.supports(normalized):
            raise HonuaCapabilityNotSupportedError(
                normalized,
                self.descriptor.protocol,
                source_id=self.descriptor.id,
                reason=_unsupported_facade_reason(self.descriptor, normalized),
            )


class AsyncSource:
    """Async source-bound facade over the shared query API and protocol escape hatches.

    Asynchronous counterpart to :class:`Source`. Binds a
    :class:`SourceDescriptor` to an :class:`AsyncHonuaClient` so callers
    can ``await`` protocol-neutral :class:`Query` requests (``query``,
    ``stream``) without rebuilding the source identifier on each call.
    Capability introspection (:meth:`supports`) and protocol escape
    hatches mirror the sync facade. Construct via
    :meth:`AsyncHonuaClient.source` rather than directly.

    Attributes:
        descriptor: The normalized :class:`SourceDescriptor` describing
            this source's protocol, addressing fields, and advertised
            capabilities.
    """

    def __init__(
        self,
        client: AsyncSourceClientProtocol,
        descriptor: SourceDescriptor | Mapping[str, Any],
    ) -> None:
        self._client = client
        self.descriptor = _coerce_descriptor(descriptor)

    @property
    def id(self) -> str:
        return self.descriptor.id

    @property
    def protocol_id(self) -> str:
        return self.descriptor.protocol

    def supports(self, capability: Capability | str) -> bool:
        return _source_facade_supports(self.descriptor, capability)

    async def query(
        self,
        query: Query | Mapping[str, Any] | None = None,
        *,
        verify: bool = False,
        **options: Unpack[QueryOptions],
    ) -> Result[QueryFeature]:
        """Async counterpart to :meth:`Source.query`."""
        query_model, timeout, extra_headers, idempotency_key = _split_query_call(query, options)
        self._require("query")
        if verify:
            return await run_verified_query_async(
                self, query_model, call_opts(timeout, extra_headers, idempotency_key)
            )
        if self.descriptor.protocol == "grpc":
            return await _grpc.grpc_query_async(
                self, query_model, GrpcCallOptions.for_read(timeout, extra_headers, idempotency_key)
            )
        await self._require_answerable_crs(query_model, timeout, extra_headers)
        batches = SelectionBatches(query_model, self.descriptor.protocol)
        for batch in batches:
            feature_query = _feature_query_for_source(self.descriptor, batch)
            legacy_result = await self._client.query(
                feature_query, timeout=timeout, extra_headers=extra_headers, idempotency_key=idempotency_key
            )
            batches.add(_result_from_legacy(legacy_result, self.descriptor, batch))
        return batches.result()

    async def pages(
        self, query: Query | Mapping[str, Any] | None = None, **options: Unpack[QueryOptions]
    ) -> AsyncIterator[Result[QueryFeature]]:
        """Async counterpart to :meth:`Source.pages`."""
        query_model, timeout, extra_headers, idempotency_key = _split_query_call(query, options)
        self._require("stream")
        async for page in iter_pages_async(self, query_model, call_opts(timeout, extra_headers, idempotency_key)):
            yield page

    async def _require_answerable_crs(
        self, query: Query, timeout: float | httpx.Timeout | None, extra_headers: Mapping[str, str] | None
    ) -> None:
        layer_id = layer_with_requested_crs(self.descriptor, query)
        if layer_id is not None:
            odata = self._client.odata()
            path = f"{odata.root}/Layers({layer_id})"
            layer = await odata._read(path, None, timeout=timeout, extra_headers=extra_headers)
            require_stored_crs(self.descriptor, query, layer)

    async def query_all(
        self,
        query: Query | Mapping[str, Any] | None = None,
        **options: Unpack[QueryOptions],
    ) -> tuple[QueryFeature, ...]:
        """Return all normalized features for a canonical source query."""
        result = await self._collect(query, **options)
        return result.features

    async def count(self, where: str | None = None, **options: Unpack[QueryCallOptions]) -> int:
        """Async counterpart to :meth:`Source.count`."""
        return extract_count(self.id, await self.query(build_count_query(where), **options))

    async def statistics(
        self,
        stats: Sequence[StatisticSpec],
        *,
        group_by: str | Sequence[str] | None = None,
        where: str | None = None,
        **options: Unpack[QueryCallOptions],
    ) -> Result[QueryFeature]:
        """Async counterpart to :meth:`Source.statistics`."""
        return await self.query(build_statistics_query(stats, group_by=group_by, where=where), **options)

    async def _collect(
        self,
        query: Query | Mapping[str, Any] | None,
        **options: Unpack[QueryOptions],
    ) -> Result[QueryFeature]:
        if self.descriptor.protocol != "grpc":
            return await self.query(query, **options)
        query_model, call_options = split_grpc_call(query, options)
        self._require("query")
        return await _grpc.grpc_collect_async(self, query_model, call_options)

    async def stream(
        self,
        query: Query | Mapping[str, Any] | None = None,
        **options: Unpack[QueryOptions],
    ) -> AsyncIterator[QueryFeature]:
        """Async counterpart to :meth:`Source.stream`."""
        query_model, timeout, extra_headers, idempotency_key = _split_query_call(query, options)
        self._require("stream")
        if self.descriptor.protocol == "grpc":
            async with aclosing(_grpc.grpc_stream_async(
                self, query_model, GrpcCallOptions.for_read(timeout, extra_headers, idempotency_key)
            )) as stream:
                async for feature in stream:
                    yield feature
            return
        await self._require_answerable_crs(query_model, timeout, extra_headers)
        batches = SelectionBatches(query_model, self.descriptor.protocol)
        for batch in batches:
            feature_query = _feature_query_for_source(self.descriptor, batch)
            async for feature in self._client.iter_query(
                feature_query, timeout=timeout, extra_headers=extra_headers, idempotency_key=idempotency_key
            ):
                batches.count_rows(1)
                yield replace(feature, protocol=self.descriptor.protocol, source=self.descriptor.id)

    async def iter_features(
        self,
        query: Query | Mapping[str, Any] | None = None,
        **options: Unpack[QueryOptions],
    ) -> AsyncIterator[QueryFeature]:
        """Alias for ``stream()`` using a Python iterator name."""
        async for feature in self.stream(query, **options):
            yield feature

    async def save_edits(
        self, original: "gpd.GeoDataFrame", edited: "gpd.GeoDataFrame", **options: Any
    ) -> tuple[ApplyEditsResult, ...]:
        """Async counterpart to :meth:`Source.save_edits`."""
        return await save_edits_async(self, (original, edited), options)

    async def apply_edits(  # noqa: PLR0913 -- mirrors the public client signature
        self,
        *,
        adds: EditFeatures | None = None,
        updates: EditFeatures | None = None,
        deletes: Sequence[int] | str | None = None,
        rollback_on_failure: bool = True,
        idempotency_key: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> ApplyEditsResult:
        """Async counterpart to :meth:`Source.apply_edits`."""
        return await _dispatch_apply_edits_async(
            self,
            {
                "adds": adds,
                "updates": updates,
                "deletes": deletes,
                "rollback_on_failure": rollback_on_failure,
                "idempotency_key": idempotency_key,
                "timeout": timeout,
                "extra_headers": extra_headers,
            },
        )

    def protocol(self, kind: Protocol | str | None = None) -> Any:
        """Return the native protocol client for source-specific operations."""
        return _protocol_client(self._client, self.descriptor, kind)

    async def schema(self, layer_id: int | None = None) -> LayerSchema:
        """Return a typed :class:`LayerSchema` for this source's layer or collection.

        Asynchronous counterpart to :meth:`Source.schema`. Routes by protocol:
        gRPC uses a zero-row metadata query, ``geoservices-feature-service``
        reads layer metadata, and ``ogc-features`` reads ``/queryables``.
        Protocols without a normalized schema endpoint raise
        :class:`HonuaCapabilityNotSupportedError`.
        """
        protocol = self.descriptor.protocol
        if protocol == "grpc":
            return await _grpc.grpc_schema_async(self._client, _of_layer(self.descriptor, layer_id))
        if protocol == "geoservices-feature-service":
            resolved = _layer_id(self.descriptor) if layer_id is None else layer_id
            return cast(LayerSchema, await self.protocol("geoservices-feature-service").schema(resolved))
        if protocol == "ogc-features":
            collection_id = self.descriptor.locator.collection_id or self.descriptor.id
            payload = await self._client.ogc_features().queryables(collection_id)
            return _schema_from_ogc_queryables(collection_id, payload)
        raise _unsupported_schema_error(self.descriptor)

    def search_cursor(
        self,
        fields: Sequence[str] | None = None,
        *,
        where: str | None = None,
        geometry_filter: Mapping[str, Any] | None = None,
        **query_kwargs: Any,
    ) -> "AsyncSearchCursor":
        """Open a lazy :class:`~honua_sdk.cursors.AsyncSearchCursor` over this source."""
        from .cursors import AsyncSearchCursor

        return AsyncSearchCursor(
            self,
            fields=fields,
            where=where,
            geometry_filter=geometry_filter,
            **query_kwargs,
        )

    def iter_rows(
        self,
        fields: Sequence[str] | None = None,
        *,
        where: str | None = None,
        geometry_filter: Mapping[str, Any] | None = None,
        **query_kwargs: Any,
    ) -> "AsyncIterator[Any]":
        """Lazily iterate cursor rows (alias for ``search_cursor(...)`` iteration)."""
        return self.search_cursor(
            fields,
            where=where,
            geometry_filter=geometry_filter,
            **query_kwargs,
        ).__aiter__()

    def update_cursor(
        self,
        fields: Sequence[str] | None = None,
        *,
        where: str | None = None,
        geometry_filter: Mapping[str, Any] | None = None,
        batch_size: int = 200,
        rollback_on_failure: bool = True,
        **query_kwargs: Any,
    ) -> "AsyncUpdateCursor":
        """Open an :class:`~honua_sdk.cursors.AsyncUpdateCursor` (iterate + batched write-back)."""
        from .cursors import AsyncUpdateCursor

        return AsyncUpdateCursor(
            self,
            fields=fields,
            where=where,
            geometry_filter=geometry_filter,
            batch_size=batch_size,
            rollback_on_failure=rollback_on_failure,
            **query_kwargs,
        )

    def insert_cursor(
        self,
        *,
        batch_size: int = 200,
        rollback_on_failure: bool = True,
    ) -> "AsyncInsertCursor":
        """Open an :class:`~honua_sdk.cursors.AsyncInsertCursor` (batched feature inserts)."""
        from .cursors import AsyncInsertCursor

        return AsyncInsertCursor(self, batch_size=batch_size, rollback_on_failure=rollback_on_failure)

    async def to_geodataframe(
        self,
        query: Query | Mapping[str, Any] | None = None,
        *,
        format: str | None = None,
        source: str | None = None,
        **query_kwargs: Unpack[QueryOptions],
    ) -> "gpd.GeoDataFrame":
        """Run a query and return its features as a GeoPandas ``GeoDataFrame``."""
        return cast(
            "gpd.GeoDataFrame",
            await _col.async_source_to_geodataframe(self, query, {"format": format, "source": source, **query_kwargs}),
        )

    async def to_arrow(self, query: Query | Mapping[str, Any] | None = None, **query_kwargs: Unpack[QueryOptions]) -> "pa.Table":
        """Run a query and return its features as a :class:`pyarrow.Table`."""
        return await _col.async_source_to_arrow(self, query, query_kwargs)

    async def iter_arrow(
        self, query: Query | Mapping[str, Any] | None = None, **query_kwargs: Unpack[QueryOptions]
    ) -> AsyncIterator["pa.Table"]:
        """Yield paginated GeoArrow :class:`pyarrow.Table` batches from this source."""
        async with aclosing(_col.async_source_iter_arrow(self, query, query_kwargs)) as tables:
            async for table in tables:
                yield table

    async def to_polars(self, query: Query | Mapping[str, Any] | None = None, **query_kwargs: Unpack[QueryOptions]) -> "pl.DataFrame":
        """Run a query and return its features as a Polars ``DataFrame``."""
        return cast("pl.DataFrame", await _col.async_source_to_polars(self, query, query_kwargs))

    async def to_duckdb(
        self,
        query: Query | Mapping[str, Any] | None = None,
        *,
        connection: Any = None,
        **query_kwargs: Unpack[QueryOptions],
    ) -> "duckdb.DuckDBPyRelation":
        """Run a query and return its features as a DuckDB relation."""
        return cast(
            "duckdb.DuckDBPyRelation",
            await _col.async_source_to_duckdb(self, query, {"connection": connection, **query_kwargs}),
        )

    async def explore(self, query: Query | Mapping[str, Any] | None = None, **kwargs: Any) -> Any:
        """Run a query and display an interactive map preview."""
        return await _col.async_source_explore(self, query, kwargs)

    def _repr_html_(self) -> str:
        return _nb.render_source_html(self)

    def _require(self, capability: Capability | str) -> None:
        normalized = normalize_capability(capability)
        if not self.supports(normalized):
            raise HonuaCapabilityNotSupportedError(
                normalized,
                self.descriptor.protocol,
                source_id=self.descriptor.id,
                reason=_unsupported_facade_reason(self.descriptor, normalized),
            )


def _source_facade_supports(descriptor: SourceDescriptor, capability: Capability | str) -> bool:
    normalized = normalize_capability(capability)
    if not descriptor.supports(normalized):
        return False
    protocols = _FACADE_CAPABILITY_PROTOCOLS.get(normalized)
    if protocols is None:
        return True
    return descriptor.protocol in protocols


def _unsupported_facade_reason(descriptor: SourceDescriptor, capability: str) -> str | None:
    if not descriptor.supports(capability):
        return None
    return (
        f"The Python source facade does not expose normalized {capability} "
        f"for protocol {descriptor.protocol!r}; use source.protocol(...) for native operations."
    )


def _coerce_descriptor(value: SourceDescriptor | Mapping[str, Any]) -> SourceDescriptor:
    if isinstance(value, SourceDescriptor):
        return value
    if isinstance(value, Mapping):
        return SourceDescriptor.from_dict(value)
    raise TypeError("descriptor must be a SourceDescriptor or mapping.")


_NOARG_PROTOCOL_METHODS: Mapping[str, str] = {
    "geoservices-geometry-service": "geometry_server",
    "ogc-tiles": "ogc_tiles",
    "ogc-maps": "ogc_maps",
    "stac": "stac",
    "wfs": "wfs",
    "odata": "odata",
}
_SERVICE_PROTOCOL_METHODS: Mapping[str, str] = {
    "geoservices-feature-service": "feature_server",
    "geoservices-map-service": "map_server",
    "geoservices-image-service": "image_server",
}


def _protocol_client(
    client: SourceClientProtocol | AsyncSourceClientProtocol,
    descriptor: SourceDescriptor,
    kind: Protocol | str | None,
) -> Any:
    protocol = normalize_protocol(kind or descriptor.protocol)
    locator = descriptor.locator
    service = _service_reference(locator.service_id or descriptor.id, locator.url, protocol)
    if protocol == "grpc":
        return _grpc.open_grpc_client(client, descriptor)
    if protocol in _SERVICE_PROTOCOL_METHODS:
        return getattr(client, _SERVICE_PROTOCOL_METHODS[protocol])(service)
    if protocol == "ogc-features":
        ogc = client.ogc_features()
        return ogc.collection(locator.collection_id) if locator.collection_id is not None else ogc
    if protocol in _NOARG_PROTOCOL_METHODS:
        return getattr(client, _NOARG_PROTOCOL_METHODS[protocol])()
    if protocol in {"wms", "wmts"}:
        return getattr(client, protocol)(locator.service_id or descriptor.id)
    raise HonuaCapabilityNotSupportedError(
        "connect",
        protocol,
        source_id=descriptor.id,
        reason="No native protocol client is available for this source protocol.",
    )


def _service_id(descriptor: SourceDescriptor) -> str | ServiceAddress:
    return _service_reference(descriptor.locator.service_id or descriptor.id, descriptor.locator.url, descriptor.protocol)


def _layer_id(descriptor: SourceDescriptor) -> int:
    return 0 if descriptor.locator.layer_id is None else descriptor.locator.layer_id
