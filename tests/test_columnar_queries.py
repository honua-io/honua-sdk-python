"""Columnar wire fixtures exercise both generated clients and CRS preservation."""
from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient, HonuaHttpError

pa = pytest.importorskip("pyarrow")
pq = pytest.importorskip("pyarrow.parquet")


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(params=["arrow", "parquet"])
def columnar(request):
    payload = (Path(__file__).parent / "fixtures" / "columnar" / f"points.{request.param}").read_bytes()
    if request.param == "arrow":
        table = pa.ipc.open_stream(pa.BufferReader(payload)).read_all()
    else:
        table = pq.read_table(pa.BufferReader(payload))
    return request.param, payload, table


def transport_for(columnar):
    format_name, payload, _ = columnar

    def handler(request):
        assert request.url.path == "/rest/services/demo/FeatureServer/2/query"
        assert request.url.params["f"] == format_name
        assert request.url.params["where"] == "id > 0"
        assert request.url.params["outFields"] == "id"
        assert request.url.params["outSR"] == "3857"
        assert request.headers["X-Test"] == "columnar"
        return httpx.Response(200, content=payload)
    return httpx.MockTransport(handler)


def test_sync_columnar(columnar):
    format_name, _, expected = columnar
    with HonuaClient("https://example.test", transport=transport_for(columnar)) as client:
        result = getattr(client, f"query_{format_name}")(
            "demo", 2, where="id > 0", out_fields=["id"],
            extra_params={"outSR": 3857, "f": "json"}, extra_headers={"X-Test": "columnar"},
        )
    assert result.equals(expected)


@pytest.mark.anyio
async def test_async_columnar(columnar):
    format_name, _, expected = columnar
    async with AsyncHonuaClient("https://example.test", transport=transport_for(columnar)) as client:
        result = await getattr(client, f"query_{format_name}")(
            "demo", 2, where="id > 0", out_fields=["id"],
            extra_params={"outSR": 3857}, extra_headers={"X-Test": "columnar"},
        )
    assert result.equals(expected)


def test_geodataframe_preserves_crs_and_null_geometry(columnar):
    pytest.importorskip("geopandas")
    from honua_sdk.geopandas import to_geodataframe

    _, _, table = columnar
    frame = to_geodataframe(table)
    assert frame.crs.to_epsg() == 3857
    assert frame.geometry.name == "shape"
    assert frame.geometry.iloc[0].x == 1
    assert frame.geometry.iloc[0].y == 2
    assert frame.geometry.iloc[1] is None
    assert frame["id"].tolist() == [1, 2]


def test_geodataframe_wkb_fallback(columnar, monkeypatch):
    gpd = pytest.importorskip("geopandas")
    from honua_sdk.geopandas import to_geodataframe

    monkeypatch.delattr(gpd.GeoDataFrame, "from_arrow", raising=False)
    frame = to_geodataframe(columnar[2])
    assert frame.crs.to_epsg() == 3857
    assert frame.geometry.iloc[0].x == 1


@pytest.mark.parametrize("method", ["query_arrow", "query_parquet"])
def test_columnar_protocol_error(method):
    transport = httpx.MockTransport(lambda _: httpx.Response(
        200, json={"error": {"code": 400, "message": "Unsupported format"}}))
    with HonuaClient("https://example.test", transport=transport) as client:
        with pytest.raises(HonuaHttpError, match="Unsupported format"):
            getattr(client, method)("demo", 0)

def test_geoarrow_without_crs_stays_unknown(columnar):
    pytest.importorskip("geopandas")
    from honua_sdk.geopandas import to_geodataframe

    table = columnar[2]
    schema = pa.schema([table.schema.field("id"), pa.field("shape", pa.binary(), metadata={
        b"ARROW:extension:name": b"geoarrow.wkb",
        b"ARROW:extension:metadata": b"{}",
    })])
    frame = to_geodataframe(table.cast(schema))
    assert frame.crs is None


@pytest.mark.parametrize("crs_metadata, expected", [({}, "OGC:CRS84"), ({"crs": None}, None)])
def test_geoparquet_crs_defaults(columnar, crs_metadata, expected):
    pytest.importorskip("geopandas")
    from honua_sdk.geopandas import to_geodataframe

    table = columnar[2]
    geo = {"version": "1.1.0", "primary_column": "shape", "columns": {
        "shape": {"encoding": "WKB", "geometry_types": ["Point"], **crs_metadata}}}
    schema = pa.schema([pa.field("id", pa.int64()), pa.field("shape", pa.binary())],
                       metadata={b"geo": json.dumps(geo).encode()})
    frame = to_geodataframe(table.cast(schema))
    assert (None if frame.crs is None else frame.crs.to_string()) == expected


def test_geodataframe_rejects_attributes_only_and_unknown_source():
    pytest.importorskip("geopandas")
    from honua_sdk.geopandas import to_geodataframe

    table = pa.table({"id": [1]})
    with pytest.raises(ValueError, match="geometry metadata"):
        to_geodataframe(table)
    with pytest.raises(ValueError, match="source must"):
        to_geodataframe(table, source="json")


def test_geoparquet_rejects_other_geometry_encoding():
    pytest.importorskip("geopandas")
    from honua_sdk.geopandas import to_geodataframe

    geo = {"primary_column": "shape", "columns": {"shape": {"encoding": "point"}}}
    table = pa.table({"shape": [1]}).replace_schema_metadata({b"geo": json.dumps(geo).encode()})
    with pytest.raises(ValueError, match="WKB geometry encoding"):
        to_geodataframe(table)


def test_columnar_rejects_successful_json_payload():
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json={"features": []}))
    with HonuaClient("https://example.test", transport=transport) as client:
        with pytest.raises(ValueError, match="received JSON"):
            client.query_arrow("demo", 0)
