"""gRPC reads are repeated when the server is away, carry the caller's headers, and fill tables of one schema."""

from __future__ import annotations

import inspect
from collections.abc import AsyncIterator, Iterator
from concurrent import futures
from typing import Any

import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient, HonuaTransportError
from honua_sdk.models import Query

grpc = pytest.importorskip("grpc")
pa = pytest.importorskip("pyarrow")

from honua_sdk.grpc._generated.geospatial.v1 import common_pb2 as common
from honua_sdk.grpc._generated.geospatial.v1 import feature_service_pb2 as messages
from honua_sdk.grpc._generated.geospatial.v1 import feature_service_pb2_grpc as services

pytestmark = pytest.mark.anyio

_FIELDS = {
    "objectid": common.FIELD_TYPE_BIG_INTEGER,
    "name": common.FIELD_TYPE_STRING,
    "height": common.FIELD_TYPE_DOUBLE,
    "seen": common.FIELD_TYPE_DATE_TIME,
    "tags": common.FIELD_TYPE_JSON,
}
_COLUMNS = {
    "objectid": pa.int64(), "name": pa.string(), "height": pa.float64(), "seen": pa.int64(), "tags": pa.string(),
    "id": pa.int64(), "geometry": pa.binary(),
}


class _Layer(services.FeatureServiceServicer):
    """Refuses the first ``failures`` calls, then answers with ``pages`` of rows."""

    def __init__(self) -> None:
        self.failures = 0
        self.fails_after_first_page = False
        self.calls = 0
        self.metadata: list[dict[str, str]] = []
        self.pages: list[list[dict[str, Any]]] = [[{"name": "Pier"}]]
        self.target = ""

    def _receive(self, context: Any) -> None:
        self.calls += 1
        self.metadata.append(dict(context.invocation_metadata()))
        if self.calls <= self.failures:
            context.abort(grpc.StatusCode.UNAVAILABLE, "the server is draining")

    def QueryFeatures(self, request: Any, context: Any) -> messages.QueryFeaturesResponse:
        self._receive(context)
        response = messages.QueryFeaturesResponse(object_id_field_name="objectid", count=1)
        response.features.add(id=1)
        return response

    def ApplyEdits(self, request: Any, context: Any) -> messages.ApplyEditsResponse:
        self._receive(context)
        return messages.ApplyEditsResponse()

    def QueryFeaturesStream(self, request: Any, context: Any) -> Iterator[messages.FeaturePage]:
        self._receive(context)
        row_id = 0
        for number, rows in enumerate(self.pages, start=1):
            page = messages.FeaturePage(is_last_page=number == len(self.pages))
            if number == 1:
                page.object_id_field_name = "objectid"
                for name, field_type in _FIELDS.items():
                    page.fields.add(name=name, field_type=field_type)
            for row in rows:
                row_id += 1
                feature = page.features.add(id=row_id)
                for name, value in row.items():
                    kind = {"name": "string_value", "height": "double_value", "seen": "datetime_value", "tags": "json_value"}
                    setattr(feature.attributes[name], kind[name], value)
            yield page
            if self.fails_after_first_page:
                context.abort(grpc.StatusCode.UNAVAILABLE, "the server is draining")


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("honua_sdk._retry_core.random.uniform", lambda low, high: 0.0)


@pytest.fixture
def layer() -> Iterator[_Layer]:
    layer = _Layer()
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=2))
    services.add_FeatureServiceServicer_to_server(layer, server)
    layer.target = f"127.0.0.1:{server.add_insecure_port('127.0.0.1:0')}"
    server.start()
    yield layer
    server.stop(None).wait()


@pytest.fixture(params=[HonuaClient, AsyncHonuaClient])
async def client(request: pytest.FixtureRequest, layer: _Layer) -> AsyncIterator[Any]:
    client = request.param(f"http://{layer.target}", max_retries=3)
    yield client
    await _finish(client.close())


async def _finish(outcome: Any) -> Any:
    if hasattr(outcome, "__aiter__"):
        return [item async for item in outcome]
    if inspect.isawaitable(outcome):
        return await outcome
    return list(outcome) if inspect.isgenerator(outcome) else outcome


async def _call(client: Any, method: str, **options: Any) -> Any:
    return await _finish(getattr(client.layer("parcels", 0, protocol="grpc"), method)(**options))


_READS = ["query", "query_all", "stream", "iter_arrow", "to_arrow", "schema"]


@pytest.mark.parametrize("method", _READS)
async def test_a_read_outlives_a_short_outage(client: Any, layer: _Layer, method: str) -> None:
    layer.failures = 2

    assert await _call(client, method)

    assert layer.calls == 3


async def test_a_count_outlives_a_short_outage(client: Any, layer: _Layer) -> None:
    layer.failures = 1

    assert (await _call(client, "query", query=Query(aggregation={"return_count_only": True}))).total_count == 1


@pytest.mark.parametrize("method", ["query", "stream"])
async def test_the_retry_budget_bounds_the_reads(client: Any, layer: _Layer, method: str) -> None:
    layer.failures = 10

    with pytest.raises(HonuaTransportError, match="draining"):
        await _call(client.with_options(max_retries=1), method)

    assert layer.calls == 2


async def test_a_stream_that_has_handed_out_rows_is_not_started_again(client: Any, layer: _Layer) -> None:
    layer.pages, layer.fails_after_first_page = [[{}], [{}]], True

    with pytest.raises(HonuaTransportError, match="draining"):
        await _call(client, "stream")

    assert layer.calls == 1


@pytest.mark.parametrize("method", ["query", "query_all", "stream", "iter_arrow", "to_arrow"])
async def test_the_headers_of_a_read_reach_the_server(client: Any, layer: _Layer, method: str) -> None:
    await _call(client, method, extra_headers={"X-Trace-Id": "t-1"}, idempotency_key="read-1")

    assert layer.metadata[0]["x-trace-id"] == "t-1"
    assert layer.metadata[0]["idempotency-key"] == "read-1"


async def test_the_headers_of_an_edit_reach_the_server(client: Any, layer: _Layer) -> None:
    await _call(client, "apply_edits", deletes=[1], extra_headers={"X-Trace-Id": "t-1"})

    assert layer.metadata[0]["x-trace-id"] == "t-1"


async def test_every_table_of_a_read_has_one_schema(client: Any, layer: _Layer) -> None:
    layer.pages = [
        [{"name": "Pier"}],
        [{"name": "Dock", "height": 2.5, "seen": 1_700_000_000_000, "tags": '{"a": [1]}'}],
        [],
    ]

    tables = await _call(client, "iter_arrow")

    assert [dict(zip(table.schema.names, table.schema.types, strict=True)) for table in tables] == [_COLUMNS] * 3
    assert all(table.schema.equals(tables[0].schema, check_metadata=True) for table in tables)
    assert pa.concat_tables(tables).drop_columns(["geometry"]).to_pylist() == [
        {"objectid": 1, "name": "Pier", "height": None, "seen": None, "tags": None, "id": 1},
        {"objectid": 2, "name": "Dock", "height": 2.5, "seen": 1_700_000_000_000, "tags": '{"a": [1]}', "id": 2},
    ]


async def test_a_table_without_rows_has_the_columns_of_the_layer(client: Any, layer: _Layer) -> None:
    layer.pages = [[]]

    (table,) = await _call(client, "iter_arrow", include_geometry=False)

    assert table.num_rows == 0
    assert table.schema.names == [*_FIELDS, "id"]
