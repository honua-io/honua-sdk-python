"""An empty date in a data frame is written as null."""

from __future__ import annotations

import inspect
import json
from datetime import date
from typing import Any

import httpx
import pytest

pd = pytest.importorskip("pandas")
gpd = pytest.importorskip("geopandas")
shapely_geometry = pytest.importorskip("shapely.geometry")

from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk.geopandas import geodataframe_to_features, geodataframe_to_geojson

pytestmark = pytest.mark.anyio

_EMPTY_DATES = {
    "timestamp": pd.Series(pd.to_datetime(["2026-01-02", None])),
    "timestamp with zone": pd.Series(pd.to_datetime(["2026-01-02", None], utc=True)),
    "object": pd.Series([date(2026, 1, 2), pd.NaT], dtype=object),
    "period": pd.Series(pd.PeriodIndex(["2026-01-02", None], freq="D")).dt.to_timestamp(),
}


def _frame(column: str) -> Any:
    points = [shapely_geometry.Point(1, 2), shapely_geometry.Point(3, 4)]
    return gpd.GeoDataFrame({"inspected": _EMPTY_DATES[column]}, geometry=points, crs="EPSG:4326")


@pytest.mark.parametrize("column", _EMPTY_DATES)
def test_conversions_write_null_for_an_empty_date(column: str) -> None:
    attributes = [feature["attributes"] for feature in geodataframe_to_features(_frame(column))]
    properties = [feature["properties"] for feature in geodataframe_to_geojson(_frame(column))["features"]]

    for first, second in (attributes, properties):
        assert first["inspected"].startswith("2026-01-02")
        assert second["inspected"] is None


@pytest.mark.parametrize("client_type", [HonuaClient, AsyncHonuaClient])
@pytest.mark.parametrize("operation", ["adds", "updates"])
async def test_edits_send_null_for_an_empty_date(client_type: Any, operation: str) -> None:
    requests: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"addResults": [], "updateResults": []})

    client = client_type("https://honua.test", transport=httpx.MockTransport(answer))
    frame = _frame("timestamp").assign(OBJECTID=[1, 2])
    outcome = client.layer("parcels", 0).apply_edits(**{operation: frame})
    if inspect.isawaitable(outcome):
        await outcome

    first, second = json.loads(requests[-1].content)[operation]
    assert first["attributes"]["inspected"].startswith("2026-01-02")
    assert second["attributes"]["inspected"] is None
