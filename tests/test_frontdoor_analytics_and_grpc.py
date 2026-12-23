"""Tests for Arrow pagination, Polars/DuckDB interop, and gRPC behind Source."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from _arrow_tables import arrow_table
from _frontdoor_fakes import _FakeSyncGrpcClient
from _optional_libraries import hide_libraries

from honua_sdk import AsyncHonuaClient, HonuaCapabilityNotSupportedError, HonuaClient, Pagination, Query, QueryFeature, Result
from honua_sdk.arrow import arrow_to_duckdb, arrow_to_polars, result_to_arrow
from honua_sdk.grpc import (
    ApplyEditsResponse,
    EditError,
    EditResult,
    Feature as GrpcFeature,
    FeaturePage,
    QueryFeaturesResponse,
)


def test_iter_arrow_paginates_slices_limit_and_validates(monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("pyarrow")
    seen_offsets: list[tuple[int, int]] = []

    def fake_query_arrow(*_args: Any, **opts: Any) -> Any:
        extra = opts.get("extra_params") or {}
        offset = int(extra["resultOffset"])
        count = int(extra["resultRecordCount"])
        seen_offsets.append((offset, count))
        if offset == 0:
            return arrow_table([{"id": 1}, {"id": 2}])
        if offset == 2:
            return arrow_table([{"id": 3}, {"id": 4}])
        return arrow_table([])

    monkeypatch.setattr(HonuaClient, "query_arrow", fake_query_arrow)

    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"features": []}))) as client:
        batches = list(client.iter_arrow("parcels", 0, where="1=1", page_size=2, limit=3))
        assert [b.num_rows for b in batches] == [2, 1]
        assert seen_offsets == [(0, 2), (2, 1)]
        src_batches = list(client.layer("parcels", 0).iter_arrow(where="1=1", page_size=2))
        assert [b.num_rows for b in src_batches] == [2, 2]
        with pytest.raises(TypeError, match="unexpected keyword argument 'bad_opt'"):
            list(client.iter_arrow("parcels", 0, bad_opt=1))  # type: ignore[call-overload]
        with pytest.raises(ValueError, match="page_size"):
            list(client.iter_arrow("parcels", 0, page_size=0))
        with pytest.raises(ValueError, match="limit"):
            list(client.iter_arrow("parcels", 0, limit=0))
        with pytest.raises(ValueError, match="offset"):
            list(client.iter_arrow("parcels", 0, offset=-1))


@pytest.mark.anyio
async def test_async_iter_arrow_paginates(monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("pyarrow")

    async def fake_query_arrow(*_args: Any, **opts: Any) -> Any:
        offset = int((opts.get("extra_params") or {})["resultOffset"])
        if offset == 0:
            return arrow_table([{"id": 1}, {"id": 2}])
        if offset == 2:
            return arrow_table([{"id": 3}])
        return arrow_table([])

    monkeypatch.setattr(AsyncHonuaClient, "query_arrow", fake_query_arrow)

    async with AsyncHonuaClient("https://demo.honua.io", transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"features": []}))) as client:
        batches = [batch async for batch in client.iter_arrow("parcels", 0, page_size=2)]
        assert [b.num_rows for b in batches] == [2, 1]
        src_batches = [batch async for batch in client.layer("parcels", 0).iter_arrow(page_size=2)]
        assert [b.num_rows for b in src_batches] == [2, 1]


def _one_matching_row(request: httpx.Request) -> httpx.Response:
    assert request.url.params["returnCountOnly"] == "true"
    return httpx.Response(200, json={"count": 1})


def test_to_arrow_polars_and_duckdb_interop(monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("polars")
    duckdb = pytest.importorskip("duckdb")
    rows = [{"id": 1, "island": "Maui"}]
    table = arrow_table(rows)
    monkeypatch.setattr(HonuaClient, "query_arrow", lambda self, *a, **kw: table)

    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(_one_matching_row)) as client:
        src = client.layer("maui-zoning", 2)
        assert src.to_arrow(where="1=1") is table
        assert src.to_polars(where="1=1").to_dicts() == rows
        assert src.to_duckdb(where="1=1").fetchall() == [(1, "Maui")]
        with duckdb.connect() as connection:
            relation = src.to_duckdb(where="1=1", connection=connection, table_name="zoning")
            assert relation.fetchall() == connection.sql("SELECT * FROM zoning").fetchall() == [(1, "Maui")]


def test_result_to_arrow_fallback_and_missing_analytics_extras(monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("pyarrow")
    ogc_result = Result(
        features=(
            QueryFeature(
                id="f-1",
                properties={"name": "A"},
                geometry={"type": "Point", "coordinates": [-156.5, 20.8]},
                protocol="ogc-features",
                source="buildings",
            ),
        )
    )
    converted = result_to_arrow(ogc_result)
    assert converted.num_rows == 1
    assert converted.column_names == ["name", "id", "geometry"]
    assert result_to_arrow(Result()).num_rows == 0

    def fallback_handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("f") == "arrow":
            return httpx.Response(406, json={"detail": "unsupported"})
        return httpx.Response(200, json={"features": [{"attributes": {"OBJECTID": 1, "name": "Fallback"}}]})

    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(fallback_handler)) as client:
        fallback_tbl = client.layer("maui-zoning", 2).to_arrow(where="1=1")
        assert fallback_tbl.num_rows == 1

    hide_libraries(monkeypatch, "polars", "duckdb")
    with pytest.raises(ImportError, match="honua-sdk\\[analytics\\]"):
        arrow_to_polars(converted)
    with pytest.raises(ImportError, match="honua-sdk\\[analytics\\]"):
        arrow_to_duckdb(converted)


@pytest.mark.anyio
async def test_async_source_to_arrow_polars_duckdb(monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("polars")
    pytest.importorskip("duckdb")
    table = arrow_table([{"id": 1}])

    async def query_arrow(*_args: Any, **_kw: Any) -> Any:
        return table

    monkeypatch.setattr(AsyncHonuaClient, "query_arrow", query_arrow)

    async with AsyncHonuaClient("https://demo.honua.io", transport=httpx.MockTransport(_one_matching_row)) as client:
        src = client.layer("maui-zoning", 2)
        assert await src.to_arrow(where="1=1") is table
        assert (await src.to_polars(where="1=1")).to_dicts() == [{"id": 1}]
        assert (await src.to_duckdb(where="1=1")).fetchall() == [(1,)]


def test_grpc_behind_source_sync_query_and_stream(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_grpc = _FakeSyncGrpcClient()
    monkeypatch.setattr(HonuaClient, "grpc", lambda self, **kw: fake_grpc)

    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"features": []}))) as client:
        src = client.layer("maui-zoning", 2, protocol="grpc", grpc_target="demo.honua.io:8081")
        assert src.protocol() is fake_grpc
        result = src.query(
            Query(
                where="zone = 'R1'",
                fields=["zone"],
                bbox=[-157.0, 20.0, -156.0, 21.0],
                order_by=["zone"],
                crs="EPSG:4326",
                pagination=Pagination(limit=1),
            )
        )
        assert result.protocol == "grpc"
        assert result.exceeded_transfer_limit is True
        assert result.total_count == 1
        assert result.extent is not None and result.extent["spatialReference"] == {"wkid": 4326}
        assert result.features[0].geometry == {"type": "Point", "coordinates": [-156.5, 20.8]}
        assert fake_grpc.requests[0].crs.wkid == 4326
        assert [f.id for f in src.stream(where="1=1", limit=2)] == [1, 2]
        with pytest.raises(HonuaCapabilityNotSupportedError, match="cql_filter"):
            src.query(cql_filter="zone = 'R1'")


def test_grpc_behind_source_sync_edits(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_grpc = _FakeSyncGrpcClient()
    monkeypatch.setattr(HonuaClient, "grpc", lambda self, **kw: fake_grpc)

    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"features": []}))) as client:
        src = client.layer("maui-zoning", 2, protocol="grpc")
        edit_res = src.apply_edits(
            adds=[{"attributes": {"zone": "R2"}}],
            updates=[{"id": 102, "attributes": {"zone": "R3"}}],
            deletes="103",
            idempotency_key="idem-1",
        )
        assert edit_res.add_results[0].object_id == 101
        assert edit_res.update_results[0].error == {"code": 400, "message": "bad"}
        assert edit_res.delete_results[0].object_id == 103
        assert fake_grpc.edits[0].idempotency_key == "idem-1"


@pytest.mark.anyio
async def test_grpc_behind_source_async(monkeypatch: pytest.MonkeyPatch) -> None:
    class _FakeAsyncGrpcClient:
        async def __aenter__(self) -> "_FakeAsyncGrpcClient":
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        async def query_features(self, req: Any) -> QueryFeaturesResponse:
            return QueryFeaturesResponse(
                features=[GrpcFeature(id=20, attributes={"zone": "C1"}, geometry={"x": 1.0, "y": 2.0})],
                count=1,
            )

        async def query_features_stream(self, req: Any) -> Any:
            yield FeaturePage(features=[GrpcFeature(id=21, attributes={"zone": "C1"})], is_last_page=True)

        async def apply_edits(self, req: Any) -> ApplyEditsResponse:
            return ApplyEditsResponse(add_results=[EditResult(object_id=201, success=True)])

    monkeypatch.setattr(AsyncHonuaClient, "grpc", lambda self, **kw: _FakeAsyncGrpcClient())

    async with AsyncHonuaClient("https://demo.honua.io", transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"features": []}))) as client:
        src = client.layer("maui-zoning", 2, protocol="grpc")
        res = await src.query(where="1=1")
        assert len(res.features) == 1 and res.features[0].id == 20
        assert [f.id async for f in src.stream(where="1=1")] == [21]
        assert (await src.apply_edits(adds=[{"attributes": {"zone": "C2"}}])).all_succeeded is True


def test_apply_edits_result_batch_error_fails_all_succeeded(monkeypatch: pytest.MonkeyPatch) -> None:
    from honua_sdk.models import ApplyEditsResult

    rest_result = ApplyEditsResult.from_dict(
        {
            "addResults": [{"objectId": 1, "success": True}],
            "error": {"code": 500, "message": "batch rolled back"},
        }
    )
    assert rest_result.error == {"code": 500, "message": "batch rolled back"}
    assert rest_result.all_succeeded is False

    class _RollbackGrpcClient:
        def __enter__(self) -> "_RollbackGrpcClient":
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def apply_edits(self, req: Any) -> ApplyEditsResponse:
            return ApplyEditsResponse(
                add_results=[EditResult(object_id=101, success=True)],
                error=EditError(code=409, message="transaction rolled back"),
            )

    monkeypatch.setattr(HonuaClient, "grpc", lambda self, **kw: _RollbackGrpcClient())
    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"features": []}))) as client:
        res = client.layer("maui-zoning", 2, protocol="grpc").apply_edits(adds=[{"attributes": {"zone": "R1"}}])
        assert res.error == {"code": 409, "message": "transaction rolled back"}
        assert res.raw["error"] == {"code": 409, "message": "transaction rolled back"}
        assert res.all_succeeded is False


class _CappedGrpcClient(_FakeSyncGrpcClient):
    def query_features_stream(self, req: Any) -> Any:
        self.requests.append(req)
        ids = list(req.ids or range(1, 7))[req.offset:][:req.limit or None]
        for start in range(0, len(ids), 2):
            features = [GrpcFeature(id=oid, attributes={"ObjectId": oid}) for oid in ids[start : start + 2]]
            yield FeaturePage(features=features, is_last_page=start + 2 >= len(ids))
        if req.ids:
            pytest.fail("The cursor read past the last requested ID")

    def apply_edits(self, req: Any) -> ApplyEditsResponse:
        self.edits.append(req)
        return ApplyEditsResponse(update_results=[EditResult(object_id=f.id, success=True) for f in req.updates])


class _AsyncCappedGrpcClient(_CappedGrpcClient):
    async def __aenter__(self) -> "_AsyncCappedGrpcClient":
        return self

    async def __aexit__(self, *args: object) -> None:
        return None

    async def query_features_stream(self, req: Any) -> Any:
        for page in super().query_features_stream(req):
            yield page

    async def apply_edits(self, req: Any) -> ApplyEditsResponse:
        return super().apply_edits(req)


@pytest.mark.anyio
@pytest.mark.parametrize("limit", [None, 3])
async def test_grpc_streams_only_cap_total_rows_for_explicit_limit(monkeypatch: pytest.MonkeyPatch, limit: int | None) -> None:
    pytest.importorskip("pyarrow")
    sync_grpc = _CappedGrpcClient()
    async_grpc = _AsyncCappedGrpcClient()
    monkeypatch.setattr(HonuaClient, "grpc", lambda self, **kw: sync_grpc)
    monkeypatch.setattr(AsyncHonuaClient, "grpc", lambda self, **kw: async_grpc)
    expected = list(range(1, 7))[:limit]
    with HonuaClient("http://example.test") as client:
        source = client.layer("parcels", 0, protocol="grpc")
        source.query(page_size=2, limit=1)
        assert sync_grpc.requests.pop().limit == 1
        assert [feature.id for feature in source.stream(page_size=2, limit=limit)] == expected
        assert sum(table.num_rows for table in source.iter_arrow(page_size=2, limit=limit)) == len(expected)
    async with AsyncHonuaClient("http://example.test") as client:
        source = client.layer("parcels", 0, protocol="grpc")
        assert [feature.id async for feature in source.stream(page_size=2, limit=limit)] == expected
        assert sum([table.num_rows async for table in source.iter_arrow(page_size=2, limit=limit)]) == len(expected)
    for grpc in (sync_grpc, async_grpc):
        assert [request.limit for request in grpc.requests] == [limit or 0, limit or 0]


@pytest.mark.anyio
@pytest.mark.parametrize("limit", [0, 2, 3, 4, None])
async def test_grpc_cursor_respects_selection_and_fetches_only_each_chunk(
    monkeypatch: pytest.MonkeyPatch, limit: int | None
) -> None:
    pytest.importorskip("pyarrow")
    sync_grpc = _CappedGrpcClient()
    async_grpc = _AsyncCappedGrpcClient()
    monkeypatch.setattr(HonuaClient, "grpc", lambda self, **kw: sync_grpc)
    monkeypatch.setattr(AsyncHonuaClient, "grpc", lambda self, **kw: async_grpc)
    query = Query(pagination=Pagination(offset=1, page_size=2, limit=limit))
    expected = list(range(2, 7))[:limit]
    with HonuaClient("http://example.test") as client:
        source = client.layer("parcels", 0, protocol="grpc")
        assert [f.id for f in source.stream(query)] == expected
        assert sum(table.num_rows for table in source.iter_arrow(query)) == len(expected)
        with source.update_cursor(query=query, batch_size=2) as cursor:
            for row in cursor:
                cursor.update_row(row, attributes={"zone": "B"})
    async with AsyncHonuaClient("http://example.test") as client:
        source = client.layer("parcels", 0, protocol="grpc")
        assert [f.id async for f in source.stream(query)] == expected
        assert sum([table.num_rows async for table in source.iter_arrow(query)]) == len(expected)
        async with source.update_cursor(query=query, batch_size=2) as cursor:
            async for row in cursor:
                cursor.update_row(row, attributes={"zone": "B"})
    chunks = [expected[i:i + 2] for i in range(0, len(expected), 2)]
    for grpc in (sync_grpc, async_grpc):
        selection = [(None, 1)] * 3 if expected else []
        assert [(req.ids, req.offset) for req in grpc.requests] == selection + [(chunk, 0) for chunk in chunks]
        assert [[feature.id for feature in req.updates] for req in grpc.edits] == chunks
        assert [f.attributes["ObjectId"] for req in grpc.edits for f in req.updates] == expected
