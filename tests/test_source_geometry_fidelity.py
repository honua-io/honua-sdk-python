"""Regression tests for canonical query metadata and geometry column selection."""

from __future__ import annotations

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient, Query, QueryFeature, Result
from honua_sdk.arrow import arrow_to_polars, result_to_arrow
from honua_sdk.geopandas import arrow_to_geodataframe


def _projected_pages(request: httpx.Request) -> httpx.Response:
    offset = int(request.url.params.get("resultOffset", 0))
    payload = {
        "features": [{"attributes": {"OBJECTID": offset + 1}, "geometry": {"x": 1000000, "y": 150000}}],
        "exceededTransferLimit": offset == 0,
    }
    if offset == 0:
        payload["spatialReference"] = {"wkid": 3857}
    return httpx.Response(200, json=payload)


@pytest.mark.anyio
async def test_source_query_retains_first_page_spatial_reference() -> None:
    transport = httpx.MockTransport(_projected_pages)
    with HonuaClient("https://honua.example", transport=transport) as client:
        sync = client.layer("parks", 0).query(page_size=1)
    async with AsyncHonuaClient("https://honua.example", transport=transport) as async_client:
        result = await async_client.layer("parks", 0).query(page_size=1)
    assert sync == result
    assert len(result.features) == 2
    assert result.raw_legacy is not None
    assert result.raw_legacy.spatial_reference == {"wkid": 3857}
    assert result.raw["spatialReference"] == {"wkid": 3857}


def test_projected_query_converts_with_response_crs() -> None:
    pytest.importorskip("pyarrow")
    pytest.importorskip("geopandas")
    with HonuaClient("https://honua.example", transport=httpx.MockTransport(_projected_pages)) as client:
        result = client.layer("parks", 0).query(page_size=1)
    for frame in (result.to_geodataframe(), arrow_to_geodataframe(result_to_arrow(result))):
        assert frame.crs.to_epsg() == 3857
        assert frame.geometry[0].x == 1000000


@pytest.mark.parametrize("geometry", [None, {"type": "Point", "coordinates": [1, 2]}])
def test_geometry_attribute_survives_conversion(geometry: dict[str, object] | None) -> None:
    pytest.importorskip("pyarrow")
    pytest.importorskip("geopandas")
    props = {"geometry": "notes", "geometry_1": 1}
    result = Result(features=(QueryFeature(id=1, properties=props, geometry=geometry),), query=Query())
    table = result_to_arrow(result)
    assert table.column_names == ["geometry", "geometry_1", "id", "geometry_2"]
    for frame in (result.to_geodataframe(), arrow_to_geodataframe(table)):
        assert frame["geometry"][0] == "notes"
        assert frame["geometry_1"][0] == 1
        assert frame.geometry.name == "geometry_2"
        assert bool(frame.geometry.isna()[0]) == (geometry is None)


def test_null_geometry_column_does_not_shadow_polars_attribute() -> None:
    pytest.importorskip("pyarrow")
    pytest.importorskip("polars")
    result = Result(features=(QueryFeature(id=1, properties={"geometry": "notes"}),), query=Query())
    frame = arrow_to_polars(result_to_arrow(result))
    assert frame["geometry"].to_list() == ["notes"]
    assert frame["geometry_1"].to_list() == [None]
