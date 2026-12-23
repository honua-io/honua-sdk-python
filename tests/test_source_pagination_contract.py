"""Cross-SDK paging cases run against the public sync and async Python entry points."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient, HonuaIncompleteResultError, Query, connect
from honua_sdk.errors import HonuaGrpcError
from honua_sdk.grpc import Feature, FeaturePage, QueryFeaturesResponse, SpatialReference

CONTRACT_PATH = Path(__file__).parent / "fixtures/sdk-contract/behavior.v1.json"
CONTRACT = json.loads(CONTRACT_PATH.read_bytes())
PAGING = CONTRACT["paging"]
IDENTITY = CONTRACT["identity"]
CAP = PAGING["serverCap"]
ROWS = tuple(Feature(id=oid, attributes={"ObjectId": oid}) for oid in PAGING["ids"])


def test_contract_digest() -> None:
    expected = CONTRACT_PATH.with_suffix(".sha256").read_text(encoding="ascii").split()[0]
    assert hashlib.sha256(CONTRACT_PATH.read_bytes()).hexdigest() == expected


class CappedService:
    """The stream deliberately ignores the requested limit to check client-side bounds."""

    def __init__(self) -> None:
        self.requests: list[Any] = []
        self.active_streams = 0

    def __enter__(self) -> CappedService:
        return self

    def __exit__(self, *args: object) -> None:
        assert self.active_streams == 0

    def query_features(self, request: Any) -> QueryFeaturesResponse:
        self.requests.append(request)
        if request.return_count_only:
            return QueryFeaturesResponse(count=0)
        if request.out_statistics:
            return QueryFeaturesResponse(features=(Feature(id=0, attributes={"total": 42}),))
        end = request.offset + min(request.limit or CAP, CAP)
        return QueryFeaturesResponse(features=ROWS[request.offset:end], exceeded_transfer_limit=end < len(ROWS))

    def query_features_stream(self, request: Any) -> Any:
        self.requests.append(request)
        self.active_streams += 1
        try:
            for start in range(request.offset, len(ROWS), CAP):
                end = start + CAP
                yield FeaturePage(
                    features=ROWS[start:end],
                    is_last_page=end >= len(ROWS),
                    spatial_reference=SpatialReference(wkid=3857) if start == request.offset else None,
                )
                assert end < len(ROWS), "read past is_last_page"
        finally:
            self.active_streams -= 1


class AsyncCappedService(CappedService):
    async def __aenter__(self) -> AsyncCappedService:
        return self

    async def __aexit__(self, *args: object) -> None:
        self.__exit__(*args)

    async def query_features(self, request: Any) -> QueryFeaturesResponse:
        return super().query_features(request)

    async def query_features_stream(self, request: Any) -> Any:
        for page in super().query_features_stream(request):
            yield page


@pytest.fixture
def services(monkeypatch: pytest.MonkeyPatch) -> tuple[CappedService, AsyncCappedService]:
    sync, asynchronous = CappedService(), AsyncCappedService()
    monkeypatch.setattr(HonuaClient, "grpc", lambda self, **kwargs: sync)
    monkeypatch.setattr(AsyncHonuaClient, "grpc", lambda self, **kwargs: asynchronous)
    pytest.importorskip("pyarrow")
    return sync, asynchronous


@pytest.mark.anyio
@pytest.mark.parametrize("case", PAGING["cases"])
async def test_native_convenience_methods_obey_paging_contract(services, case):
    options = {"limit": case["limit"], "offset": case["offset"], "page_size": CAP}
    expected = case["expectedIds"]
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json={"protocols": ["grpc"]}))
    service, layer = IDENTITY["services"][0], IDENTITY["serviceLayerIndex"]
    with connect("https://example.test", transport=transport) as client:
        source = client.layer(service, layer)
        assert source.protocol_id == "grpc"
        assert [f.id for f in source.query_all(**options)] == expected
        assert [f.id for f in source.stream(**options)] == expected
        assert [r["id"] for r in source.to_arrow(**options).to_pylist()] == expected
        assert [r["id"] for t in source.iter_arrow(**options) for r in t.to_pylist()] == expected
    async with AsyncHonuaClient("https://example.test") as client:
        source = client.layer(service, layer, protocol="grpc")
        assert [f.id for f in await source.query_all(**options)] == expected
        assert [f.id async for f in source.iter_features(**options)] == expected
        assert [r["id"] for r in (await source.to_arrow(**options)).to_pylist()] == expected
        assert [r["id"] async for t in source.iter_arrow(**options) for r in t.to_pylist()] == expected
    for server in services:
        assert len(server.requests) == (0 if case["limit"] == 0 else 4)
        assert all(r.limit == (case["limit"] or 0) and r.offset == case["offset"] for r in server.requests)
        assert all((r.service_id, r.layer_id) == (service, layer) for r in server.requests)


@pytest.mark.anyio
async def test_unary_rows_keep_unknown_totals_and_aggregates_keep_server_counts(services):
    count = Query(aggregation={"returnCountOnly": True})
    stats = Query(aggregation={"statistics": [{"statistic_type": "sum", "on_statistic_field": "area"}]})
    with HonuaClient("https://example.test") as client:
        source = client.layer("roads", 0, protocol="grpc")
        assert source.query(limit=0, page_size=CAP).features == ()
        limited = source.query(limit=CAP)
        result = source.query(page_size=CAP)
        assert source.query(count).total_count == 0
        assert source.query_all(count) == ()
        assert source.query_all(stats)[0].properties == {"total": 42}
    async with AsyncHonuaClient("https://example.test") as client:
        source = client.layer("roads", 0, protocol="grpc")
        assert (await source.query(limit=0, page_size=CAP)).features == ()
        async_limited = await source.query(limit=CAP)
        async_result = await source.query(page_size=CAP)
        assert (await source.query(count)).total_count == 0
        assert await source.query_all(count) == ()
        assert (await source.query_all(stats))[0].properties == {"total": 42}
    for response in (limited, async_limited):
        assert len(response.features) == CAP
        assert response.total_count is None and response.exceeded_transfer_limit
    for response in (result, async_result):
        assert [feature.id for feature in response.features] == PAGING["ids"]
        assert response.total_count is None and not response.exceeded_transfer_limit
    page_offsets = list(range(0, len(ROWS), CAP))
    for server in services:
        assert len(server.requests) == 4 + len(page_offsets)
        pages = server.requests[1 : 1 + len(page_offsets)]
        assert [(request.offset, request.limit) for request in pages] == [(offset, CAP) for offset in page_offsets]


async def _query(*, asynchronous: bool, **options: Any) -> Any:
    if asynchronous:
        async with AsyncHonuaClient("https://example.test") as client:
            return await client.layer("roads", 0, protocol="grpc").query(**options)
    with HonuaClient("https://example.test") as client:
        return client.layer("roads", 0, protocol="grpc").query(**options)


async def _query_both(**options: Any) -> list[Any]:
    return [await _query(asynchronous=asynchronous, **options) for asynchronous in (False, True)]


@pytest.mark.anyio
@pytest.mark.parametrize("case", PAGING["cases"])
async def test_native_query_obeys_paging_contract(services, case):
    for result in await _query_both(limit=case["limit"], offset=case["offset"], page_size=CAP):
        assert [feature.id for feature in result.features] == case["expectedIds"]


@pytest.mark.anyio
async def test_native_query_leaves_an_unchosen_page_size_to_the_server(services):
    for result in await _query_both():
        assert len(result.features) == len(ROWS)
    for server in services:
        assert {request.limit for request in server.requests} == {0}


SERVER_PAGE_MAXIMUM = 2000


class _LargeLayerService(CappedService):
    """Streams a layer of 5,000 rows and refuses a limit above the page maximum, as the server does."""

    rows = tuple(Feature(id=object_id) for object_id in range(1, 5001))
    batch = 700

    def query_features_stream(self, request: Any) -> Any:
        self.requests.append(request)
        if request.limit > SERVER_PAGE_MAXIMUM:
            raise HonuaGrpcError("INVALID_ARGUMENT", f"resultRecordCount cannot exceed {SERVER_PAGE_MAXIMUM}")
        rows = self.rows[request.offset :][: request.limit or None]
        self.active_streams += 1
        try:
            for start in range(0, len(rows), self.batch):
                yield FeaturePage(features=rows[start : start + self.batch], is_last_page=start + self.batch >= len(rows))
        finally:
            self.active_streams -= 1


class _AsyncLargeLayerService(_LargeLayerService, AsyncCappedService):
    async def query_features_stream(self, request: Any) -> Any:
        for page in _LargeLayerService.query_features_stream(self, request):
            yield page


@pytest.mark.anyio
@pytest.mark.parametrize(("limit", "offset"), [(1000, 0), (2000, 0), (2001, 0), (3000, 1500), (9000, 0)])
async def test_a_stream_limit_is_a_total_that_may_exceed_the_page_maximum(monkeypatch, limit, offset):
    server, async_server = _LargeLayerService(), _AsyncLargeLayerService()
    monkeypatch.setattr(HonuaClient, "grpc", lambda self, **kwargs: server)
    monkeypatch.setattr(AsyncHonuaClient, "grpc", lambda self, **kwargs: async_server)
    expected = list(range(1, 5001))[offset:][:limit]
    options = {"limit": limit, "offset": offset}
    with HonuaClient("https://example.test") as client:
        source = client.layer("roads", 0, protocol="grpc")
        assert [feature.id for feature in source.query_all(**options)] == expected
        assert [feature.id for feature in source.stream(**options)] == expected
    async with AsyncHonuaClient("https://example.test") as client:
        source = client.layer("roads", 0, protocol="grpc")
        assert [feature.id for feature in await source.query_all(**options)] == expected
        assert [feature.id async for feature in source.iter_features(**options)] == expected
    assert (server.active_streams, async_server.active_streams) == (0, 0)


ROWS_WITHOUT_IDS = tuple(Feature(id=0, attributes={"zone": zone}) for zone in ("A", "B"))
STALLED_ANSWERS = {
    "the same rows": (ROWS[:CAP], "previous page again"),
    "the same rows without ids": (ROWS_WITHOUT_IDS, "previous page again"),
    "no rows": ((), "empty page"),
}


@pytest.mark.anyio
@pytest.mark.parametrize("answer", STALLED_ANSWERS)
async def test_native_query_raises_when_the_server_stops_advancing(services, monkeypatch, answer):
    features, reason = STALLED_ANSWERS[answer]
    response = QueryFeaturesResponse(features=features, exceeded_transfer_limit=True)
    monkeypatch.setattr(CappedService, "query_features", lambda self, request: response)
    for asynchronous in (False, True):
        with pytest.raises(HonuaIncompleteResultError, match=reason) as error:
            await _query(asynchronous=asynchronous)
        assert error.value.rows_read == len(features)


@pytest.mark.anyio
async def test_native_query_reads_a_short_last_page_equal_to_part_of_the_page_before(services, monkeypatch):
    rows = (ROWS_WITHOUT_IDS[0],) * (CAP + 1)

    def answer(_self: Any, request: Any) -> QueryFeaturesResponse:
        end = request.offset + CAP
        return QueryFeaturesResponse(features=rows[request.offset : end], exceeded_transfer_limit=end < len(rows))

    monkeypatch.setattr(CappedService, "query_features", answer)
    for result in await _query_both():
        assert len(result.features) == len(rows)


@pytest.mark.anyio
async def test_native_query_clips_rows_past_the_limit(services, monkeypatch):
    response = QueryFeaturesResponse(features=ROWS[:CAP])
    monkeypatch.setattr(CappedService, "query_features", lambda self, request: response)
    for result in await _query_both(limit=1):
        assert [feature.id for feature in result.features] == [ROWS[0].id]
        assert result.exceeded_transfer_limit


@pytest.mark.anyio
async def test_native_statistics_groups_span_pages(services, monkeypatch):
    groups = [Feature(id=0, attributes={"zone": zone, "total": 1}) for zone in "ABCDE"]

    def answer(_self: Any, request: Any) -> QueryFeaturesResponse:
        end = request.offset + CAP
        return QueryFeaturesResponse(features=groups[request.offset : end], exceeded_transfer_limit=end < len(groups))

    monkeypatch.setattr(CappedService, "query_features", answer)
    stats = {"statistics": [{"statistic_type": "count", "on_statistic_field": "id"}], "group_by": ["zone"]}
    for result in await _query_both(query=Query(aggregation=stats)):
        assert [row["zone"] for row in result.aggregate_rows] == list("ABCDE")


def test_published_layer_identity_and_invalid_paging(services):
    index = IDENTITY["serviceLayerIndex"]
    with HonuaClient("https://example.test") as client:
        for name in IDENTITY["services"]:
            source = client.layer(name, index, protocol="grpc")
            source.query_all(limit=1)
            with pytest.raises(ValueError, match="limit"):
                source.query_all(limit=-1)
            with pytest.raises(ValueError, match="offset"):
                source.query_all(offset=-1)
    assert [(r.service_id, r.layer_id) for r in services[0].requests] == [(s, index) for s in IDENTITY["services"]]


def test_each_streamed_batch_inherits_first_page_crs(services):
    with HonuaClient("https://example.test") as client:
        batches = list(client.layer("parks", 0, protocol="grpc").iter_arrow(page_size=CAP))
    assert len(batches) > 1
    for batch in batches:
        metadata = batch.schema.field("geometry").metadata
        assert json.loads(metadata[b"ARROW:extension:metadata"])["crs"] == "EPSG:3857"
