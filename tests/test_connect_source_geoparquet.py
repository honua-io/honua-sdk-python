"""Tests for GeoParquet readers on sync and async ConnectedSource handles."""

from __future__ import annotations

import io
import json

import httpx
import pytest

from honua_sdk.connect import async_connect_source, connect_source


def _sample_geoparquet_bytes() -> bytes:
    pa = pytest.importorskip("pyarrow")
    pq = pytest.importorskip("pyarrow.parquet")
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
    return buf.getvalue()


def _signed_parquet_transport(parquet_bytes: bytes, seen_urls: list[str]) -> httpx.MockTransport:
    def handler(req: httpx.Request) -> httpx.Response:
        seen_urls.append(str(req.url))
        if req.url.params.get("sig") != "signed":
            return httpx.Response(403, text="forbidden")
        return httpx.Response(200, content=parquet_bytes, headers={"content-type": "application/vnd.apache.parquet"})

    return httpx.MockTransport(handler)


def test_connect_source_geoparquet_sync_and_unsupported_protocol() -> None:
    gpd = pytest.importorskip("geopandas")
    parquet_bytes = _sample_geoparquet_bytes()
    seen_urls: list[str] = []
    url = "https://cdn.example.com/vectors/parcels.parquet?sig=signed"

    with connect_source(url, transport=_signed_parquet_transport(parquet_bytes, seen_urls)) as conn:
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

    assert len(seen_urls) == 2
    assert all("sig=signed" in u for u in seen_urls)

    with connect_source("https://cdn.example.com/tiles/world.pmtiles") as pm_conn:
        with pytest.raises(ValueError, match="does not support"):
            pm_conn.to_arrow()
        with pytest.raises(ValueError, match="does not support"):
            pm_conn.to_geodataframe()


@pytest.mark.anyio
async def test_async_connect_source_geoparquet_to_arrow_and_geodataframe() -> None:
    gpd = pytest.importorskip("geopandas")
    parquet_bytes = _sample_geoparquet_bytes()
    seen_urls: list[str] = []
    url = "https://cdn.example.com/vectors/parcels.parquet?sig=signed"

    async with async_connect_source(url, transport=_signed_parquet_transport(parquet_bytes, seen_urls)) as aconn:
        assert aconn.protocol == "geoparquet"
        async_table = await aconn.to_arrow()
        assert async_table.num_rows == 1
        async_gdf = await aconn.to_geodataframe(crs=3857)
        assert isinstance(async_gdf, gpd.GeoDataFrame)
        assert async_gdf.crs.to_epsg() == 3857

    assert len(seen_urls) == 2
    assert all("sig=signed" in u for u in seen_urls)
