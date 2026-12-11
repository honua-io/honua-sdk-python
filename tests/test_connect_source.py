"""Tests for connect_source / async_connect_source standalone URL discovery."""

from __future__ import annotations

import inspect
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from honua_admin import AsyncHonuaAdminClient, HonuaAdminClient
from honua_sdk import AsyncHonuaClient, HonuaClient, HonuaError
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


async def _finish(outcome: Any) -> Any:
    return await outcome if inspect.isawaitable(outcome) else outcome


@pytest.mark.parametrize("connect", [connect_source, async_connect_source])
@pytest.mark.parametrize("path", ["stac", "wfs", "odata", "ogc/features", "somewhere"])
@pytest.mark.anyio
async def test_a_token_in_the_address_of_a_connection_needs_https(connect: Any, path: str) -> None:
    asked: list[httpx.URL] = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(request.url)
        return httpx.Response(200, json={})

    with pytest.raises(ValueError, match="allow_insecure_http"):
        connection = await _finish(
            connect(f"http://data.example.com/{path}?token=long-secret", transport=httpx.MockTransport(answer))
        )
        await _finish(connection.client._request("GET", f"/{path}/collections"))

    assert asked == []


@pytest.mark.parametrize("connect", [connect_source, async_connect_source])
@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
@pytest.mark.anyio
async def test_a_token_in_the_address_of_a_connection_goes_to_no_other_origin(connect: Any, status: int) -> None:
    hosts: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        return httpx.Response(status, headers={"Location": f"https://other.example.com/?{request.url.query.decode()}"})

    options = {"transport": httpx.MockTransport(answer), "follow_redirects": True}
    connection = await _finish(connect("https://data.example.com/stac?token=long-secret", **options))

    with pytest.raises(HonuaError, match="repeats a credential"):
        await _finish(connection.client._request("GET", "/stac/collections"))

    assert hosts == ["data.example.com"]


@pytest.mark.parametrize("client_type", [HonuaClient, AsyncHonuaClient])
@pytest.mark.parametrize("path", ["/stac/search", "/stac/collections", "/ogc/features/collections/parcels/items"])
@pytest.mark.anyio
async def test_a_token_marks_a_page_of_a_list(client_type: Any, path: str) -> None:
    server = httpx.MockTransport(lambda _request: httpx.Response(200, json={"features": []}))
    client = client_type("http://data.example.com", transport=server)

    assert (await _finish(client._request("GET", path, params={"token": "next:2"}))).status_code == 200


@pytest.mark.parametrize("client_type", [HonuaClient, AsyncHonuaClient, HonuaAdminClient, AsyncHonuaAdminClient])
@pytest.mark.anyio
async def test_a_token_in_the_address_of_a_file_needs_https(client_type: Any) -> None:
    asked: list[httpx.URL] = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(request.url)
        return httpx.Response(200)

    client = client_type("http://data.example.com", transport=httpx.MockTransport(answer))
    address = "http://data.example.com/files/a?token=long-secret"
    downloads: list[Callable[[], Any]] = (
        [lambda: client.download_export(address)]
        if "Admin" in client_type.__name__
        else [
            lambda: client.pmtiles().header(address),
            lambda: client.pmtiles().head(address),
            lambda: client.printing().download_result(address),
            lambda: client._request("GET", "/files/a", params={"token": "long-secret"}),
        ]
    )
    for download in downloads:
        with pytest.raises(ValueError, match="allow_insecure_http"):
            await _finish(download())

    assert asked == []


@pytest.mark.anyio
async def test_connect_source_geoparquet_to_arrow_and_geodataframe() -> None:
    import io
    import json

    pa = pytest.importorskip("pyarrow")
    pq = pytest.importorskip("pyarrow.parquet")
    gpd = pytest.importorskip("geopandas")
    shapely = pytest.importorskip("shapely")
    from shapely.geometry import Point

    wkb = shapely.to_wkb(Point(-157.85, 21.30))
    schema = pa.schema(
        [
            pa.field("parcel_id", pa.string()),
            pa.field(
                "shape",
                pa.binary(),
                metadata={
                    b"ARROW:extension:name": b"parquet.geometry",
                    b"ARROW:extension:metadata": json.dumps({"crs": "EPSG:4326"}).encode("utf-8"),
                },
            ),
        ]
    )
    tbl = pa.table([pa.array(["P-1"]), pa.array([wkb], type=pa.binary())], schema=schema)
    buf = io.BytesIO()
    pq.write_table(tbl, buf)
    parquet_bytes = buf.getvalue()

    seen_urls: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen_urls.append(str(req.url))
        if req.url.params.get("sig") != "signed":
            return httpx.Response(403, text="forbidden")
        return httpx.Response(200, content=parquet_bytes, headers={"content-type": "application/vnd.apache.parquet"})

    url = "https://cdn.example.com/vectors/parcels.parquet?sig=signed"
    with connect_source(url, transport=httpx.MockTransport(handler)) as conn:
        assert conn.protocol == "geoparquet"
        arrow_table = conn.to_arrow()
        assert arrow_table.num_rows == 1
        assert arrow_table.column("parcel_id").to_pylist() == ["P-1"]
        gdf = conn.to_geodataframe()
        assert isinstance(gdf, gpd.GeoDataFrame)
        assert gdf.geometry.name == "shape"
        assert gdf.crs.to_epsg() == 4326
        assert gdf.geometry.iloc[0].geom_type == "Point"
        with pytest.raises(ValueError, match="max_bytes"):
            conn.to_arrow(max_bytes=0)

    async with async_connect_source(url, transport=httpx.MockTransport(handler)) as aconn:
        assert aconn.protocol == "geoparquet"
        async_table = await aconn.to_arrow()
        assert async_table.num_rows == 1
        async_gdf = await aconn.to_geodataframe(crs=3857)
        assert isinstance(async_gdf, gpd.GeoDataFrame)
        assert async_gdf.crs.to_epsg() == 3857

    assert len(seen_urls) == 4
    assert all("sig=signed" in u for u in seen_urls)

    with connect_source("https://cdn.example.com/tiles/world.pmtiles") as pm_conn:
        with pytest.raises(ValueError, match="does not support"):
            pm_conn.to_arrow()
        with pytest.raises(ValueError, match="does not support"):
            pm_conn.to_geodataframe()
