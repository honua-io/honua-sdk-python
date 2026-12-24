"""Rows without an identity may look the same on two pages."""

from __future__ import annotations

import inspect
from typing import Any

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient, HonuaIncompleteResultError

pytestmark = pytest.mark.anyio

_ROW = {"@odata.id": None, "Status": "Active"}


class _Server:
    def __init__(self, rows: int, *, counts: bool) -> None:
        self.rows, self.counts = rows, counts
        self.requests: list[httpx.QueryParams] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        query = request.url.params
        self.requests.append(query)
        left = self.rows - int(query.get("$skip", 0)) if self.counts else self.rows
        page: dict[str, Any] = {"value": [_ROW] * min(left, int(query["$top"]))}
        if self.counts and query.get("$count") == "true":
            page["@odata.count"] = self.rows
        return httpx.Response(200, json=page)


async def _read(client_type: Any, server: _Server, **options: Any) -> list[Any]:
    client = client_type("https://data.example.test", transport=httpx.MockTransport(server))
    rows = client.odata().features_all(select="Status", page_size=2, **options)
    return await rows if inspect.isawaitable(rows) else rows


@pytest.mark.parametrize("client_type", [HonuaClient, AsyncHonuaClient])
@pytest.mark.parametrize("rows", [2, 5, 6])
async def test_every_look_alike_row_is_read(client_type: Any, rows: int) -> None:
    server = _Server(rows, counts=True)

    assert len(await _read(client_type, server)) == rows
    assert "$count" not in server.requests[0]


@pytest.mark.parametrize("client_type", [HonuaClient, AsyncHonuaClient])
async def test_a_limit_ends_the_read_of_look_alike_rows(client_type: Any) -> None:
    assert len(await _read(client_type, _Server(9, counts=True), limit=5)) == 5


@pytest.mark.parametrize("client_type", [HonuaClient, AsyncHonuaClient])
async def test_a_server_that_repeats_a_page_and_does_not_count_is_still_refused(client_type: Any) -> None:
    with pytest.raises(HonuaIncompleteResultError, match="previous page again"):
        await _read(client_type, _Server(9, counts=False))


class _ServerWithoutOffset(_Server):
    """Counts the rows but answers every request with the first of them."""

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request.url.params)
        rows = [{"@odata.id": None, "Status": f"s{number}"} for number in range(self.rows)]
        page = {"value": rows[: int(request.url.params["$top"])], "@odata.count": self.rows}
        return httpx.Response(200, json=page)


@pytest.mark.parametrize("client_type", [HonuaClient, AsyncHonuaClient])
@pytest.mark.parametrize("rows", [4, 5, 9])
async def test_a_server_that_counts_but_ignores_the_offset_is_refused(client_type: Any, rows: int) -> None:
    with pytest.raises(HonuaIncompleteResultError, match="previous page again"):
        await _read(client_type, _ServerWithoutOffset(rows, counts=True))


_READS = {
    "features": lambda client: client.ogc_features().items_all("c", page_size=2),
    "records": lambda client: client.ogc_records().records_all("c", page_size=2),
    "stac": lambda client: client.stac().items_all("c", page_size=2),
    "odata": lambda client: client.odata().features_all(select="Name", page_size=2),
}


@pytest.mark.parametrize("client_type", [HonuaClient, AsyncHonuaClient])
@pytest.mark.parametrize("protocol", _READS)
async def test_a_server_that_ignores_the_offset_ends_the_read_of_rows_without_an_id(
    client_type: Any, protocol: str
) -> None:
    requests: list[httpx.Request] = []

    def server(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert len(requests) < 9, "the read does not end"
        rows = [{"Name": "a"}, {"Name": "b"}]
        page = {"value": rows} if protocol == "odata" else {"features": rows}
        return httpx.Response(200, json=page)

    client = client_type("https://data.example.test", transport=httpx.MockTransport(server))

    with pytest.raises(HonuaIncompleteResultError, match="previous page again"):
        outcome = _READS[protocol](client)
        if inspect.isawaitable(outcome):
            await outcome


async def test_the_offset_is_checked_once() -> None:
    server = _Server(9, counts=True)

    await _read(HonuaClient, server)

    assert [query["$skip"] for query in server.requests].count("9") == 1
