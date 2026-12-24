"""OGC styles, records, STAC and process calls report what the server really answered."""

from __future__ import annotations

import inspect
import json
from typing import Any

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient, HonuaHttpError
from honua_sdk.protocols.ogc_styles import AsyncOgcStylesClient, OgcStylesClient

pytestmark = pytest.mark.anyio

_FAILURES = [
    {"json": {"success": False, "message": "Style is in use"}},
    {"json": {"error": {"code": 498, "message": "Invalid token"}}},
    {"html": "<!DOCTYPE html><html><body>Sign in</body></html>"},
]


@pytest.fixture(params=[HonuaClient, AsyncHonuaClient])
def client_type(request: pytest.FixtureRequest) -> Any:
    return request.param


async def _finish(outcome: Any) -> Any:
    return await outcome if inspect.isawaitable(outcome) else outcome


def _client(client_type: Any, handler: Any) -> Any:
    return client_type("https://gis.example.test", transport=httpx.MockTransport(handler))


def _styles(client: Any) -> Any:
    return OgcStylesClient(client) if isinstance(client, HonuaClient) else AsyncOgcStylesClient(client)


@pytest.mark.parametrize("answer", _FAILURES)
@pytest.mark.parametrize(
    "call",
    [
        lambda styles: styles.create_style({"version": 8}),
        lambda styles: styles.update_style("roads", {"version": 8}),
        lambda styles: styles.delete_style("roads"),
        lambda styles: styles.get_stylesheet("roads"),
        lambda styles: styles.list_styles(),
    ],
)
async def test_a_failure_inside_a_success_status_is_raised(client_type: Any, call: Any, answer: Any) -> None:
    client = _client(client_type, lambda _: httpx.Response(200, **answer))

    with pytest.raises(HonuaHttpError):
        await _finish(call(_styles(client)))


async def test_a_list_of_styles_must_hold_styles(client_type: Any) -> None:
    client = _client(client_type, lambda _: httpx.Response(200, json={"title": "Something else"}))

    with pytest.raises(HonuaHttpError, match="styles"):
        await _finish(_styles(client).list_styles())


class _Items:
    def __init__(self, count: int) -> None:
        self.count = count
        self.sizes: list[int] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        query = json.loads(request.content) if request.method == "POST" else dict(request.url.params)
        size, offset = int(query["limit"]), int(query.get("offset") or 0)
        self.sizes.append(size)
        ids = range(offset, min(offset + size, self.count))
        rows = [{"type": "Feature", "id": str(item), "geometry": None, "properties": {}} for item in ids]
        return httpx.Response(200, json={"features": rows, "records": rows, "numberMatched": self.count})


@pytest.mark.parametrize(
    "read",
    [
        lambda client: client.stac().search_items(params={"limit": 5}),
        lambda client: client.stac().search_items(json_body={"limit": 5}),
        lambda client: client.stac().items_all("scenes", extra_params={"limit": 5}),
        lambda client: client.ogc_records().records_all("catalog", extra_params={"limit": 5}),
        lambda client: client.ogc_features().collection("roads").items_all(extra_params={"limit": 5}),
    ],
)
async def test_a_limit_among_the_query_parameters_is_the_page_size(client_type: Any, read: Any) -> None:
    server = _Items(12)

    rows = await _finish(read(_client(client_type, server)))

    assert len(rows) == 12
    assert set(server.sizes) == {5}


async def test_the_page_size_argument_goes_before_the_query(client_type: Any) -> None:
    server = _Items(12)

    await _finish(_client(client_type, server).stac().search_items(params={"limit": 5}, page_size=6))

    assert set(server.sizes) == {6}


async def test_a_job_result_that_is_not_json_can_be_read(client_type: Any) -> None:
    client = _client(client_type, lambda _: httpx.Response(200, text="a,b\n1,2\n", headers={"Content-Type": "text/csv"}))

    assert await _finish(client.ogc_processes().job_result_bytes("7")) == b"a,b\n1,2\n"
    executed = client.ogc_processes().execute_bytes("geometry.length", {"inputs": {"wkb": "AQ==", "srid": 4326}})
    assert await _finish(executed) == b"a,b\n1,2\n"


@pytest.mark.parametrize(
    "read",
    [
        lambda client: client.ogc_processes().processes(),
        lambda client: client.ogc_processes().jobs(),
        lambda client: client.ogc_tiles().tile_matrix_sets(),
    ],
)
async def test_a_list_must_be_in_the_answer(client_type: Any, read: Any) -> None:
    client = _client(client_type, lambda _: httpx.Response(200, json={"title": "Something else"}))

    with pytest.raises(HonuaHttpError):
        await _finish(read(client))
