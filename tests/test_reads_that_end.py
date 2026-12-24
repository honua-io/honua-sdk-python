"""Paged reads end or fail, limits are not negative, and a long geometry fits in a request."""

from __future__ import annotations

import inspect
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient, HonuaIncompleteResultError

pytestmark = pytest.mark.anyio


@pytest.fixture(params=[HonuaClient, AsyncHonuaClient])
def client_type(request: pytest.FixtureRequest) -> Any:
    return request.param


async def _finish(outcome: Any) -> Any:
    if hasattr(outcome, "__aiter__"):
        return [item async for item in outcome]
    if inspect.isawaitable(outcome):
        return await outcome
    return list(outcome) if inspect.isgenerator(outcome) else outcome


class _NamesOnly:
    """A layer of ``count`` rows that returns their names and no object ID."""

    def __init__(self, names: list[str]) -> None:
        self.names = names
        self.honours_offset = True
        self.counts = True
        self.requests: list[dict[str, str]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        query = dict(request.url.params)
        self.requests.append(query)
        assert len(self.requests) < 50, "the read does not end"
        if query.get("returnCountOnly") == "true" and self.counts:
            return httpx.Response(200, json={"count": len(self.names)})
        start = int(query.get("resultOffset", 0)) if self.honours_offset else 0
        page = self.names[start : start + int(query.get("resultRecordCount", 1))]
        rows = [{"attributes": {"name": name}} for name in page]
        more = start + len(page) < len(self.names)
        return httpx.Response(200, json={"features": rows, "exceededTransferLimit": more})

    def client(self, client_type: Any) -> Any:
        return client_type("https://gis.example.test", transport=httpx.MockTransport(self))


@pytest.mark.parametrize("counts", [True, False])
@pytest.mark.parametrize("names", [["Pier", "Dock", "Quay"], ["Pier"] * 9])
async def test_a_read_fails_when_the_server_ignores_the_offset(client_type: Any, names: list[str], counts: Any) -> None:
    server = _NamesOnly(names)
    server.honours_offset, server.counts = False, counts
    layer = server.client(client_type).feature_server("harbour")

    with pytest.raises(HonuaIncompleteResultError, match="the previous page again") as caught:
        await _finish(layer.query_all(0, page_size=2, out_fields=["name"], return_geometry=False))

    assert caught.value.resume_offset == 2


async def test_a_shorter_last_page_is_checked_too(client_type: Any) -> None:
    server = _NamesOnly(["Pier", "Dock", "Quay"])
    server.honours_offset = False

    with pytest.raises(HonuaIncompleteResultError, match="the previous page again"):
        await _finish(server.client(client_type).feature_server("harbour").query_all(0, page_size=2, limit=3))


async def test_rows_that_look_alike_are_all_read(client_type: Any) -> None:
    server = _NamesOnly(["Pier"] * 9)

    rows = await _finish(server.client(client_type).feature_server("harbour").query_all(0, page_size=2))

    assert len(rows) == 9
    assert sum("returnCountOnly" in request for request in server.requests) == 1


async def test_a_repeated_page_of_distinct_values_needs_no_count(client_type: Any) -> None:
    server = _NamesOnly(["Pier", "Dock", "Quay"])
    server.honours_offset = False
    layer = server.client(client_type).feature_server("harbour")

    with pytest.raises(HonuaIncompleteResultError):
        await _finish(layer.query_all(0, page_size=2, extra_params={"returnDistinctValues": "true"}))

    assert not any("returnCountOnly" in request for request in server.requests)


@pytest.mark.parametrize("method", ["query", "query_all", "stream", "to_arrow"])
@pytest.mark.parametrize("protocol", ["geoservices-feature-service", "ogc-features", "stac", "odata"])
async def test_a_negative_limit_is_refused(client_type: Any, protocol: str, method: str) -> None:
    if method == "to_arrow":
        pytest.importorskip("pyarrow")
    sent: list[httpx.Request] = []
    locator = {"serviceId": "roads", "layerId": 0, "collectionId": "roads", "entitySet": "roads"}

    def server(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, json={"features": [], "value": []})

    client = client_type("https://gis.example.test", transport=httpx.MockTransport(server))
    source = client.source({"id": "roads", "protocol": protocol, "locator": locator})

    with pytest.raises(ValueError, match="limit must be"):
        await _finish(getattr(source, method)(limit=-1))

    assert not sent


@pytest.mark.parametrize(("vertices", "method"), [(3, "GET"), (2_000, "POST")])
async def test_a_geometry_of_any_length_reaches_the_geometry_server(
    client_type: Any, vertices: int, method: str
) -> None:
    sent: list[httpx.Request] = []

    def server(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, json={"geometries": []})

    line = {"geometryType": "esriGeometryPolyline", "geometries": [{"paths": [[[i, i] for i in range(vertices)]]}]}
    geometry_server = client_type("https://gis.example.test", transport=httpx.MockTransport(server)).geometry_server()
    await _finish(geometry_server.project(line, in_sr=4326, out_sr=3857))
    await _finish(geometry_server.buffer(line, in_sr=4326, distances=[10]))
    await _finish(geometry_server.simplify(line, sr=4326))

    assert [request.method for request in sent] == [method] * 3
    query = sent[0].url.query if method == "GET" else sent[0].content
    assert {"geometries", "inSR", "outSR", "f"} <= parse_qs(query.decode()).keys()
