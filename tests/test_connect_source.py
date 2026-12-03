"""Tests for connect_source / async_connect_source standalone URL discovery."""

from __future__ import annotations

import httpx
import pytest

from honua_sdk.connect import (
    _normalize_connect_url,
    async_connect_source,
    connect_source,
)


def test_normalize_connect_url_handles_extended_protocol_suffixes() -> None:
    assert _normalize_connect_url("https://demo.honua.io/odata/Features") == "https://demo.honua.io"
    assert _normalize_connect_url("https://demo.honua.io/stac/collections/landsat") == "https://demo.honua.io"
    assert _normalize_connect_url("https://demo.honua.io/wfs") == "https://demo.honua.io"
    assert _normalize_connect_url("https://demo.honua.io/ogc/styles/streets") == "https://demo.honua.io"
    assert (
        _normalize_connect_url("https://demo.honua.io/rest/services/basemap/VectorTileServer")
        == "https://demo.honua.io"
    )


def test_connect_source_static_protocol_hints_sync() -> None:
    with connect_source("https://data.example.com/imagery/dem.tif?sig=abc") as conn:
        assert conn.protocol == "cog"
        assert conn.url == "https://data.example.com/imagery/dem.tif?sig=abc"
        assert conn.client is not None
        assert conn.open_cog() is not None

    with connect_source("https://demo.honua.io/ogc/features") as conn:
        assert conn.protocol == "ogc-features"
        assert conn.ogc_features() is not None

    with connect_source("https://cdn.example.com/tiles/world.pmtiles") as conn:
        assert conn.protocol == "pmtiles"
        assert conn.pmtiles() is not None

    with connect_source("https://cdn.example.com/vectors/parcels.geoparquet") as conn:
        assert conn.protocol == "geoparquet"

    with connect_source("https://demo.honua.io/rest/services/maui/FeatureServer/2") as conn:
        assert conn.protocol == "geoservices-feature-service"
        assert conn.inspection.service_id == "maui"
        assert conn.inspection.layer_id == 2
        src = conn.source()
        assert src.descriptor.protocol == "geoservices-feature-service"

    with connect_source("https://demo.honua.io/ogc/features/collections/parcels/items") as conn:
        assert conn.protocol == "ogc-features"
        assert conn.inspection.collection_id == "parcels"
        src = conn.source()
        assert src.descriptor.protocol == "ogc-features"

    with connect_source("https://demo.honua.io/stac") as conn:
        assert conn.protocol == "stac"
        assert conn.stac() is not None

    with connect_source("https://demo.honua.io/odata/Features") as conn:
        assert conn.protocol == "odata"
        assert conn.odata() is not None

    with connect_source("https://demo.honua.io/wfs?service=WFS&request=GetCapabilities") as conn:
        assert conn.protocol == "wfs"
        assert conn.wfs() is not None


def test_connect_source_json_probing_and_honua_server_fallback() -> None:
    def stac_root(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"stac_version": "1.0.0", "id": "catalog", "title": "Earth Catalog"})

    with connect_source("https://catalog.example.com", transport=httpx.MockTransport(stac_root)) as conn:
        assert conn.protocol == "stac"
        assert conn.inspection.title == "Earth Catalog"

    def odata_root(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"@odata.context": "https://api.example.com/$metadata", "value": []})

    with connect_source("https://api.example.com/v4", transport=httpx.MockTransport(odata_root)) as conn:
        assert conn.protocol == "odata"

    def ogc_root(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"title": "OGC API", "links": [{"rel": "data", "href": "/collections"}]},
        )

    with connect_source("https://ogc.example.com", transport=httpx.MockTransport(ogc_root)) as conn:
        assert conn.protocol == "ogc-features"
        assert conn.inspection.title == "OGC API"

    def honua_root(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/capabilities":
            return httpx.Response(200, json={"serverVersion": "2026.2.0", "protocols": ["ogc-features"]})
        return httpx.Response(404)

    with connect_source("https://demo.honua.io", transport=httpx.MockTransport(honua_root)) as conn:
        assert conn.protocol == "honua-server"
        assert conn.inspection.capabilities is not None
        assert conn.inspection.capabilities.server_version == "2026.2.0"
        with pytest.raises(ValueError, match="layer or collection"):
            conn.source()


@pytest.mark.anyio
async def test_async_connect_source_discovery_and_validation() -> None:
    def stac_root(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"stac_version": "1.0.0", "id": "async-cat", "title": "Async STAC"})

    async with async_connect_source("https://stac.example.com", transport=httpx.MockTransport(stac_root)) as conn:
        assert conn.protocol == "stac"
        assert conn.inspection.title == "Async STAC"
        assert conn.stac() is not None

    conn = await async_connect_source("https://demo.honua.io/rest/services/parcels/FeatureServer/0")
    try:
        assert conn.protocol == "geoservices-feature-service"
        assert conn.source().descriptor.protocol == "geoservices-feature-service"
    finally:
        await conn.aclose()

    with pytest.raises(ValueError, match="credentials"):
        connect_source("https://user:pass@demo.honua.io/data.tif")
    with pytest.raises(ValueError, match="fragment"):
        connect_source("https://demo.honua.io/data.tif#band=1")
    with pytest.raises(TypeError, match="unexpected keyword argument"):
        connect_source("https://demo.honua.io/data.tif", unknown=1)  # type: ignore[call-overload]
