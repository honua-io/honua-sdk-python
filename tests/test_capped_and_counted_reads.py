"""A capped read says that rows remain, a count returns no rows, and a page size never limits what can be read."""

from __future__ import annotations

import inspect
from collections.abc import AsyncIterator, Callable, Iterator
from typing import Any

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaCapabilityNotSupportedError, HonuaClient, Query, SourceDescriptor
from honua_sdk.errors import HonuaGrpcError
from honua_sdk.grpc import Feature, FeaturePage, QueryFeaturesResponse
from honua_sdk.models import SourceLocator
from honua_sdk.protocols._replica_grpc_codec import encode_download_replica_page_request
from honua_sdk.protocols.replica_sync import ReplicaPageRequest

pytestmark = pytest.mark.anyio

LAYER_ROWS = 25
SERVER_PAGE_SIZE = 10
COUNT = Query(aggregation={"return_count_only": True})
DESCRIPTORS = {
    "odata": SourceDescriptor(id="7", protocol="odata", locator=SourceLocator(layer_id=7)),
    "ogc-features": SourceDescriptor(id="7", protocol="ogc-features", locator=SourceLocator(collection_id="7")),
}


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _window(first: int, asked: int) -> range:
    return range(first, min(first + min(asked, SERVER_PAGE_SIZE), LAYER_ROWS))


def _layer(request: httpx.Request) -> httpx.Response:
    """A layer that caps every page, states an OData total on request only and links no OData page."""
    params = request.url.params
    if request.url.path.startswith("/odata"):
        rows = _window(int(params.get("$skip", 0)), int(params.get("$top", SERVER_PAGE_SIZE)))
        total = {"@odata.count": LAYER_ROWS} if params.get("$count") == "true" else {}
        return httpx.Response(200, json={**total, "value": [{"ObjectId": row} for row in rows]})
    rows = _window(int(params.get("offset", 0)), int(params.get("limit", SERVER_PAGE_SIZE)))
    features = [{"type": "Feature", "id": row, "properties": {}, "geometry": None} for row in rows]
    links = [{"rel": "next", "href": f"?offset={rows.stop}"}] if rows.stop < LAYER_ROWS else []
    return httpx.Response(200, json={"features": features, "links": links, "numberMatched": LAYER_ROWS})


async def _query(respond: Callable[[httpx.Request], httpx.Response], protocol: str, **options: Any) -> list[Any]:
    """The result of the synchronous client and then of the asynchronous one."""
    transport = httpx.MockTransport(respond)
    with HonuaClient("http://example.test", transport=transport) as client:
        results = [client.source(DESCRIPTORS[protocol]).query(**options)]
    async with AsyncHonuaClient("http://example.test", transport=transport) as async_client:
        return [*results, await async_client.source(DESCRIPTORS[protocol]).query(**options)]


@pytest.mark.parametrize("protocol", DESCRIPTORS)
@pytest.mark.parametrize(
    ("window", "expected"),
    [({"limit": 5}, (5, True)), ({"limit": 15}, (15, True)), ({"limit": 5, "offset": 20}, (5, False)), ({"limit": 25}, (25, False))],
)
async def test_a_read_that_stops_at_the_limit_says_whether_rows_remain(
    protocol: str, window: dict[str, int], expected: tuple[int, bool]
) -> None:
    for result in await _query(_layer, protocol, **window):
        assert (len(result.features), result.exceeded_transfer_limit) == expected


@pytest.mark.parametrize("protocol", DESCRIPTORS)
async def test_rows_that_the_server_sent_past_the_limit_are_reported(protocol: str) -> None:
    page = {
        "value": [{"ObjectId": row} for row in range(LAYER_ROWS)],
        "features": [{"type": "Feature", "id": row, "properties": {}, "geometry": None} for row in range(LAYER_ROWS)],
    }
    for result in await _query(lambda _: httpx.Response(200, json=page), protocol, limit=15):
        assert (len(result.features), result.exceeded_transfer_limit) == (15, True)


async def test_a_total_stated_on_the_first_linked_page_holds_for_the_read() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        first = int(request.url.params.get("$skiptoken", 0))
        rows = _window(first, int(request.url.params["$top"]))
        still_asked = int(request.url.params["$top"]) - len(rows)
        page: dict[str, Any] = {"value": [{"ObjectId": row} for row in rows]}
        if first == 0:
            page["@odata.count"] = LAYER_ROWS
        if still_asked:
            page["@odata.nextLink"] = f"{request.url.path}?$skiptoken={rows.stop}&$top={still_asked}"
        return httpx.Response(200, json=page)

    for result in await _query(respond, "odata", limit=15):
        assert (len(result.features), result.total_count, result.exceeded_transfer_limit) == (15, LAYER_ROWS, True)


@pytest.mark.parametrize("protocol", DESCRIPTORS)
async def test_a_count_is_the_server_total_and_reads_one_row(protocol: str) -> None:
    requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return _layer(request)

    for result in await _query(respond, protocol, query=COUNT):
        assert (result.total_count, result.features, result.exceeded_transfer_limit) == (LAYER_ROWS, (), False)
    assert [request.url.params.get("$top") or request.url.params.get("limit") for request in requests] == ["1", "1"]


@pytest.mark.parametrize("protocol", DESCRIPTORS)
async def test_a_count_without_a_server_total_is_refused(protocol: str) -> None:
    with pytest.raises(HonuaCapabilityNotSupportedError, match="stated no total"):
        await _query(lambda _: httpx.Response(200, json={"value": [], "features": []}), protocol, query=COUNT)


class _CappedGrpcLayer:
    """Refuses a page size over the maximum, as the server does, and picks its own when none is asked for."""

    def __init__(self) -> None:
        self.page_sizes: list[int] = []

    def __enter__(self) -> _CappedGrpcLayer:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def query_features(self, request: Any) -> QueryFeaturesResponse:
        return self._page(request)

    def _page(self, request: Any) -> QueryFeaturesResponse:
        self.page_sizes.append(request.limit)
        if request.where == "broken":
            raise HonuaGrpcError("INVALID_ARGUMENT", "where cannot be parsed.")
        if request.limit > SERVER_PAGE_SIZE:
            raise HonuaGrpcError("INVALID_ARGUMENT", f"resultRecordCount cannot exceed {SERVER_PAGE_SIZE}.")
        rows = _window(request.offset, request.limit or SERVER_PAGE_SIZE)
        return QueryFeaturesResponse(
            features=tuple(Feature(id=row + 1, attributes={}) for row in rows),
            exceeded_transfer_limit=rows.stop < LAYER_ROWS,
        )

    def query_features_stream(self, request: Any) -> Iterator[FeaturePage]:
        first = self._page(request)
        yield FeaturePage(features=first.features, is_last_page=bool(request.limit))
        if not request.limit:
            rest = range(request.offset + len(first.features), LAYER_ROWS)
            yield FeaturePage(features=tuple(Feature(id=row + 1, attributes={}) for row in rest), is_last_page=True)


class _AsyncCappedGrpcLayer(_CappedGrpcLayer):
    async def __aenter__(self) -> _AsyncCappedGrpcLayer:
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    async def query_features(self, request: Any) -> QueryFeaturesResponse:  # type: ignore[override]
        return self._page(request)

    async def query_features_stream(self, request: Any) -> AsyncIterator[FeaturePage]:  # type: ignore[override]
        for page in super().query_features_stream(request):
            yield page


@pytest.fixture(params=[_CappedGrpcLayer, _AsyncCappedGrpcLayer])
def layer(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> _CappedGrpcLayer:
    opened: _CappedGrpcLayer = request.param()
    for client_type in (HonuaClient, AsyncHonuaClient):
        monkeypatch.setattr(client_type, "grpc", lambda *_, **__: opened)
    return opened


async def _query_grpc(layer: _CappedGrpcLayer, **options: Any) -> Any:
    client_type = AsyncHonuaClient if isinstance(layer, _AsyncCappedGrpcLayer) else HonuaClient
    client = client_type("http://example.test")
    result = client.layer("parcels", 0, protocol="grpc").query(**options)
    return await result if inspect.isawaitable(result) else result


@pytest.mark.parametrize(
    ("window", "row_count"), [({"page_size": 1000}, 25), ({"limit": 15}, 15), ({"page_size": 20_000, "limit": 12}, 12)]
)
async def test_a_grpc_page_size_over_the_server_maximum_reads_every_row(
    layer: _CappedGrpcLayer, window: dict[str, int], row_count: int
) -> None:
    result = await _query_grpc(layer, **window)
    assert [feature.id for feature in result.features] == list(range(1, row_count + 1))
    assert result.exceeded_transfer_limit is (row_count < LAYER_ROWS)
    assert layer.page_sizes[1:] == [0] * (len(layer.page_sizes) - 1), "one refusal is enough to learn from"


@pytest.mark.parametrize("method", ["stream", "query_all", "iter_arrow"])
@pytest.mark.parametrize("limit", [SERVER_PAGE_SIZE, SERVER_PAGE_SIZE + 1, 20, 1000])
async def test_a_grpc_stream_accepts_any_limit(layer: _CappedGrpcLayer, method: str, limit: int) -> None:
    pytest.importorskip("pyarrow")
    client_type = AsyncHonuaClient if isinstance(layer, _AsyncCappedGrpcLayer) else HonuaClient
    answer = getattr(client_type("http://example.test").layer("parcels", 0, protocol="grpc"), method)(limit=limit)
    items = [item async for item in answer] if isinstance(answer, AsyncIterator) else answer
    rows = list(await items if inspect.isawaitable(items) else items)
    row_count = sum(table.num_rows for table in rows) if method == "iter_arrow" else len(rows)
    assert row_count == min(limit, LAYER_ROWS)
    assert layer.page_sizes == ([limit] if limit <= SERVER_PAGE_SIZE else [limit, 0])


async def test_another_invalid_grpc_argument_is_not_asked_again(
    layer: _CappedGrpcLayer
) -> None:
    with pytest.raises(HonuaGrpcError, match="cannot be parsed"):
        await _query_grpc(layer, where="broken", page_size=5)
    assert layer.page_sizes == [5]


@pytest.mark.parametrize("page_size", [501, 1000, 5000])
def test_a_replica_page_size_over_the_protocol_maximum_asks_for_the_maximum(page_size: int) -> None:
    largest = encode_download_replica_page_request(ReplicaPageRequest("parcels", 0, page_size=500))
    assert encode_download_replica_page_request(ReplicaPageRequest("parcels", 0, page_size=page_size)) == largest
