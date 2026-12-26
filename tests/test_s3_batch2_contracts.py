"""Contract tests for OGC API EDR and SensorThings clients (PY-134)."""

from __future__ import annotations

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk.protocols.edr import AsyncEdrClient, EdrClient, coverage_to_rows
from honua_sdk.protocols.sensorthings import AsyncSensorThingsClient, SensorThingsClient

COVJSON_SERIES = {
    "type": "Coverage",
    "domain": {"axes": {"t": {"values": ["2026-01-01T00:00:00Z", "2026-01-01T01:00:00Z"]}}},
    "parameters": {"temp": {"unit": {"symbol": "C"}}},
    "ranges": {"temp": {"axisNames": ["t"], "shape": [2], "values": [24.5, 25.1]}},
}


def test_edr_client_position_cube_and_204() -> None:
    seen: list[tuple[str, dict[str, str]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.path, dict(request.url.params)))
        if request.url.path.endswith("/position"):
            if request.url.params.get("datetime") == "2099-01-01":
                return httpx.Response(204)
            return httpx.Response(200, json=COVJSON_SERIES)
        if request.url.path.endswith("/cube"):
            return httpx.Response(200, json=COVJSON_SERIES)
        return httpx.Response(200, json={"collections": []})

    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(handler)) as client:
        edr = EdrClient(client)
        assert edr.collections() == {"collections": []}
        series = edr.position("weather", (-156.5, 20.8), parameter_name="temp", datetime="2026-01-01")
        assert series is not None
        assert coverage_to_rows(series) == [
            {"time": "2026-01-01T00:00:00Z", "temp": 24.5, "temp_unit": "C"},
            {"time": "2026-01-01T01:00:00Z", "temp": 25.1, "temp_unit": "C"},
        ]
        assert edr.position("weather", "POINT(-156.5 20.8)", datetime="2099-01-01") is None
        cube = edr.cube("weather", (-156.7, 20.5, -155.9, 21.1), resolution_x=4)
        assert cube is not None
        assert seen[1][0] == "/edr/collections/weather/position"
        assert seen[1][1]["coords"] == "POINT(-156.5 20.8)"
        assert seen[3][1]["resolution-x"] == "4"


@pytest.mark.anyio
async def test_edr_async_client() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=COVJSON_SERIES)

    async with AsyncHonuaClient("https://demo.honua.io", transport=httpx.MockTransport(handler)) as client:
        edr = AsyncEdrClient(client)
        res = await edr.position("weather", (-156.5, 20.8))
        assert res is not None and res["type"] == "Coverage"


def test_sensorthings_client_pagination_and_origin_guard() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("$skip") == "2":
            return httpx.Response(200, json={"value": [{"@iot.id": 3, "result": 22.0}]})
        if "cross-origin" in str(request.url):
            return httpx.Response(200, json={"value": [], "@iot.nextLink": "https://evil.example/sta/v1.1/Obs"})
        if request.method == "POST":
            return httpx.Response(201, json={"@iot.id": 99})
        return httpx.Response(
            200,
            json={
                "value": [{"@iot.id": 1, "result": 20.0}, {"@iot.id": 2, "result": 21.0}],
                "@iot.nextLink": "https://demo.honua.io/sta/v1.1/Datastreams(7)/Observations?$skip=2",
            },
        )

    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(handler)) as client:
        sta = SensorThingsClient(client)
        obs = list(sta.iter_datastream_observations(7))
        assert [o["@iot.id"] for o in obs] == [1, 2, 3]
        assert sta.create_datastream_observation(7, {"result": 23.0}) == {"@iot.id": 99}
        with pytest.raises(ValueError, match="crossed origin boundary"):
            list(sta.iter_collection("/sta/v1.1/cross-origin"))


@pytest.mark.anyio
async def test_sensorthings_async_pagination() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("$skip") == "1":
            return httpx.Response(200, json={"value": [{"@iot.id": 2}]})
        return httpx.Response(
            200,
            json={
                "value": [{"@iot.id": 1}],
                "@iot.nextLink": "/sta/v1.1/Datastreams(3)/Observations?$skip=1",
            },
        )

    async with AsyncHonuaClient("https://demo.honua.io", transport=httpx.MockTransport(handler)) as client:
        sta = AsyncSensorThingsClient(client)
        items = [item async for item in sta.iter_datastream_observations(3)]
        assert [item["@iot.id"] for item in items] == [1, 2]


def test_edr_typed_http_errors_and_sensorthings_path_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    import sys

    from honua_sdk.errors import HonuaAuthError
    from honua_sdk.protocols.edr import coverage_to_xarray

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"detail": "unauthorized"})

    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(handler)) as client:
        edr = EdrClient(client)
        with pytest.raises(HonuaAuthError):
            edr.position("weather", (-156.5, 20.8))

        sta = SensorThingsClient(client)
        for bad in ("../secret", "Things/1", "Things?x=1", "Things#frag", ".."):
            with pytest.raises(ValueError, match="Invalid SensorThings entity"):
                sta.collection(bad)
            with pytest.raises(ValueError, match="Invalid SensorThings entity"):
                sta.entity("Things", bad)

    monkeypatch.setitem(sys.modules, "xarray", None)
    with pytest.raises(ImportError, match='honua-sdk\\[raster\\]'):
        coverage_to_xarray(COVJSON_SERIES)
