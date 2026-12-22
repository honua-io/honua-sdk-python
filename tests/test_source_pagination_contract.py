"""Cross-SDK paging cases run against the public sync and async Python entry points."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from _frontdoor_fakes import _install_fake_pyarrow

from honua_sdk import AsyncHonuaClient, HonuaClient, Query, connect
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
    _install_fake_pyarrow(monkeypatch)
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
        assert [r["id"] for r in source.to_arrow(**options).rows] == expected
        assert [r["id"] for t in source.iter_arrow(**options) for r in t.rows] == expected
    async with AsyncHonuaClient("https://example.test") as client:
        source = client.layer(service, layer, protocol="grpc")
        assert [f.id for f in await source.query_all(**options)] == expected
        assert [f.id async for f in source.iter_features(**options)] == expected
        assert [r["id"] for r in (await source.to_arrow(**options)).rows] == expected
        assert [r["id"] async for t in source.iter_arrow(**options) for r in t.rows] == expected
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
        result = source.query(page_size=CAP)
        assert source.query(count).total_count == 0
        assert source.query_all(count) == ()
        assert source.query_all(stats)[0].properties == {"total": 42}
        assert len(source.query_all(max_pages=1)) == CAP
    async with AsyncHonuaClient("https://example.test") as client:
        source = client.layer("roads", 0, protocol="grpc")
        assert (await source.query(limit=0, page_size=CAP)).features == ()
        async_result = await source.query(page_size=CAP)
        assert (await source.query(count)).total_count == 0
        assert await source.query_all(count) == ()
        assert (await source.query_all(stats))[0].properties == {"total": 42}
        assert len(await source.query_all(max_pages=1)) == CAP
    for response in (result, async_result):
        assert len(response.features) == CAP
        assert response.total_count is None and response.exceeded_transfer_limit
    for server in services:
        assert len(server.requests) == 5
        assert server.requests[0].limit == CAP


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
        field, _ = batch.columns[0]
        metadata = field[2]
        assert json.loads(metadata[b"ARROW:extension:metadata"])["crs"] == "EPSG:3857"
