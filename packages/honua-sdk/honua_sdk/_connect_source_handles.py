"""Sync and async connection handles returned by ``connect_source`` and ``async_connect_source``."""

from __future__ import annotations

from types import TracebackType
from typing import TYPE_CHECKING

from ._connect_source_probe import (
    ConnectedSourceProtocol,
    SourceInspection,
    _AsyncStandaloneOgcTransport,
    _SyncStandaloneOgcTransport,
)

if TYPE_CHECKING:
    from .async_client import AsyncHonuaClient
    from .client import HonuaClient
    from .cog import AsyncCogSession, CogSession
    from .ogc import AsyncHonuaOgcFeatures, HonuaOgcFeatures
    from .protocols.odata import AsyncODataClient, ODataClient
    from .protocols.pmtiles import AsyncPmtilesClient, PmtilesClient
    from .protocols.stac import AsyncStacClient, StacClient
    from .protocols.wfs import AsyncWfsClient, WfsClient
    from .source import AsyncSource, Source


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
            return self._client.layer(self._inspection.service_id, self._inspection.layer_id)
        if self._inspection.collection_id is not None:
            return self._client.collection(self._inspection.collection_id)
        raise ValueError(
            f"Connected {self.protocol!r} URL does not identify a specific layer or collection."
        )

    def stac(self) -> StacClient:
        wrapper = self._client.stac()
        if self._inspection.endpoint_root is not None:
            wrapper.root = self._inspection.endpoint_root
        return wrapper

    def odata(self) -> ODataClient:
        wrapper = self._client.odata()
        if self._inspection.endpoint_root is not None:
            wrapper.root = self._inspection.endpoint_root
        return wrapper

    def wfs(self) -> WfsClient:
        wrapper = self._client.wfs()
        if self._inspection.endpoint_root is not None:
            wrapper.path = self._inspection.endpoint_root or "/"
        return wrapper

    def ogc_features(self) -> HonuaOgcFeatures:
        if self._inspection.endpoint_root is not None:
            from .ogc import HonuaOgcFeatures as _SyncOgcFeatures  # noqa: PLC0415

            return _SyncOgcFeatures(_SyncStandaloneOgcTransport(self._client, self._inspection.endpoint_root))
        return self._client.ogc_features()

    def pmtiles(self) -> PmtilesClient:
        return self._client.pmtiles()

    def open_cog(self) -> CogSession:
        return self._client.cog().open_url(self._inspection.url)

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
            return self._client.layer(self._inspection.service_id, self._inspection.layer_id)
        if self._inspection.collection_id is not None:
            return self._client.collection(self._inspection.collection_id)
        raise ValueError(
            f"Connected {self.protocol!r} URL does not identify a specific layer or collection."
        )

    def stac(self) -> AsyncStacClient:
        wrapper = self._client.stac()
        if self._inspection.endpoint_root is not None:
            wrapper.root = self._inspection.endpoint_root
        return wrapper

    def odata(self) -> AsyncODataClient:
        wrapper = self._client.odata()
        if self._inspection.endpoint_root is not None:
            wrapper.root = self._inspection.endpoint_root
        return wrapper

    def wfs(self) -> AsyncWfsClient:
        wrapper = self._client.wfs()
        if self._inspection.endpoint_root is not None:
            wrapper.path = self._inspection.endpoint_root or "/"
        return wrapper

    def ogc_features(self) -> AsyncHonuaOgcFeatures:
        if self._inspection.endpoint_root is not None:
            from .ogc import AsyncHonuaOgcFeatures as _AsyncOgcFeatures  # noqa: PLC0415

            return _AsyncOgcFeatures(_AsyncStandaloneOgcTransport(self._client, self._inspection.endpoint_root))
        return self._client.ogc_features()

    def pmtiles(self) -> AsyncPmtilesClient:
        return self._client.pmtiles()

    def open_cog(self) -> AsyncCogSession:
        return self._client.cog().open_url(self._inspection.url)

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
