"""Sync and async connection handles returned by ``connect_source`` and ``async_connect_source``."""

from __future__ import annotations

from collections.abc import Mapping
from types import TracebackType
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qsl, urlsplit

from ._connect_source_probe import (
    ConnectedSourceProtocol,
    SourceInspection,
    _AsyncStandaloneOgcTransport,
    _SyncStandaloneOgcTransport,
)
from ._endpoints import DEFAULT_MAX_COLUMNAR_BYTES
from ._http import to_http_error
from ._stream_bounds import (
    _read_bounded,
    _read_bounded_async,
    _read_error_body,
    _read_error_body_async,
)
from .async_client import AsyncHonuaClient as _AsyncHonuaClient
from .client import HonuaClient as _HonuaClient
from .models import ServiceAddress

if TYPE_CHECKING:
    import geopandas as gpd
    import httpx
    import pyarrow as pa

    from .async_client import AsyncHonuaClient
    from .client import HonuaClient
    from .cog import AsyncCogSession, CogSession
    from .ogc import AsyncHonuaOgcFeatures, HonuaOgcFeatures
    from .protocols.odata import AsyncODataClient, ODataClient
    from .protocols.pmtiles import AsyncPmtilesClient, PmtilesClient
    from .protocols.stac import AsyncStacClient, StacClient
    from .protocols.wfs import AsyncWfsClient, WfsClient
    from .source import AsyncSource, Source


_PROTOCOL_ONLY_QUERY_KEYS = frozenset({"service", "request", "version", "f"})


def _resolve_geoparquet_max_bytes(max_bytes: int | None) -> int:
    if max_bytes is None:
        return DEFAULT_MAX_COLUMNAR_BYTES
    if isinstance(max_bytes, bool) or max_bytes <= 0:
        raise ValueError("max_bytes must be a positive integer.")
    return max_bytes


def _geoparquet_request_target(url: str) -> tuple[str, dict[str, str] | None]:
    parts = urlsplit(url)
    path = parts.path or "/"
    params = dict(parse_qsl(parts.query, keep_blank_values=True))
    return path, (params or None)


def _filter_persistent_query_params(
    query_params: Mapping[str, str],
    *,
    protocol: str | None = None,
) -> dict[str, str]:
    excluded = _PROTOCOL_ONLY_QUERY_KEYS if protocol == "wfs" else frozenset({"f"})
    return {k: v for k, v in query_params.items() if k.lower() not in excluded}


def _service_target(inspection: SourceInspection, service_id: str) -> str | ServiceAddress:
    if inspection.service_url is not None:
        return ServiceAddress(inspection.service_url)
    return service_id


class _StandaloneHonuaClient(_HonuaClient):
    """``HonuaClient`` subclass binding protocol wrappers to a discovered standalone root."""

    _endpoint_root: str | None = None
    _default_params: Mapping[str, str] = {}

    def stac(self) -> StacClient:
        wrapper = super().stac()
        if self._endpoint_root is not None:
            wrapper.root = self._endpoint_root
        return wrapper

    def odata(self) -> ODataClient:
        wrapper = super().odata()
        if self._endpoint_root is not None:
            wrapper.root = self._endpoint_root
        return wrapper

    def wfs(self) -> WfsClient:
        wrapper = super().wfs()
        if self._endpoint_root is not None:
            wrapper.path = self._endpoint_root or "/"
        return wrapper

    def ogc_features(self) -> HonuaOgcFeatures:
        if self._endpoint_root is not None:
            from .ogc import HonuaOgcFeatures as _SyncOgcFeatures  # noqa: PLC0415

            return _SyncOgcFeatures(_SyncStandaloneOgcTransport(self, self._endpoint_root))
        return super().ogc_features()


class _StandaloneAsyncHonuaClient(_AsyncHonuaClient):
    """``AsyncHonuaClient`` subclass binding protocol wrappers to a discovered standalone root."""

    _endpoint_root: str | None = None
    _default_params: Mapping[str, str] = {}

    def stac(self) -> AsyncStacClient:
        wrapper = super().stac()
        if self._endpoint_root is not None:
            wrapper.root = self._endpoint_root
        return wrapper

    def odata(self) -> AsyncODataClient:
        wrapper = super().odata()
        if self._endpoint_root is not None:
            wrapper.root = self._endpoint_root
        return wrapper

    def wfs(self) -> AsyncWfsClient:
        wrapper = super().wfs()
        if self._endpoint_root is not None:
            wrapper.path = self._endpoint_root or "/"
        return wrapper

    def ogc_features(self) -> AsyncHonuaOgcFeatures:
        if self._endpoint_root is not None:
            from .ogc import AsyncHonuaOgcFeatures as _AsyncOgcFeatures  # noqa: PLC0415

            return _AsyncOgcFeatures(_AsyncStandaloneOgcTransport(self, self._endpoint_root))
        return super().ogc_features()


def _build_standalone_sync_client(
    base_url: str,
    client_kwargs: dict[str, Any],
    endpoint_root: str | None = None,
) -> _StandaloneHonuaClient:
    default_params: Mapping[str, str] = client_kwargs.pop("_default_params", {})
    client = _StandaloneHonuaClient(base_url, **client_kwargs)
    client._endpoint_root = endpoint_root
    client._default_params = default_params
    return client


def _build_standalone_async_client(
    base_url: str,
    client_kwargs: dict[str, Any],
    endpoint_root: str | None = None,
) -> _StandaloneAsyncHonuaClient:
    default_params: Mapping[str, str] = client_kwargs.pop("_default_params", {})
    client = _StandaloneAsyncHonuaClient(base_url, **client_kwargs)
    client._endpoint_root = endpoint_root
    client._default_params = default_params
    return client


class ConnectedSource:
    """Synchronous connection handle returned by :func:`connect_source`."""

    def __init__(self, client: HonuaClient, inspection: SourceInspection) -> None:
        self._client = client
        self._inspection = inspection

    @property
    def client(self) -> HonuaClient:
        return self._client

    @property
    def inspection(self) -> SourceInspection:
        return self._inspection

    @property
    def protocol(self) -> ConnectedSourceProtocol:
        return self._inspection.protocol

    @property
    def url(self) -> str:
        return self._inspection.url

    def source(self) -> Source:
        if self._inspection.service_id is not None and self._inspection.layer_id is not None:
            return self._client.layer(
                _service_target(self._inspection, self._inspection.service_id),
                self._inspection.layer_id,
            )
        if self._inspection.collection_id is not None:
            protocol = "stac" if self._inspection.protocol == "stac" else "ogc-features"
            return self._client.collection(self._inspection.collection_id, protocol=protocol)
        raise ValueError(
            f"Connected {self.protocol!r} URL does not identify a specific layer or collection."
        )

    def stac(self) -> StacClient:
        return self._client.stac()

    def odata(self) -> ODataClient:
        return self._client.odata()

    def wfs(self) -> WfsClient:
        return self._client.wfs()

    def ogc_features(self) -> HonuaOgcFeatures:
        return self._client.ogc_features()

    def pmtiles(self) -> PmtilesClient:
        return self._client.pmtiles()

    def open_cog(self) -> CogSession:
        return self._client.cog().open_url(self._inspection.url)

    def _has_queryable_source(self) -> bool:
        return (
            self._inspection.service_id is not None and self._inspection.layer_id is not None
        ) or self._inspection.collection_id is not None

    def _fetch_geoparquet_bytes(
        self,
        *,
        timeout: float | httpx.Timeout | None = None,
        max_bytes: int | None = None,
    ) -> bytes:
        budget = _resolve_geoparquet_max_bytes(max_bytes)
        path, params = _geoparquet_request_target(self._inspection.url)
        with self._client.stream_request("GET", path, params=params, timeout=timeout) as response:
            if not response.is_success:
                _read_error_body(response)
                raise to_http_error(response)
            return _read_bounded(response, budget)

    def to_arrow(
        self,
        *,
        timeout: float | httpx.Timeout | None = None,
        max_bytes: int | None = None,
    ) -> pa.Table:
        """Read a connected GeoParquet (v1.1 / v2.0) file or layer/collection into a :class:`pyarrow.Table`."""
        if self.protocol == "geoparquet":
            from .arrow import decode_parquet, ensure_pyarrow  # noqa: PLC0415

            ensure_pyarrow()
            return decode_parquet(self._fetch_geoparquet_bytes(timeout=timeout, max_bytes=max_bytes))
        if self._has_queryable_source():
            return self.source().to_arrow(timeout=timeout)
        raise ValueError(
            f"Connected {self.protocol!r} URL does not support GeoParquet or columnar Arrow reads."
        )

    def to_geodataframe(
        self,
        *,
        crs: Any = None,
        timeout: float | httpx.Timeout | None = None,
    ) -> gpd.GeoDataFrame:
        """Read a connected GeoParquet (v1.1 / v2.0) file or layer/collection into a GeoDataFrame."""
        if self.protocol == "geoparquet":
            from .geopandas import parquet_to_geodataframe  # noqa: PLC0415

            return parquet_to_geodataframe(self._fetch_geoparquet_bytes(timeout=timeout), crs=crs)
        if self._has_queryable_source():
            return self.source().to_geodataframe(crs=crs, timeout=timeout)
        raise ValueError(
            f"Connected {self.protocol!r} URL does not support GeoParquet or GeoDataFrame reads."
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> ConnectedSource:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()


class AsyncConnectedSource:
    """Asynchronous connection handle returned by :func:`async_connect_source`."""

    def __init__(self, client: AsyncHonuaClient, inspection: SourceInspection) -> None:
        self._client = client
        self._inspection = inspection

    @property
    def client(self) -> AsyncHonuaClient:
        return self._client

    @property
    def inspection(self) -> SourceInspection:
        return self._inspection

    @property
    def protocol(self) -> ConnectedSourceProtocol:
        return self._inspection.protocol

    @property
    def url(self) -> str:
        return self._inspection.url

    def source(self) -> AsyncSource:
        if self._inspection.service_id is not None and self._inspection.layer_id is not None:
            return self._client.layer(
                _service_target(self._inspection, self._inspection.service_id),
                self._inspection.layer_id,
            )
        if self._inspection.collection_id is not None:
            protocol = "stac" if self._inspection.protocol == "stac" else "ogc-features"
            return self._client.collection(self._inspection.collection_id, protocol=protocol)
        raise ValueError(
            f"Connected {self.protocol!r} URL does not identify a specific layer or collection."
        )

    def stac(self) -> AsyncStacClient:
        return self._client.stac()

    def odata(self) -> AsyncODataClient:
        return self._client.odata()

    def wfs(self) -> AsyncWfsClient:
        return self._client.wfs()

    def ogc_features(self) -> AsyncHonuaOgcFeatures:
        return self._client.ogc_features()

    def pmtiles(self) -> AsyncPmtilesClient:
        return self._client.pmtiles()

    def open_cog(self) -> AsyncCogSession:
        return self._client.cog().open_url(self._inspection.url)

    def _has_queryable_source(self) -> bool:
        return (
            self._inspection.service_id is not None and self._inspection.layer_id is not None
        ) or self._inspection.collection_id is not None

    async def _fetch_geoparquet_bytes(
        self,
        *,
        timeout: float | httpx.Timeout | None = None,
        max_bytes: int | None = None,
    ) -> bytes:
        budget = _resolve_geoparquet_max_bytes(max_bytes)
        path, params = _geoparquet_request_target(self._inspection.url)
        async with self._client.stream_request("GET", path, params=params, timeout=timeout) as response:
            if not response.is_success:
                await _read_error_body_async(response)
                raise to_http_error(response)
            return await _read_bounded_async(response, budget)

    async def to_arrow(
        self,
        *,
        timeout: float | httpx.Timeout | None = None,
        max_bytes: int | None = None,
    ) -> pa.Table:
        """Read a connected GeoParquet (v1.1 / v2.0) file or layer/collection into a :class:`pyarrow.Table`."""
        if self.protocol == "geoparquet":
            from .arrow import decode_parquet, ensure_pyarrow  # noqa: PLC0415

            ensure_pyarrow()
            return decode_parquet(await self._fetch_geoparquet_bytes(timeout=timeout, max_bytes=max_bytes))
        if self._has_queryable_source():
            return await self.source().to_arrow(timeout=timeout)
        raise ValueError(
            f"Connected {self.protocol!r} URL does not support GeoParquet or columnar Arrow reads."
        )

    async def to_geodataframe(
        self,
        *,
        crs: Any = None,
        timeout: float | httpx.Timeout | None = None,
    ) -> gpd.GeoDataFrame:
        """Read a connected GeoParquet (v1.1 / v2.0) file or layer/collection into a GeoDataFrame."""
        if self.protocol == "geoparquet":
            from .geopandas import parquet_to_geodataframe  # noqa: PLC0415

            return parquet_to_geodataframe(await self._fetch_geoparquet_bytes(timeout=timeout), crs=crs)
        if self._has_queryable_source():
            return await self.source().to_geodataframe(crs=crs, timeout=timeout)
        raise ValueError(
            f"Connected {self.protocol!r} URL does not support GeoParquet or GeoDataFrame reads."
        )

    async def aclose(self) -> None:
        await self._client.close()

    async def close(self) -> None:
        await self._client.close()

    async def __aenter__(self) -> AsyncConnectedSource:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.close()
