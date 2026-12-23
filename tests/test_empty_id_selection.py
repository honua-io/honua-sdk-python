"""An empty id list selects no rows and never reaches the server."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from _frontdoor_fakes import _install_fake_pyarrow

from honua_sdk import AsyncHonuaClient, HonuaClient, Query, SourceDescriptor

pytestmark = pytest.mark.anyio

COUNT = {"return_count_only": True}
SELECTIONS: list[dict[str, Any]] = [
    {"ids": []},
    {"ids": (), "limit": 5},
    {"query": Query(ids=[], where="1=1")},
    {"query": {"ids": []}},
]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """Every request that reaches either transport; the server would answer with the whole layer."""
    requests: list[Any] = []

    def open_grpc(self: Any, **kwargs: Any) -> Any:
        requests.append(kwargs)
        raise AssertionError("a gRPC channel was opened")

    for client_type in (HonuaClient, AsyncHonuaClient):
        monkeypatch.setattr(client_type, "grpc", open_grpc)
    _install_fake_pyarrow(monkeypatch)
    return requests


def _whole_layer(sent: list[Any]) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        rows = [{"attributes": {"OBJECTID": oid}} for oid in (1, 2, 3)]
        return httpx.Response(200, json={"objectIdFieldName": "OBJECTID", "features": rows})

    return httpx.MockTransport(handler)


@pytest.mark.parametrize("protocol", ["feature-server", "grpc"])
@pytest.mark.parametrize("selection", SELECTIONS)
def test_empty_id_list_yields_no_rows(protocol: str, selection: dict[str, Any], sent: list[Any]) -> None:
    with HonuaClient("https://example.test", transport=_whole_layer(sent)) as client:
        source = client.layer("roads", 0, protocol=protocol)
        result = source.query(**selection)
        assert (result.features, result.total_count, result.exceeded_transfer_limit) == ((), 0, False)
        assert source.query_all(**selection) == ()
        assert list(source.stream(**selection)) == []
        assert source.to_arrow(**selection).num_rows == 0
        assert list(source.iter_arrow(**selection)) == []
    assert sent == []


@pytest.mark.parametrize("protocol", ["feature-server", "grpc"])
@pytest.mark.parametrize("selection", SELECTIONS)
async def test_empty_id_list_yields_no_rows_async(protocol: str, selection: dict[str, Any], sent: list[Any]) -> None:
    async with AsyncHonuaClient("https://example.test", transport=_whole_layer(sent)) as client:
        source = client.layer("roads", 0, protocol=protocol)
        result = await source.query(**selection)
        assert (result.features, result.total_count, result.exceeded_transfer_limit) == ((), 0, False)
        assert await source.query_all(**selection) == ()
        assert [feature async for feature in source.stream(**selection)] == []
        assert (await source.to_arrow(**selection)).num_rows == 0
        assert [table async for table in source.iter_arrow(**selection)] == []
    assert sent == []


@pytest.mark.parametrize("protocol", ["feature-server", "grpc"])
def test_counting_an_empty_id_list_is_zero(protocol: str, sent: list[Any]) -> None:
    with HonuaClient("https://example.test", transport=_whole_layer(sent)) as client:
        source = client.layer("roads", 0, protocol=protocol)
        assert source.query(Query(ids=[], aggregation=COUNT)).total_count == 0
    assert sent == []


@pytest.mark.parametrize("protocol", ["feature-server", "grpc"])
async def test_update_cursor_with_an_empty_id_list_edits_nothing(protocol: str, sent: list[Any]) -> None:
    with HonuaClient("https://example.test", transport=_whole_layer(sent)) as client:
        with client.layer("roads", 0, protocol=protocol).update_cursor(ids=[]) as cursor:
            for row in cursor:
                cursor.update_row(row, attributes={"status": "closed"})
    async with AsyncHonuaClient("https://example.test", transport=_whole_layer(sent)) as client:
        async with client.layer("roads", 0, protocol=protocol).update_cursor(ids=[]) as cursor:
            async for row in cursor:
                cursor.update_row(row, attributes={"status": "closed"})
    assert sent == []


@pytest.mark.parametrize("columnar_format", ["auto", "arrow", "parquet"])
async def test_columnar_geodataframes_skip_the_request(columnar_format: str) -> None:
    pytest.importorskip("geopandas")
    pytest.importorskip("pyarrow")
    transport = httpx.MockTransport(lambda request: pytest.fail(f"sent {request.url}"))
    with HonuaClient("https://example.test", transport=transport) as client:
        assert len(client.layer("roads", 0).to_geodataframe(ids=[], format=columnar_format)) == 0
    async with AsyncHonuaClient("https://example.test", transport=transport) as client:
        assert len(await client.layer("roads", 0).to_geodataframe(ids=[], format=columnar_format)) == 0


@pytest.mark.parametrize("protocol", ["ogc-features", "stac", "odata"])
async def test_protocols_without_id_filters_also_yield_no_rows(protocol: str, sent: list[Any]) -> None:
    locator = {"layer_id": 0} if protocol == "odata" else {"collection_id": "roads"}
    descriptor = SourceDescriptor.from_dict(
        {"id": "roads", "protocol": protocol, "locator": locator, "capabilities": ["query", "stream"]}
    )
    with HonuaClient("https://example.test", transport=_whole_layer(sent)) as client:
        source = client.source(descriptor)
        result = source.query(ids=[])
        assert (result.features, result.total_count) == ((), 0)
        assert list(source.stream(ids=[])) == []
        assert source.to_arrow(ids=[]).num_rows == 0
    async with AsyncHonuaClient("https://example.test", transport=_whole_layer(sent)) as client:
        assert (await client.source(descriptor).query(ids=[])).features == ()
    assert sent == []


def test_later_ids_replace_an_empty_list(sent: list[Any]) -> None:
    with HonuaClient("https://example.test", transport=_whole_layer(sent)) as client:
        assert len(client.layer("roads", 0).query(Query(ids=[]), ids=[1, 2, 3]).features) == 3
    assert sent[0].url.params["objectIds"] == "1,2,3"


def test_grpc_message_never_drops_an_empty_id_list() -> None:
    pytest.importorskip("grpc")
    from honua_sdk.grpc import QueryFeaturesRequest
    from honua_sdk.grpc._proto_adapter import to_proto_request

    with pytest.raises(ValueError, match="at least one id"):
        to_proto_request(QueryFeaturesRequest(service_id="roads", layer_id=0, ids=[]))
