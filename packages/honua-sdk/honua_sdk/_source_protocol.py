"""Structural protocols for the sync and async client surfaces used by :class:`Source`."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator, Mapping, Sequence
from typing import TYPE_CHECKING, Any, TypedDict, Unpack, runtime_checkable
from typing import Protocol as TypingProtocol

from ._edit_features import EditFeatures

if TYPE_CHECKING:
    import httpx
    import pyarrow as pa

    from ._endpoints import ColumnarQueryOptions, ParquetQueryOptions
    from .grpc import HonuaGrpcAsyncClient, HonuaGrpcClient
    from .models import ApplyEditsResult, FeatureQuery, FeatureQueryResult, QueryFeature, ServiceAddress
    from .ogc import AsyncHonuaOgcFeatures, HonuaOgcFeatures
    from .protocols import (
        AsyncGeoServicesFeatureServerClient,
        AsyncGeoServicesGeometryServerClient,
        AsyncGeoServicesImageServerClient,
        AsyncGeoServicesMapServerClient,
        AsyncODataClient,
        AsyncOgcMapsClient,
        AsyncOgcTilesClient,
        AsyncStacClient,
        AsyncWfsClient,
        AsyncWmsClient,
        AsyncWmtsClient,
        GeoServicesFeatureServerClient,
        GeoServicesGeometryServerClient,
        GeoServicesImageServerClient,
        GeoServicesMapServerClient,
        ODataClient,
        OgcMapsClient,
        OgcTilesClient,
        StacClient,
        WfsClient,
        WmsClient,
        WmtsClient,
    )


class QueryCallOptions(TypedDict, total=False):
    """Per-request transport overrides forwarded by :class:`Source` query calls."""

    timeout: float | httpx.Timeout | None
    extra_headers: Mapping[str, str] | None
    idempotency_key: str | None


class ApplyEditsOptions(TypedDict, total=False):
    """Optional keyword arguments accepted by ``apply_edits_result(...)``."""

    adds: EditFeatures | None
    updates: EditFeatures | None
    deletes: Sequence[int] | str | None
    rollback_on_failure: bool
    idempotency_key: str | None
    timeout: float | httpx.Timeout | None
    extra_headers: Mapping[str, str] | None


class GrpcClientOptions(TypedDict, total=False):
    """Optional keyword arguments accepted by ``client.grpc(...)``."""

    target: str | None
    insecure: bool | None
    credentials: Any
    timeout: float | httpx.Timeout | None
    extra_metadata: Mapping[str, str] | None


@runtime_checkable
class SourceClientProtocol(TypingProtocol):
    """Structural type for the sync client surface used by :class:`Source`."""

    def query(
        self,
        source: str | FeatureQuery,
        /,
        **options: Unpack[QueryCallOptions],
    ) -> FeatureQueryResult: ...
    def iter_query(
        self,
        source: str | FeatureQuery,
        /,
        **options: Unpack[QueryCallOptions],
    ) -> Iterator[QueryFeature]: ...
    def apply_edits_result(
        self,
        service_id: str | ServiceAddress,
        layer_id: int,
        **options: Unpack[ApplyEditsOptions],
    ) -> ApplyEditsResult: ...
    def feature_server(self, service_id: str | ServiceAddress) -> GeoServicesFeatureServerClient: ...
    def map_server(self, service_id: str | ServiceAddress) -> GeoServicesMapServerClient: ...
    def image_server(self, service_id: str | ServiceAddress | None = ...) -> GeoServicesImageServerClient: ...
    def geometry_server(self) -> GeoServicesGeometryServerClient: ...
    def ogc_features(self) -> HonuaOgcFeatures: ...
    def ogc_tiles(self) -> OgcTilesClient: ...
    def ogc_maps(self) -> OgcMapsClient: ...
    def stac(self) -> StacClient: ...
    def wfs(self) -> WfsClient: ...
    def wms(self, service_id: str) -> WmsClient: ...
    def wmts(self, service_id: str) -> WmtsClient: ...
    def odata(self) -> ODataClient: ...
    def grpc(self, **options: Unpack[GrpcClientOptions]) -> HonuaGrpcClient: ...
    def query_arrow(
        self,
        service_id: str | ServiceAddress,
        layer_id: int,
        **options: Unpack[ColumnarQueryOptions],
    ) -> pa.Table: ...
    def query_parquet(
        self,
        service_id: str | ServiceAddress,
        layer_id: int,
        **options: Unpack[ParquetQueryOptions],
    ) -> bytes | pa.Table: ...


@runtime_checkable
class AsyncSourceClientProtocol(TypingProtocol):
    """Structural type for the async client surface used by :class:`AsyncSource`."""

    async def query(
        self,
        source: str | FeatureQuery,
        /,
        **options: Unpack[QueryCallOptions],
    ) -> FeatureQueryResult: ...
    def iter_query(
        self,
        source: str | FeatureQuery,
        /,
        **options: Unpack[QueryCallOptions],
    ) -> AsyncIterator[QueryFeature]: ...
    async def apply_edits_result(
        self,
        service_id: str | ServiceAddress,
        layer_id: int,
        **options: Unpack[ApplyEditsOptions],
    ) -> ApplyEditsResult: ...
    def feature_server(self, service_id: str | ServiceAddress) -> AsyncGeoServicesFeatureServerClient: ...
    def map_server(self, service_id: str | ServiceAddress) -> AsyncGeoServicesMapServerClient: ...
    def image_server(self, service_id: str | ServiceAddress | None = ...) -> AsyncGeoServicesImageServerClient: ...
    def geometry_server(self) -> AsyncGeoServicesGeometryServerClient: ...
    def ogc_features(self) -> AsyncHonuaOgcFeatures: ...
    def ogc_tiles(self) -> AsyncOgcTilesClient: ...
    def ogc_maps(self) -> AsyncOgcMapsClient: ...
    def stac(self) -> AsyncStacClient: ...
    def wfs(self) -> AsyncWfsClient: ...
    def wms(self, service_id: str) -> AsyncWmsClient: ...
    def wmts(self, service_id: str) -> AsyncWmtsClient: ...
    def odata(self) -> AsyncODataClient: ...
    def grpc(self, **options: Unpack[GrpcClientOptions]) -> HonuaGrpcAsyncClient: ...
    async def query_arrow(
        self,
        service_id: str | ServiceAddress,
        layer_id: int,
        **options: Unpack[ColumnarQueryOptions],
    ) -> pa.Table: ...
    async def query_parquet(
        self,
        service_id: str | ServiceAddress,
        layer_id: int,
        **options: Unpack[ParquetQueryOptions],
    ) -> bytes | pa.Table: ...
