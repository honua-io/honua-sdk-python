"""Tests for OGC API Features /h3 and GeoServices FeatureServer queryH3."""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk import HonuaResponseError
from honua_sdk.protocols import (
    H3_MAX_K_RING_DISTANCE,
    H3_MAX_RESOLUTION,
    H3_MIN_RESOLUTION,
    H3AggregationResult,
    H3Cell,
    H3QueryOptions,
    H3StatisticDefinition,
)
from honua_sdk.protocols._h3 import build_featureserver_h3_params, build_ogc_h3_params, validate_h3_resolution


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


OGC_H3_PAYLOAD: dict[str, Any] = {
    "type": "FeatureCollection",
    "numberReturned": 2,
    "features": [
        {
            "type": "Feature",
            "geometry": {"type": "Polygon", "coordinates": [[[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 0.0]]]},
            "properties": {"cellIndex": "85283473fffffff", "count": 12, "avg_value": 4.5},
        },
        {
            "type": "Feature",
            "geometry": None,
            "properties": {"h3_index": "85283477fffffff", "feature_count": 3.0},
        },
    ],
}

FS_H3_PAYLOAD: dict[str, Any] = {
    "features": [
        {
            "attributes": {"cellIndex": "85283473fffffff", "count": 7, "total_pop": 420.0},
            "geometry": {
                "rings": [[[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 0.0]]],
                "spatialReference": {"wkid": 4326},
            },
        }
    ],
    "exceededTransferLimit": True,
}


def test_h3_validation_and_param_builders() -> None:
    assert validate_h3_resolution(H3_MIN_RESOLUTION) == 0
    assert validate_h3_resolution(H3_MAX_RESOLUTION) == 15
    with pytest.raises(ValueError, match="integer"):
        validate_h3_resolution(True)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="between 0 and 15"):
        validate_h3_resolution(-1)
    with pytest.raises(ValueError, match="between 0 and 15"):
        validate_h3_resolution(16)

    with pytest.raises(ValueError, match="non-negative integer"):
        H3QueryOptions(k_ring_distance=True)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="between 0 and 20"):
        H3QueryOptions(k_ring_distance=-1)
    with pytest.raises(ValueError, match=f"between 0 and {H3_MAX_K_RING_DISTANCE}"):
        H3QueryOptions(k_ring_distance=21)
    with pytest.raises(ValueError, match="GET.*POST"):
        H3QueryOptions(method="PUT")  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="statistic_type"):
        H3StatisticDefinition("median", "pop", "med_pop")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="on_statistic_field"):
        H3StatisticDefinition("sum", "  ", "sum_pop")
    with pytest.raises(ValueError, match="out_statistic_field_name"):
        H3StatisticDefinition("sum", "pop", "")

    assert build_ogc_h3_params(6, extra_params={"token": "abc"}) == {"resolution": 6, "token": "abc"}
    stat = H3StatisticDefinition("sum", " pop ", " total_pop ")
    params = build_featureserver_h3_params(
        5,
        H3QueryOptions(where="status = 'open'", k_ring_distance=2, out_statistics=(stat,)),
    )
    assert params["resolution"] == 5
    assert params["where"] == "status = 'open'"
    assert params["kRingDistance"] == 2
    assert json.loads(params["outStatistics"]) == [
        {"statisticType": "sum", "onStatisticField": "pop", "outStatisticFieldName": "total_pop"}
    ]


def test_h3_result_parsing_edge_cases() -> None:
    with pytest.raises(HonuaResponseError, match="no `features` list"):
        H3AggregationResult.from_ogc_response({"features": "not-a-list"}, resolution=4)
    empty = H3AggregationResult.from_ogc_response({"features": []}, resolution=4)
    assert empty.cells == ()
    assert empty.number_returned == 0

    missing_keys = H3AggregationResult.from_featureserver_response(
        {"features": [{"attributes": {"count": 2.5}, "geometry": "bad"}, "ignored"]},
        resolution=4,
    )
    assert missing_keys.cells == (H3Cell(cell_index="", count=None, geometry=None, properties={"count": 2.5}),)
    assert missing_keys.exceeded_transfer_limit is False


def test_ogc_features_h3_sync_and_collection_wrapper() -> None:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        assert request.method == "GET"
        assert request.url.path == "/ogc/features/collections/incidents/h3"
        assert request.url.params["resolution"] == "5"
        return httpx.Response(200, json=OGC_H3_PAYLOAD)

    with HonuaClient("http://example.test", transport=httpx.MockTransport(handler)) as client:
        res1 = client.ogc_features().h3("incidents", 5)
        res2 = client.ogc_features().collection("incidents").h3(5)

    assert len(captured) == 2
    for res in (res1, res2):
        assert res.resolution == 5
        assert res.number_returned == 2
        assert len(res.cells) == 2
        assert res.cells[0].cell_index == "85283473fffffff"
        assert res.cells[0].count == 12
        assert res.cells[0].geometry is not None and res.cells[0].geometry["type"] == "Polygon"
        assert res.cells[1].cell_index == "85283477fffffff"
        assert res.cells[1].count == 3


@pytest.mark.anyio
async def test_ogc_features_h3_async_and_collection_wrapper() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/ogc/features/collections/parcels/h3"
        assert request.url.params["resolution"] == "7"
        return httpx.Response(200, json=OGC_H3_PAYLOAD)

    async with AsyncHonuaClient("http://example.test", transport=httpx.MockTransport(handler)) as client:
        res1 = await client.ogc_features().h3("parcels", 7)
        res2 = await client.ogc_features().collection("parcels").h3(7)

    assert res1.resolution == 7
    assert res2.cells[0].cell_index == "85283473fffffff"


def test_featureserver_query_h3_sync_get_and_post() -> None:
    seen: list[tuple[str, str, dict[str, Any]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            seen.append((request.method, request.url.path, dict(request.url.params)))
        else:
            body = {k: v[0] for k, v in parse_qs(request.content.decode("utf-8")).items()}
            seen.append((request.method, request.url.path, body))
        return httpx.Response(200, json=FS_H3_PAYLOAD)

    with HonuaClient("http://example.test", transport=httpx.MockTransport(handler)) as client:
        fs = client.feature_server("parcels")
        res_get = fs.query_h3(0, 6)
        res_post = fs.query_h3(
            0,
            6,
            H3QueryOptions(
                where="pop > 0",
                k_ring_distance=1,
                out_statistics=(H3StatisticDefinition("sum", "pop", "total_pop"),),
                method="POST",
            ),
        )

    assert seen[0][0] == "GET"
    assert seen[0][1] == "/rest/services/parcels/FeatureServer/0/queryH3"
    assert seen[0][2] == {"f": "json", "resolution": "6"}
    assert seen[1][0] == "POST"
    assert seen[1][2]["where"] == "pop > 0"
    assert seen[1][2]["kRingDistance"] == "1"
    assert json.loads(seen[1][2]["outStatistics"])[0]["outStatisticFieldName"] == "total_pop"
    assert res_get.exceeded_transfer_limit is True
    assert res_post.cells[0].cell_index == "85283473fffffff"
    assert res_post.cells[0].count == 7
    assert res_post.cells[0].properties["total_pop"] == 420.0
    assert res_post.cells[0].geometry is not None and "rings" in res_post.cells[0].geometry


@pytest.mark.anyio
async def test_featureserver_query_h3_async_get_and_post() -> None:
    methods: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        methods.append(request.method)
        assert request.url.path == "/rest/services/parcels/FeatureServer/2/queryH3"
        return httpx.Response(200, json=FS_H3_PAYLOAD)

    async with AsyncHonuaClient("http://example.test", transport=httpx.MockTransport(handler)) as client:
        fs = client.feature_server("parcels")
        res_get = await fs.query_h3(2, 4)
        res_post = await fs.query_h3(2, 4, H3QueryOptions(method="POST", k_ring_distance=3))

    assert methods == ["GET", "POST"]
    assert res_get.resolution == 4
    assert res_post.cells[0].cell_index == "85283473fffffff"


@pytest.mark.parametrize(
    "signal",
    [
        {"truncated": True},
        {"numberMatched": 5},
        {"links": [{"rel": "next", "href": "https://example.test/next"}]},
    ],
)
def test_an_ogc_response_that_lacks_cells_says_so(signal: dict[str, Any]) -> None:
    assert _ogc_result(signal).exceeded_transfer_limit is True


@pytest.mark.parametrize("signal", [{"numberMatched": 1}, {}])
def test_an_ogc_response_with_every_cell_is_complete(signal: dict[str, Any]) -> None:
    assert _ogc_result(signal).exceeded_transfer_limit is False


def _ogc_result(signal: dict[str, Any]) -> H3AggregationResult:
    feature = {"type": "Feature", "geometry": None, "properties": {"h3Index": "8a1", "count": 3}}
    payload = {"type": "FeatureCollection", "numberReturned": 1, "features": [feature], **signal}
    return H3AggregationResult.from_ogc_response(payload, resolution=5)
