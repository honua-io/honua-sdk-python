"""Tests for connect_source / async_connect_source standalone URL discovery."""

from __future__ import annotations

import inspect
from typing import Any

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
        assert conn.open_cog() is not None

    with connect_source("https://cdn.example.com/tiles/world.pmtiles") as conn:
        assert conn.protocol == "pmtiles"
        assert conn.pmtiles() is not None

    with connect_source("https://cdn.example.com/vectors/parcels.geoparquet") as conn:
        assert conn.protocol == "geoparquet"

    with connect_source("https://demo.honua.io/rest/services/maui/FeatureServer/2") as conn:
        assert conn.protocol == "geoservices-feature-service"
        assert conn.source().descriptor.protocol == "geoservices-feature-service"

    with connect_source("https://demo.honua.io/ogc/features/collections/parcels/items") as conn:
        assert conn.protocol == "ogc-features"
        assert conn.source().descriptor.protocol == "ogc-features"

    with connect_source("https://demo.honua.io/wfs?service=WFS&request=GetCapabilities") as conn:
        assert conn.protocol == "wfs"
        assert conn.wfs() is not None


def test_connect_source_standalone_roots_and_non_doubled_path_probe() -> None:
    seen_paths: list[str] = []

    def stac_root(req: httpx.Request) -> httpx.Response:
        seen_paths.append(req.url.path)
        return httpx.Response(200, json={"stac_version": "1.0.0", "id": "catalog", "title": "Earth Catalog"})

    with connect_source("https://catalog.example.com", transport=httpx.MockTransport(stac_root)) as conn:
        assert conn.protocol == "stac"
        assert conn.stac().catalog()["title"] == "Earth Catalog"
    # Probe + catalog() both hit "/" (never "/stac"!)
    assert seen_paths == ["/", "/"]

    odata_paths: list[str] = []

    def odata_root(req: httpx.Request) -> httpx.Response:
        odata_paths.append(req.url.path)
        if req.url.path == "/v4":
            return httpx.Response(200, json={"@odata.context": "https://api.example.com/v4/$metadata", "value": []})
        return httpx.Response(404)

    with connect_source("https://api.example.com/v4", transport=httpx.MockTransport(odata_root)) as conn:
        assert conn.protocol == "odata"
        assert conn.odata().service_document()["value"] == []
    # Never doubled to "/v4/v4" or "/v4/odata"!
    assert odata_paths == ["/v4", "/v4"]

    ogc_paths: list[str] = []

    def ogc_root(req: httpx.Request) -> httpx.Response:
        ogc_paths.append(req.url.path)
        if req.url.path == "/api":
            return httpx.Response(200, json={"title": "OGC API", "links": [{"rel": "data", "href": "/api/collections"}]})
        if req.url.path == "/api/collections":
            return httpx.Response(200, json={"collections": [{"id": "roads"}]})
        return httpx.Response(404)

    with connect_source("https://ogc.example.com/api", transport=httpx.MockTransport(ogc_root)) as conn:
        assert conn.protocol == "ogc-features"
        assert conn.ogc_features().collections()["collections"][0]["id"] == "roads"
    assert ogc_paths == ["/api", "/api/collections"]


@pytest.mark.anyio
async def test_async_connect_source_standalone_and_honua_fallback() -> None:
    seen: list[str] = []

    def ogc_handler(req: httpx.Request) -> httpx.Response:
        seen.append(req.url.path)
        if req.url.path == "/":
            return httpx.Response(200, json={"title": "Async OGC", "links": [{"rel": "conformance", "href": "/conformance"}]})
        if req.url.path == "/conformance":
            return httpx.Response(200, json={"conformsTo": []})
        return httpx.Response(404)

    async with async_connect_source("https://ogc.example.com", transport=httpx.MockTransport(ogc_handler)) as conn:
        assert conn.protocol == "ogc-features"
        assert await conn.ogc_features().conformance() == {"conformsTo": []}
    assert seen == ["/", "/conformance"]

    def honua_root(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/capabilities":
            return httpx.Response(200, json={"serverVersion": "2026.2.0", "protocols": ["ogc-features"]})
        return httpx.Response(404)

    with connect_source("https://demo.honua.io", transport=httpx.MockTransport(honua_root)) as sync_conn:
        assert sync_conn.protocol == "honua-server"
        with pytest.raises(ValueError, match="layer or collection"):
            sync_conn.source()

    with pytest.raises(ValueError, match="credentials"):
        connect_source("https://user:pass@demo.honua.io/data.tif")
    with pytest.raises(ValueError, match="fragment"):
        connect_source("https://demo.honua.io/data.tif#band=1")


@pytest.mark.anyio
async def test_standalone_ogc_collection_source_queries_discovered_root() -> None:
    seen: list[str] = []

    def standalone_collection(req: httpx.Request) -> httpx.Response:
        seen.append(req.url.path)
        if req.url.path == "/api/collections/roads/items":
            return httpx.Response(
                200,
                json={"type": "FeatureCollection", "features": [{"type": "Feature", "id": "r1", "properties": {"name": "Main"}, "geometry": None}]},
            )
        if req.url.path == "/api/collections/roads/queryables":
            return httpx.Response(200, json={"title": "Roads", "properties": {"name": {"type": "string"}}})
        return httpx.Response(404)

    transport = httpx.MockTransport(standalone_collection)
    with connect_source("https://example.com/api/collections/roads", transport=transport) as sync_conn:
        res = sync_conn.source().query()
        assert len(res.features) == 1
        assert sync_conn.source().schema().name == "Roads"

    async with async_connect_source("https://example.com/api/collections/roads", transport=transport) as async_conn:
        async_res = await async_conn.source().query()
        assert len(async_res.features) == 1
        assert (await async_conn.source().schema()).name == "Roads"

    assert seen == [
        "/api/collections/roads/items",
        "/api/collections/roads/queryables",
        "/api/collections/roads/items",
        "/api/collections/roads/queryables",
    ]


def test_standalone_hyphenated_stac_and_odata_paths_probe_and_bind_root() -> None:
    stac_paths: list[str] = []

    def stac_api(req: httpx.Request) -> httpx.Response:
        stac_paths.append(req.url.path)
        if req.url.path == "/stac-api":
            return httpx.Response(200, json={"stac_version": "1.0.0", "id": "cat", "links": []})
        return httpx.Response(404)

    with connect_source("https://example.com/stac-api", transport=httpx.MockTransport(stac_api)) as conn:
        assert conn.protocol == "stac"
        assert conn.stac().catalog()["id"] == "cat"
    assert stac_paths == ["/stac-api", "/stac-api"]

    odata_paths: list[str] = []

    def odata_v4(req: httpx.Request) -> httpx.Response:
        odata_paths.append(req.url.path)
        if req.url.path == "/odata-v4":
            return httpx.Response(200, json={"@odata.context": "https://example.com/odata-v4/$metadata", "value": []})
        return httpx.Response(404)

    with connect_source("https://example.com/odata-v4", transport=httpx.MockTransport(odata_v4)) as conn:
        assert conn.protocol == "odata"
        assert conn.odata().service_document()["value"] == []
    assert odata_paths == ["/odata-v4", "/odata-v4"]

    encoded_paths: list[str] = []

    def encoded_handler(req: httpx.Request) -> httpx.Response:
        encoded_paths.append(req.url.raw_path.decode("ascii").split("?", 1)[0])
        return httpx.Response(200, json={"type": "FeatureCollection", "features": []})

    with connect_source(
        "https://example.com/api/collections/road%20network",
        transport=httpx.MockTransport(encoded_handler),
    ) as enc_conn:
        assert enc_conn.inspection.collection_id == "road network"
        enc_conn.source().query()
    assert encoded_paths == ["/api/collections/road%20network/items"]


@pytest.mark.anyio
async def test_folder_featureserver_and_signed_query_params_preserved() -> None:
    fs_paths: list[str] = []

    def fs_handler(req: httpx.Request) -> httpx.Response:
        fs_paths.append(req.url.raw_path.decode("ascii").split("?", 1)[0])
        return httpx.Response(200, json={"features": []})

    fs_url = "https://example.com/gis/rest/services/Transport/Roads/FeatureServer/0"
    with connect_source(fs_url, transport=httpx.MockTransport(fs_handler)) as fs_conn:
        assert fs_conn.inspection.service_id == "Transport/Roads"
        fs_conn.source().query()
    async with async_connect_source(fs_url, transport=httpx.MockTransport(fs_handler)) as afs_conn:
        await afs_conn.source().query()
    assert fs_paths == [
        "/gis/rest/services/Transport/Roads/FeatureServer/0/query",
        "/gis/rest/services/Transport/Roads/FeatureServer/0/query",
    ]

    signed_urls: list[str] = []

    def signed_stac(req: httpx.Request) -> httpx.Response:
        signed_urls.append(str(req.url))
        if req.url.params.get("sig") != "abc":
            return httpx.Response(401, json={"detail": "missing signature"})
        return httpx.Response(200, json={"stac_version": "1.0.0", "id": "secure-cat", "links": []})

    with connect_source("https://example.com/catalog?sig=abc", transport=httpx.MockTransport(signed_stac)) as sconn:
        assert sconn.stac().catalog()["id"] == "secure-cat"
    async with async_connect_source(
        "https://example.com/catalog?sig=abc", transport=httpx.MockTransport(signed_stac)
    ) as asconn:
        assert (await asconn.stac().catalog())["id"] == "secure-cat"
    assert all("sig=abc" in u for u in signed_urls) and len(signed_urls) == 4


@pytest.mark.parametrize("connect", [connect_source, async_connect_source])
@pytest.mark.anyio
async def test_a_raster_opens_over_plain_http_when_its_connection_opted_in(connect: Any) -> None:
    address = "http://data.example.com/dem.tif?sig=abc"
    for opted_in in (True, False):
        connection = connect(address, allow_insecure_http=opted_in)
        connection = await connection if inspect.isawaitable(connection) else connection
        if opted_in:
            assert connection.open_cog() is not None
        else:
            with pytest.raises(ValueError, match="allow_insecure_http"):
                connection.open_cog()
