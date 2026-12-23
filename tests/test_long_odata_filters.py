"""A filter that is too long for a URL travels in the body of an OData batch request."""

from __future__ import annotations

import inspect
import json
from collections.abc import Callable
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient, HonuaHttpError, SourceDescriptor
from honua_sdk.models import SourceLocator

pytestmark = pytest.mark.anyio

LONG_FILTER = "name eq '" + "é" * 900 + "'"
IDS = list(range(100_000, 100_900))
LONGEST_URL = 2_000


class FeatureSet:
    """Answers OData reads by GET, up to the longest URL, and by batch request."""

    def __init__(self, row_ids: list[int], prefix: str = "") -> None:
        self.row_ids, self.prefix = row_ids, prefix
        self.requests: list[httpx.Request] = []
        self.queries: list[dict[str, str]] = []
        self.refusal: tuple[int, dict[str, Any]] | None = None
        self.answer_headers: dict[str, str] = {}
        self.unavailable = 0
        self.refusals_in_a_row: int | None = None

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.unavailable:
            self.unavailable -= 1
            return httpx.Response(503)
        if len(str(request.url)) > LONGEST_URL:
            return httpx.Response(414)
        if request.method == "GET":
            return httpx.Response(200, json=self._page(str(request.url)))
        assert request.url.path == f"{self.prefix}/odata/$batch"
        (part,) = json.loads(request.content)["requests"]
        assert part["method"] == "GET"
        assert not urlsplit(part["url"]).scheme
        status, body = self._next_refusal() or (200, self._page(part["url"]))
        return httpx.Response(200, json={"responses": [{"id": part["id"], "status": status, "headers": self.answer_headers, "body": body}]})

    def _next_refusal(self) -> tuple[int, dict[str, Any]] | None:
        if self.refusals_in_a_row is not None:
            if self.refusals_in_a_row == 0:
                return None
            self.refusals_in_a_row -= 1
        return self.refusal

    def _page(self, url: str) -> dict[str, Any]:
        query = {name: values[0] for name, values in parse_qs(urlsplit(url).query).items()}
        self.queries.append(query)
        chosen = [row_id for row_id in self.row_ids if self._selects(query.get("$filter", ""), row_id)]
        skip, top = int(query.get("$skip", 0)), int(query.get("$top", 100))
        rows = [{"LayerId": 3, "ObjectId": row_id} for row_id in chosen[skip : skip + top]]
        return {"value": rows, "@odata.count": len(chosen)}

    @staticmethod
    def _selects(condition: str, row_id: int) -> bool:
        _, names_ids, ids = condition.partition("ObjectId in (")
        return not names_ids or str(row_id) in ids.rstrip(")").split(",")


async def _with_client(client_type: Any, server: FeatureSet, call: Callable[[Any], Any]) -> Any:
    client = client_type(f"https://maps.example.test{server.prefix}", transport=httpx.MockTransport(server))
    try:
        result = call(client)
        return await result if inspect.isawaitable(result) else result
    finally:
        closed = client.close()
        if inspect.isawaitable(closed):
            await closed


def _source(client: Any) -> Any:
    return client.source(SourceDescriptor(id="3", protocol="odata", locator=SourceLocator(layer_id=3)))


both_clients = pytest.mark.parametrize("client_type", [HonuaClient, AsyncHonuaClient])


@both_clients
@pytest.mark.parametrize("prefix", ["", "/gis"])
async def test_every_page_of_a_long_filter_is_read_by_batch_request(client_type: Any, prefix: str) -> None:
    server = FeatureSet(list(range(1, 251)), prefix)

    rows = await _with_client(client_type, server, lambda client: _source(client).query_all(where=LONG_FILTER))

    assert [row.id for row in rows] == server.row_ids
    assert {request.method for request in server.requests} == {"POST"}
    assert {query["$filter"] for query in server.queries} == {LONG_FILTER}


@both_clients
async def test_a_single_page_with_a_long_filter_is_read_by_batch_request(client_type: Any) -> None:
    server = FeatureSet([1, 2, 3])

    page = await _with_client(
        client_type, server, lambda client: client.odata().features(layer_id=3, filter=LONG_FILTER, top=2)
    )

    assert [row["ObjectId"] for row in page["value"]] == [1, 2]


@both_clients
async def test_a_short_filter_stays_in_the_url(client_type: Any) -> None:
    server = FeatureSet([1])

    await _with_client(client_type, server, lambda client: _source(client).query_all(where="name eq 'Pier'"))

    assert {request.method for request in server.requests} == {"GET"}


@both_clients
async def test_a_refusal_inside_the_batch_is_the_error_of_the_read(client_type: Any) -> None:
    server = FeatureSet([1])
    server.refusal = (400, {"error": {"code": "400", "message": "Unknown field 'name'"}})
    server.answer_headers = {"retry-after": "7"}

    with pytest.raises(HonuaHttpError, match="Unknown field 'name'") as caught:
        await _with_client(client_type, server, lambda client: _source(client).query_all(where=LONG_FILTER))

    assert (caught.value.status_code, caught.value.retry_after) == (400, 7)


@both_clients
async def test_a_batched_read_is_retried_like_any_other_read(
    client_type: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("honua_sdk._retry_core.random.uniform", lambda low, high: 0.0)
    server = FeatureSet([1])
    server.unavailable = 1

    rows = await _with_client(client_type, server, lambda client: _source(client).query_all(where=LONG_FILTER))

    assert [row.id for row in rows] == [1]


@pytest.fixture
def waits(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """The time that the clients wait before each repeated request, without the waiting."""
    seconds: list[float] = []

    async def wait(delay: float) -> None:
        seconds.append(delay)

    monkeypatch.setattr("honua_sdk._retry_core.random.uniform", lambda low, high: 0.0)
    monkeypatch.setattr("honua_sdk._retry.time.sleep", seconds.append)
    monkeypatch.setattr("honua_sdk._async_retry.asyncio.sleep", wait)
    return seconds


@both_clients
@pytest.mark.parametrize("status", [429, 502, 503, 504])
async def test_a_temporary_refusal_inside_the_batch_is_retried(
    client_type: Any, status: int, waits: list[float]
) -> None:
    server = FeatureSet([1])
    server.refusal, server.refusals_in_a_row = (status, {"error": {"message": "busy"}}), 2
    server.answer_headers = {"Retry-After": "2"}

    rows = await _with_client(client_type, server, lambda client: _source(client).query_all(where=LONG_FILTER))

    assert [row.id for row in rows] == [1]
    assert (len(server.requests), waits) == (3, [2.0, 2.0])


@both_clients
async def test_a_lasting_refusal_inside_the_batch_ends_with_its_error(client_type: Any, waits: list[float]) -> None:
    server = FeatureSet([1])
    server.refusal = (503, {"error": {"message": "busy"}})

    with pytest.raises(HonuaHttpError, match="busy") as caught:
        await _with_client(client_type, server, lambda client: _source(client).query_all(where=LONG_FILTER))

    assert (caught.value.status_code, caught.value.retries, len(waits), len(server.requests)) == (503, 3, 3, 4)


@both_clients
@pytest.mark.parametrize("answer", [(500, {}), (400, {}), (503, {"Honua-Retryable": "false"})])
async def test_a_final_refusal_inside_the_batch_is_not_retried(
    client_type: Any, answer: tuple[int, dict[str, str]], waits: list[float]
) -> None:
    status, headers = answer
    server = FeatureSet([1])
    server.refusal, server.answer_headers = (status, {"error": {"message": "no"}}), headers

    with pytest.raises(HonuaHttpError):
        await _with_client(client_type, server, lambda client: _source(client).query_all(where=LONG_FILTER))

    assert (len(server.requests), waits) == (1, [])


@both_clients
@pytest.mark.parametrize("condition", [None, "zone eq 'R1' or zone eq 'R2'"])
async def test_rows_are_selected_by_ids(client_type: Any, condition: str | None) -> None:
    server = FeatureSet([*IDS, 5])

    rows = await _with_client(client_type, server, lambda client: _source(client).query_all(where=condition, ids=IDS))

    assert [row.id for row in rows] == IDS
    if condition:
        assert all(query["$filter"].startswith(f"({condition}) and ObjectId in (") for query in server.queries)


@both_clients
async def test_a_limit_covers_the_whole_selection_of_ids(client_type: Any) -> None:
    server = FeatureSet(IDS)

    result = await _with_client(client_type, server, lambda client: _source(client).query(ids=IDS, limit=300))

    assert [row.id for row in result.features] == IDS[:300]


@both_clients
@pytest.mark.parametrize(
    ("option", "expected"), [("$skip", IDS[700:]), ("$top", IDS[:700]), ("$orderby", IDS), ("$apply", IDS)]
)
async def test_an_option_in_odata_syntax_covers_the_whole_selection_of_ids(
    client_type: Any, option: str, expected: list[int]
) -> None:
    server = FeatureSet(IDS)
    values = {"$skip": "700", "$top": "700", "$orderby": "ObjectId", "$apply": "identity"}

    result = await _with_client(
        client_type, server, lambda client: _source(client).query(ids=IDS, extra_params={option: values[option]})
    )

    assert all(query["$filter"].count(",") == len(IDS) - 1 for query in server.queries)
    assert result.features
    assert [row.id for row in result.features] == expected[: len(result.features)]


@both_clients
async def test_no_ids_select_no_rows_without_a_request(client_type: Any) -> None:
    server = FeatureSet(IDS)

    result = await _with_client(client_type, server, lambda client: _source(client).query(ids=[]))

    assert (result.features, result.total_count, server.requests) == ((), 0, [])


async def test_a_stream_reads_every_selected_row() -> None:
    server = FeatureSet(IDS)

    rows = await _with_client(HonuaClient, server, lambda client: list(_source(client).stream(ids=IDS)))
    assert [row.id for row in rows] == IDS

    async def read(client: Any) -> list[Any]:
        return [row async for row in _source(client).stream(ids=IDS)]

    assert [row.id for row in await _with_client(AsyncHonuaClient, server, read)] == IDS
