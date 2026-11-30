"""Tests for Arrow pagination, Polars/DuckDB interop, gRPC behind Source, and Notebook DX."""

from __future__ import annotations

import builtins
import sys
import types
from typing import Any

import httpx
import pytest

from honua_sdk import (
    AsyncHonuaClient,
    Extent,
    Field,
    HonuaClient,
    LayerSchema,
    Query,
    QueryFeature,
    Result,
    SourceDescriptor,
    SourceLocator,
)
from honua_sdk.arrow import arrow_to_duckdb, arrow_to_polars, result_to_arrow
from honua_sdk.grpc import (
    ApplyEditsResponse,
    EditError,
    EditResult,
    Extent as GrpcExtent,
    Feature as GrpcFeature,
    FeaturePage,
    FieldDefinition,
    FieldType,
    QueryFeaturesResponse,
    SpatialReference,
)


class _FakeArrowTable:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = list(rows)
        self.num_rows = len(self.rows)
        self.columns: list[tuple[Any, Any]] = []

    def slice(self, offset: int, length: int) -> "_FakeArrowTable":
        return _FakeArrowTable(self.rows[offset : offset + length])

    def append_column(self, field: Any, array: Any) -> "_FakeArrowTable":
        self.columns.append((field, array))
        return self


def _install_fake_pyarrow(monkeypatch: pytest.MonkeyPatch) -> types.SimpleNamespace:
    class _FakeTableAPI:
        @staticmethod
        def from_pylist(rows: list[dict[str, Any]]) -> _FakeArrowTable:
            return _FakeArrowTable(rows)

    fake_pa = types.SimpleNamespace(
        Table=_FakeTableAPI,
        table=lambda data: _FakeArrowTable([]),
        binary=lambda: "binary",
        string=lambda: "string",
        field=lambda name, dtype, metadata=None: (name, dtype, metadata),
        array=lambda values, type=None: (list(values), type),
    )
    monkeypatch.setitem(sys.modules, "pyarrow", fake_pa)
    return fake_pa


def test_iter_arrow_paginates_slices_limit_and_validates(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fake_pyarrow(monkeypatch)
    seen_offsets: list[tuple[int, int]] = []

    def fake_query_arrow(*_args: Any, **opts: Any) -> _FakeArrowTable:
        extra = opts.get("extra_params") or {}
        offset = int(extra["resultOffset"])
        count = int(extra["resultRecordCount"])
        seen_offsets.append((offset, count))
        if offset == 0:
            return _FakeArrowTable([{"id": 1}, {"id": 2}])
        if offset == 2:
            return _FakeArrowTable([{"id": 3}, {"id": 4}])
        return _FakeArrowTable([])

    monkeypatch.setattr(HonuaClient, "query_arrow", fake_query_arrow)

    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(lambda r: httpx.Response(200))) as client:
        batches = list(client.iter_arrow("parcels", 0, where="1=1", page_size=2, limit=3))
        assert [b.num_rows for b in batches] == [2, 1]
        assert seen_offsets == [(0, 2), (2, 1)]

        src_batches = list(client.layer("parcels", 0).iter_arrow(where="1=1", page_size=2))
        assert [b.num_rows for b in src_batches] == [2, 2]

        with pytest.raises(TypeError, match="unexpected keyword argument 'bad_opt'"):
            list(client.iter_arrow("parcels", 0, bad_opt=1))  # type: ignore[call-overload]
        with pytest.raises(ValueError, match="page_size"):
            list(client.iter_arrow("parcels", 0, page_size=0))
        with pytest.raises(ValueError, match="max_pages"):
            list(client.iter_arrow("parcels", 0, max_pages=0))
        with pytest.raises(ValueError, match="limit"):
            list(client.iter_arrow("parcels", 0, limit=0))
        with pytest.raises(ValueError, match="offset"):
            list(client.iter_arrow("parcels", 0, offset=-1))


@pytest.mark.anyio
async def test_async_iter_arrow_paginates(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fake_pyarrow(monkeypatch)

    async def fake_query_arrow(*_args: Any, **opts: Any) -> _FakeArrowTable:
        offset = int((opts.get("extra_params") or {})["resultOffset"])
        if offset == 0:
            return _FakeArrowTable([{"id": 1}, {"id": 2}])
        if offset == 2:
            return _FakeArrowTable([{"id": 3}])
        return _FakeArrowTable([])

    monkeypatch.setattr(AsyncHonuaClient, "query_arrow", fake_query_arrow)

    async with AsyncHonuaClient("https://demo.honua.io", transport=httpx.MockTransport(lambda r: httpx.Response(200))) as client:
        batches = [batch async for batch in client.iter_arrow("parcels", 0, page_size=2)]
        assert [b.num_rows for b in batches] == [2, 1]

        src_batches = [batch async for batch in client.layer("parcels", 0).iter_arrow(page_size=2)]
        assert [b.num_rows for b in src_batches] == [2, 1]


def test_to_arrow_to_polars_to_duckdb_and_missing_extras(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fake_pyarrow(monkeypatch)
    fake_table = _FakeArrowTable([{"id": 1, "island": "Maui"}])
    monkeypatch.setattr(HonuaClient, "query_arrow", lambda self, *a, **kw: fake_table)

    fake_polars = types.SimpleNamespace(from_arrow=lambda tbl: {"polars_rows": tbl.num_rows})
    registered: dict[str, Any] = {}

    class _FakeDuckConn:
        def from_arrow(self, tbl: Any) -> dict[str, Any]:
            return {"duckdb_relation": tbl.num_rows}

        def register(self, name: str, tbl: Any) -> None:
            registered[name] = tbl

        def table(self, name: str) -> dict[str, Any]:
            return {"registered_table": name, "rows": registered[name].num_rows}

    fake_duckdb = _FakeDuckConn()
    monkeypatch.setitem(sys.modules, "polars", fake_polars)
    monkeypatch.setitem(sys.modules, "duckdb", fake_duckdb)

    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(lambda r: httpx.Response(200))) as client:
        src = client.layer("maui-zoning", 2)
        assert src.to_arrow(where="1=1") is fake_table
        assert src.to_polars(where="1=1") == {"polars_rows": 1}
        assert src.to_duckdb(where="1=1") == {"duckdb_relation": 1}
        assert src.to_duckdb(where="1=1", connection=fake_duckdb, table_name="zoning") == {
            "registered_table": "zoning",
            "rows": 1,
        }

    # Test Result -> Arrow fallback path (non-FeatureServer source)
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
    assert len(converted.columns) == 1
    assert result_to_arrow(Result()).num_rows == 0

    # Missing polars / duckdb raise ImportError naming honua-sdk[analytics]
    real_import = builtins.__import__

    def block_analytics(name: str, *args: Any, **kwargs: Any) -> Any:
        if name in {"polars", "duckdb"}:
            raise ImportError(f"No module named {name!r}")
        return real_import(name, *args, **kwargs)

    monkeypatch.delitem(sys.modules, "polars", raising=False)
    monkeypatch.delitem(sys.modules, "duckdb", raising=False)
    monkeypatch.setattr(builtins, "__import__", block_analytics)

    with pytest.raises(ImportError, match="honua-sdk\\[analytics\\]"):
        arrow_to_polars(fake_table)
    with pytest.raises(ImportError, match="honua-sdk\\[analytics\\]"):
        arrow_to_duckdb(fake_table)


@pytest.mark.anyio
async def test_async_source_to_arrow_polars_duckdb(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fake_pyarrow(monkeypatch)
    fake_table = _FakeArrowTable([{"id": 1}])

    async def fake_query_arrow(self: Any, *a: Any, **kw: Any) -> _FakeArrowTable:
        return fake_table

    monkeypatch.setattr(AsyncHonuaClient, "query_arrow", fake_query_arrow)
    monkeypatch.setitem(sys.modules, "polars", types.SimpleNamespace(from_arrow=lambda tbl: {"pl": tbl.num_rows}))
    monkeypatch.setitem(sys.modules, "duckdb", types.SimpleNamespace(from_arrow=lambda tbl: {"ddb": tbl.num_rows}))

    async with AsyncHonuaClient("https://demo.honua.io", transport=httpx.MockTransport(lambda r: httpx.Response(200))) as client:
        src = client.layer("maui-zoning", 2)
        assert await src.to_arrow(where="1=1") is fake_table
        assert await src.to_polars(where="1=1") == {"pl": 1}
        assert await src.to_duckdb(where="1=1") == {"ddb": 1}


def test_grpc_behind_source_sync_query_stream_edits_and_protocol(monkeypatch: pytest.MonkeyPatch) -> None:
    captured_requests: list[Any] = []
    captured_edits: list[Any] = []

    class _FakeSyncGrpcClient:
        def __enter__(self) -> "_FakeSyncGrpcClient":
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def query_features(self, req: Any) -> QueryFeaturesResponse:
            captured_requests.append(req)
            return QueryFeaturesResponse(
                object_id_field_name="OBJECTID",
                fields=[FieldDefinition(name="zone", field_type=FieldType.STRING, length=32, nullable=True)],
                features=[GrpcFeature(id=10, attributes={"zone": "R1"}, geometry={"x": -156.5, "y": 20.8})],
                exceeded_transfer_limit=True,
                count=1,
                extent=GrpcExtent(xmin=-157.0, ymin=20.0, xmax=-156.0, ymax=21.0, spatial_reference=SpatialReference(wkid=4326)),
            )

        def query_features_stream(self, req: Any) -> Any:
            captured_requests.append(req)
            yield FeaturePage(features=[GrpcFeature(id=1, attributes={"zone": "A"}), GrpcFeature(id=2, attributes={"zone": "B"})])
            yield FeaturePage(features=[GrpcFeature(id=3, attributes={"zone": "C"})], is_last_page=True)

        def apply_edits(self, req: Any) -> ApplyEditsResponse:
            captured_edits.append(req)
            return ApplyEditsResponse(
                add_results=[EditResult(object_id=101, success=True)],
                update_results=[EditResult(object_id=102, success=False, error=EditError(code=400, message="bad"))],
                delete_results=[EditResult(object_id=103, success=True)],
            )

    fake_grpc = _FakeSyncGrpcClient()
    monkeypatch.setattr(HonuaClient, "grpc", lambda self, **kw: fake_grpc)

    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(lambda r: httpx.Response(200))) as client:
        src = client.layer("maui-zoning", 2, protocol="grpc", grpc_target="demo.honua.io:8081")
        assert src.protocol() is fake_grpc

        result = src.query(
            Query(
                where="zone = 'R1'",
                out_fields=["zone"],
                bbox=[-157.0, 20.0, -156.0, 21.0],
                order_by=["zone"],
                out_sr="EPSG:4326",
            )
        )
        assert result.protocol == "grpc"
        assert result.exceeded_transfer_limit is True
        assert result.total_count == 1
        assert result.extent is not None and result.extent["spatialReference"] == {"wkid": 4326}
        assert len(result.features) == 1
        assert result.features[0].geometry == {"type": "Point", "coordinates": [-156.5, 20.8]}
        assert captured_requests[0].out_sr.wkid == 4326
        assert captured_requests[0].spatial_filter is not None

        streamed = list(src.stream(where="1=1", limit=2))
        assert [f.id for f in streamed] == [1, 2]

        edit_res = src.apply_edits(
            adds=[{"attributes": {"zone": "R2"}}],
            updates=[{"id": 102, "attributes": {"zone": "R3"}}],
            deletes="103",
            idempotency_key="idem-1",
        )
        assert edit_res.add_results[0].object_id == 101
        assert edit_res.update_results[0].error == {"code": 400, "message": "bad"}
        assert edit_res.delete_results[0].object_id == 103
        assert captured_edits[0].idempotency_key == "idem-1"

        with pytest.raises(ValueError, match="cql_filter"):
            src.query(cql_filter="zone = 'R1'")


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

    async with AsyncHonuaClient("https://demo.honua.io", transport=httpx.MockTransport(lambda r: httpx.Response(200))) as client:
        src = client.layer("maui-zoning", 2, protocol="grpc")
        res = await src.query(where="1=1")
        assert len(res.features) == 1
        assert res.features[0].id == 20

        streamed = [f async for f in src.stream(where="1=1")]
        assert [f.id for f in streamed] == [21]

        edit_res = await src.apply_edits(adds=[{"attributes": {"zone": "C2"}}])
        assert edit_res.all_succeeded is True


def test_notebook_repr_html_escapes_xss_on_source_result_and_layer_schema() -> None:
    xss = '<script>alert("xss")</script>'
    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(lambda r: httpx.Response(200))) as client:
        src = client.source(
            SourceDescriptor(
                id=xss,
                protocol="geoservices-feature-service",
                locator=SourceLocator(service_id=xss, layer_id=2),
            )
        )
        src_html = src._repr_html_()
        assert "<script>" not in src_html
        assert "&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;" in src_html
        assert "geoservices-feature-service" in src_html

    res = Result(
        features=tuple(
            QueryFeature(
                id=i,
                properties={xss: f"val-{i}-{xss}"},
                geometry={"type": "Point", "coordinates": [0, 0]},
            )
            for i in range(7)
        ),
        protocol="geoservices-feature-service",
        source_id=xss,
        total_count=7,
        exceeded_transfer_limit=True,
    )
    res_html = res._repr_html_()
    assert "<script>" not in res_html
    assert "&lt;script&gt;" in res_html
    assert "more feature(s)" in res_html
    assert "truncated" in res_html
    assert "No features returned." in Result()._repr_html_()

    schema = LayerSchema(
        name=xss,
        layer_id=2,
        geometry_type="Polygon",
        srid=4326,
        object_id_field="OBJECTID",
        extent=Extent(xmin=-157.0, ymin=20.0, xmax=-156.0, ymax=21.0, srid=4326),
        fields=(Field(name=xss, type="esriFieldTypeString", alias=xss, nullable=False),),
    )
    schema_html = schema._repr_html_()
    assert "<script>" not in schema_html
    assert "&lt;script&gt;" in schema_html
    assert "EPSG:4326" in schema_html


def test_notebook_explore_lonboard_geopandas_fallback_and_missing_viz(monkeypatch: pytest.MonkeyPatch) -> None:
    class _FakeGdf:
        def explore(self, **kwargs: Any) -> dict[str, Any]:
            return {"backend": "geopandas", "kwargs": kwargs}

    fake_gdf = _FakeGdf()
    monkeypatch.setattr("honua_sdk.models._query.Result.to_geodataframe", lambda self, **kw: fake_gdf)

    fake_lonboard = types.SimpleNamespace(viz=lambda gdf, **kw: {"backend": "lonboard", "gdf": gdf, "kwargs": kw})
    monkeypatch.setitem(sys.modules, "lonboard", fake_lonboard)

    result = Result(features=(QueryFeature(id=1, properties={"name": "A"}),))
    assert result.explore(zoom=10) == {"backend": "lonboard", "gdf": fake_gdf, "kwargs": {"zoom": 10}}
    assert result.explore(renderer="geopandas", column="name") == {"backend": "geopandas", "kwargs": {"column": "name"}}
    with pytest.raises(ValueError, match="Unsupported explore renderer"):
        result.explore(renderer="unknown")

    # Source.explore() splits query kwargs from viz kwargs
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"features": [{"attributes": {"OBJECTID": 1, "name": "A"}}]})

    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(handler)) as client:
        widget = client.layer("maui-zoning", 2).explore(where="1=1", zoom=8)
        assert widget["backend"] == "lonboard"
        assert widget["kwargs"] == {"zoom": 8}

    # Auto falls back to geopandas.explore() when lonboard is absent
    real_import = builtins.__import__

    def block_lonboard(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "lonboard":
            raise ImportError("No module named 'lonboard'")
        return real_import(name, *args, **kwargs)

    monkeypatch.delitem(sys.modules, "lonboard", raising=False)
    monkeypatch.setattr(builtins, "__import__", block_lonboard)
    assert result.explore(column="name") == {"backend": "geopandas", "kwargs": {"column": "name"}}

    with pytest.raises(ImportError, match="honua-sdk\\[viz\\]"):
        result.explore(renderer="lonboard")

    # When gdf.explore() also raises ImportError (e.g. missing folium), name honua-sdk[viz]
    monkeypatch.setattr(_FakeGdf, "explore", lambda self, **kw: (_ for _ in ()).throw(ImportError("missing folium")))
    with pytest.raises(ImportError, match="honua-sdk\\[viz\\]"):
        result.explore()


@pytest.mark.anyio
async def test_async_source_explore(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_gdf = types.SimpleNamespace(explore=lambda **kw: {"backend": "geopandas", "kw": kw})
    monkeypatch.setattr("honua_sdk.models._query.Result.to_geodataframe", lambda self, **kw: fake_gdf)
    monkeypatch.setitem(sys.modules, "lonboard", types.SimpleNamespace(viz=lambda gdf, **kw: {"backend": "lonboard", "kw": kw}))

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"features": [{"attributes": {"OBJECTID": 1}}]})

    async with AsyncHonuaClient("https://demo.honua.io", transport=httpx.MockTransport(handler)) as client:
        widget = await client.layer("maui-zoning", 2).explore(where="1=1", color="blue")
        assert widget == {"backend": "lonboard", "kw": {"color": "blue"}}
