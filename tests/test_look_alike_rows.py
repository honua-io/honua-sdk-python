"""Rows without an identity may look the same on two pages."""

from __future__ import annotations

import inspect
from typing import Any

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient, HonuaHttpError, HonuaIncompleteResultError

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


class _ServerWithoutCount(_Server):
    """Has rows with a key of its own, and refuses the option to count them."""

    def __init__(self, rows: int, status: int) -> None:
        super().__init__(rows, counts=False)
        self.status = status

    def __call__(self, request: httpx.Request) -> httpx.Response:
        query = request.url.params
        self.requests.append(query)
        if "$count" in query:
            return httpx.Response(self.status, text="$count is not supported")
        first = int(query["$skip"])
        rows = [{"ProductID": number} for number in range(first, min(self.rows, first + int(query["$top"])))]
        return httpx.Response(200, json={"value": rows})


@pytest.mark.parametrize("client_type", [HonuaClient, AsyncHonuaClient])
@pytest.mark.parametrize("status", [400, 501])
async def test_a_server_that_refuses_to_count_is_read_without_a_count(client_type: Any, status: int) -> None:
    server = _ServerWithoutCount(7, status)

    assert await _read(client_type, server) == [{"ProductID": number} for number in range(7)]
    assert sum("$count" in query for query in server.requests) == 1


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
    client = client_type("https://data.example.test", transport=httpx.MockTransport(_ServerWithoutOffset(rows, counts=True)))
    read = client.odata().iter_features(select="Status", page_size=2)
    received = []

    with pytest.raises(HonuaIncompleteResultError, match="previous page again") as refused:
        if inspect.isasyncgen(read):
            async for row in read:
                received.append(row["Status"])
        else:
            for row in read:
                received.append(row["Status"])

    assert received == ["s0", "s1"]
    assert (refused.value.rows_read, refused.value.resume_offset) == (2, 2)


_READS = {
    "features": lambda client: client.ogc_features().items_all("c", page_size=2),
    "records": lambda client: client.ogc_records().records_all("c", page_size=2),
    "stac": lambda client: client.stac().items_all("c", page_size=2),
    "odata": lambda client: client.odata().features_all(select="Name", page_size=2),
}
_SELF_LINK = [{"rel": "self", "href": "https://data.example.test/"}]


@pytest.mark.parametrize("client_type", [HonuaClient, AsyncHonuaClient])
@pytest.mark.parametrize(
    ("protocol", "links"),
    [*((protocol, []) for protocol in _READS), *((protocol, _SELF_LINK) for protocol in ("records", "stac", "odata"))],
)
async def test_a_server_that_ignores_the_offset_ends_the_read_of_rows_without_an_id(
    client_type: Any, protocol: str, links: list[dict[str, str]]
) -> None:
    requests: list[httpx.Request] = []

    def server(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert len(requests) < 9, "the read does not end"
        rows = [{"Name": "a"}, {"Name": "b"}]
        page = {"value": rows} if protocol == "odata" else {"features": rows}
        return httpx.Response(200, json={**page, "links": links} if links else page)

    client = client_type("https://data.example.test", transport=httpx.MockTransport(server))

    with pytest.raises(HonuaIncompleteResultError, match="previous page again"):
        outcome = _READS[protocol](client)
        if inspect.isawaitable(outcome):
            await outcome


async def test_the_offset_is_checked_once() -> None:
    server = _Server(9, counts=True)

    await _read(HonuaClient, server)

    assert [query["$skip"] for query in server.requests].count("9") == 1


class _LinkingServer:
    """Sends look-alike rows in pages that link to the next one by a token."""

    def __init__(self, protocol: str, rows: int, total: int | None) -> None:
        self.rows_key, self.link_key, self.total_key = (
            ("value", "@odata.nextLink", "@odata.count") if protocol == "odata" else ("features", "", "numberMatched")
        )
        self.rows, self.total = rows, total

    def __call__(self, request: httpx.Request) -> httpx.Response:
        start = int(request.url.params.get("token", 0))
        page: dict[str, Any] = {self.rows_key: [{"Name": "a"}] * min(2, self.rows - start)}
        if self.total is not None:
            page[self.total_key] = self.total
        if start + 2 < self.rows:
            href = str(request.url.copy_set_param("token", start + 2))
            page.update({self.link_key: href} if self.link_key else {"links": [{"rel": "next", "href": href}]})
        return httpx.Response(200, json=page)


@pytest.mark.parametrize("client_type", [HonuaClient, AsyncHonuaClient])
@pytest.mark.parametrize("protocol", _READS)
@pytest.mark.parametrize("server_rows", [(4, None), (5, None), (6, None), (4, 4), (5, 5), (6, 6)])
async def test_the_last_linked_page_may_look_like_the_one_before(
    client_type: Any, protocol: str, server_rows: tuple[int, int | None]
) -> None:
    rows, total = server_rows
    server = _LinkingServer(protocol, rows, total)
    client = client_type("https://data.example.test", transport=httpx.MockTransport(server))

    outcome = _READS[protocol](client)

    assert len(await outcome if inspect.isawaitable(outcome) else outcome) == rows


@pytest.mark.parametrize("client_type", [HonuaClient, AsyncHonuaClient])
async def test_links_that_never_end_stop_at_the_match_count(client_type: Any) -> None:
    requests: list[httpx.Request] = []

    def server(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert len(requests) < 9, "the read does not end"
        link = {"rel": "next", "href": f"?limit=2&offset={2 * len(requests)}"}
        return httpx.Response(200, json={"features": [{"Name": "a"}] * 2, "numberMatched": 5, "links": [link]})

    client = client_type("https://data.example.test", transport=httpx.MockTransport(server))

    with pytest.raises(HonuaIncompleteResultError, match="previous page again"):
        outcome = _READS["features"](client)
        if inspect.isawaitable(outcome):
            await outcome


@pytest.mark.parametrize("client_type", [HonuaClient, AsyncHonuaClient])
async def test_look_alike_features_are_counted_from_the_first_row(client_type: Any) -> None:
    def server(request: httpx.Request) -> httpx.Response:
        query = httpx.QueryParams(request.content.decode()) if request.method == "POST" else request.url.params
        left = max(0, 9 - int(query.get("resultOffset", 0)))
        if query.get("returnCountOnly") == "true":
            return httpx.Response(200, json={"count": left})
        rows = [{"attributes": {"Status": "Active"}}] * min(left, int(query["resultRecordCount"]))
        more = left > len(rows)
        return httpx.Response(200, json={"features": rows, "exceededTransferLimit": more})

    client = client_type("https://data.example.test", transport=httpx.MockTransport(server))
    features = client.feature_server("roads")

    outcome = features.query_all(0, page_size=2, extra_params={"resultOffset": 3})

    assert len(await outcome if inspect.isawaitable(outcome) else outcome) == 6


@pytest.mark.parametrize("client_type", [HonuaClient, AsyncHonuaClient])
@pytest.mark.parametrize("protocol", [*_READS, "geoservices"])
@pytest.mark.parametrize("status", [400, 503])
async def test_a_server_with_a_highest_offset_still_answers_a_limited_read(
    client_type: Any, protocol: str, status: int
) -> None:
    def server(request: httpx.Request) -> httpx.Response:
        query = request.url.params
        offset = int(query.get("offset") or query.get("$skip") or query.get("resultOffset") or 0)
        if query.get("returnCountOnly") == "true":
            return httpx.Response(200, json={"count": 20})
        if offset > 10:
            return httpx.Response(status, json={"error": {"code": status, "message": "The offset is too high."}})
        page = {
            "odata": {"value": [{"Name": "a"}] * 2, "@odata.count": 20},
            "geoservices": {"features": [{"attributes": {"Name": "a"}}] * 2, "exceededTransferLimit": True},
        }
        return httpx.Response(200, json=page.get(protocol, {"features": [{"Name": "a"}] * 2, "numberMatched": 20}))

    client = client_type("https://data.example.test", transport=httpx.MockTransport(server), max_retries=0)
    reads = {
        "features": lambda: client.ogc_features().items_all("c", page_size=2, limit=6),
        "records": lambda: client.ogc_records().records_all("c", page_size=2, limit=6),
        "stac": lambda: client.stac().items_all("c", page_size=2, limit=6),
        "odata": lambda: client.odata().features_all(select="Name", page_size=2, limit=6),
        "geoservices": lambda: client.feature_server("s").query_all(0, page_size=2, limit=6),
    }

    async def read() -> list[Any]:
        rows = reads[protocol]()
        return await rows if inspect.isawaitable(rows) else rows

    if status == 400:
        assert len(await read()) == 6
    else:
        with pytest.raises(HonuaHttpError):
            await read()


@pytest.mark.parametrize("client_type", [HonuaClient, AsyncHonuaClient])
async def test_the_place_to_resume_counts_from_the_first_row_of_the_layer(client_type: Any) -> None:
    page = {"features": [{"attributes": {"Name": "a"}}] * 2, "exceededTransferLimit": True}
    client = client_type("https://data.example.test", transport=httpx.MockTransport(lambda _: httpx.Response(200, json=page)))

    with pytest.raises(HonuaIncompleteResultError) as caught:
        rows = client.feature_server("s").query_all(0, page_size=2, extra_params={"resultOffset": 100})
        await rows if inspect.isawaitable(rows) else rows

    assert (caught.value.rows_read, caught.value.resume_offset) == (2, 102)
