"""Unit tests for Wave 1 native-first DX improvements."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient, async_connect
from honua_sdk._geoprocessing_chain import AsyncGeoprocessingChain, GeoprocessingChain, initial_chain_state
from honua_sdk._geoprocessing_lifecycle import ExecutionOptions, WaitOptions
from honua_sdk.geoprocessing import GeoprocessingJob, LayerReference
from honua_sdk.grpc import (
    ApplyEditsRequest,
    AsyncHonuaGrpcClient,
    Extent,
    Feature,
    FeaturePage,
    FieldDefinition,
    FieldType,
    GeometryType,
    HonuaGrpcAsyncClient,
    HonuaGrpcClient,
    QueryFeaturesResponse,
    SpatialReference,
)
from honua_sdk.grpc._edits import to_proto_edits


def test_grpc_channel_is_pooled_and_closed_with_sync_client() -> None:
    fake_channel = MagicMock()
    with (
        patch("honua_sdk.grpc._client.grpc.secure_channel", return_value=fake_channel) as mock_secure,
        patch("honua_sdk.grpc._client.grpc.ssl_channel_credentials", return_value=object()),
        patch("honua_sdk.grpc._generated.geospatial.v1.feature_service_pb2_grpc.FeatureServiceStub"),
    ):
        with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(lambda r: httpx.Response(200))) as c:
            g1 = c.grpc()
            g2 = c.grpc()
            assert g1._channel is g2._channel
            assert mock_secure.call_count == 1
            g1.close()
            assert fake_channel.close.call_count == 0
            clone = c.with_options(timeout=60.0)
            g3 = clone.grpc()
            assert g3._channel is g1._channel
            clone.close()
            assert fake_channel.close.call_count == 0
        assert fake_channel.close.call_count == 1


@pytest.mark.anyio
async def test_grpc_channel_is_pooled_and_closed_with_async_client() -> None:
    fake_channel = MagicMock()
    fake_channel.close = AsyncMock()
    with (
        patch("honua_sdk.grpc._client.grpc.aio.secure_channel", return_value=fake_channel) as mock_secure,
        patch("honua_sdk.grpc._client.grpc.ssl_channel_credentials", return_value=object()),
        patch("honua_sdk.grpc._generated.geospatial.v1.feature_service_pb2_grpc.FeatureServiceStub"),
    ):
        async with AsyncHonuaClient(
            "https://demo.honua.io", transport=httpx.MockTransport(lambda r: httpx.Response(200))
        ) as c:
            g1 = c.grpc()
            g2 = c.grpc()
            assert g1._channel is g2._channel
            assert mock_secure.call_count == 1
            await g1.close()
            assert fake_channel.close.await_count == 0
        assert fake_channel.close.await_count == 1


def test_grpc_alias_and_auth_validation() -> None:
    assert AsyncHonuaGrpcClient is HonuaGrpcAsyncClient
    with pytest.raises(ValueError, match="insecure=True"):
        HonuaGrpcClient("localhost:50051", credentials=object(), insecure=True)  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="Unexpected keyword argument"):
        HonuaGrpcClient("localhost:50051", insecure=True, unknown_kw="x")  # type: ignore[call-overload]


def test_grpc_apply_edits_accepts_geojson_and_geo_interface() -> None:
    @dataclass
    class _ShapeProxy:
        __geo_interface__: dict[str, Any]

    point_req = ApplyEditsRequest(
        service_id="parks",
        layer_id=0,
        adds=[
            Feature(id=1, attributes={"name": "A"}, geometry={"type": "Point", "coordinates": [-122.4, 37.8, 12.0]}),
            Feature(
                id=2,
                attributes={"name": "B"},
                geometry=_ShapeProxy({"type": "LineString", "coordinates": [[0.0, 0.0], [1.0, 1.0]]}),
            ),
            Feature(
                id=3,
                attributes={"name": "C"},
                geometry={"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]},
            ),
        ],
    )
    proto = to_proto_edits(point_req)
    assert proto.adds[0].geometry.point.x == -122.4
    assert proto.adds[0].geometry.point.z == 12.0
    assert len(proto.adds[1].geometry.polyline.paths) == 1
    assert len(proto.adds[2].geometry.polygon.rings) == 1


def test_grpc_apply_edits_rejects_holes_and_multipolygon() -> None:
    hole_poly = ApplyEditsRequest(
        service_id="parks",
        adds=[
            Feature(
                geometry={
                    "type": "Polygon",
                    "coordinates": [[[0, 0], [4, 0], [4, 4], [0, 0]], [[1, 1], [2, 1], [2, 2], [1, 1]]],
                }
            )
        ],
    )
    with pytest.raises(ValueError, match="single-ring"):
        to_proto_edits(hole_poly)

    multi_poly = ApplyEditsRequest(
        service_id="parks",
        adds=[Feature(geometry={"type": "MultiPolygon", "coordinates": [[[[0, 0], [1, 0], [1, 1], [0, 0]]]]})],
    )
    with pytest.raises(ValueError, match="single-ring"):
        to_proto_edits(multi_poly)


def test_grpc_source_schema_and_arrow_iter_sync(monkeypatch: pytest.MonkeyPatch) -> None:
    class _FakeGrpc:
        def __enter__(self) -> "_FakeGrpc":
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def query_features(self, req: Any) -> QueryFeaturesResponse:
            return QueryFeaturesResponse(
                object_id_field_name="OBJECTID",
                geometry_type=GeometryType.POINT,
                spatial_reference=SpatialReference(wkid=4326),
                fields=[FieldDefinition(name="zone", field_type=FieldType.STRING, length=32, nullable=True)],
                features=[Feature(id=1, attributes={"zone": "R1"}, geometry={"x": -156.5, "y": 20.8})],
                extent=Extent(xmin=-157.0, ymin=20.0, xmax=-156.0, ymax=21.0, spatial_reference=SpatialReference(wkid=4326)),
                count=1,
            )

        def query_features_stream(self, req: Any) -> Any:
            yield FeaturePage(
                object_id_field_name="OBJECTID",
                features=[Feature(id=1, attributes={"zone": "R1"}, geometry={"x": -156.5, "y": 20.8})],
                is_last_page=True,
            )

    monkeypatch.setattr(HonuaClient, "grpc", lambda self, **kw: _FakeGrpc())
    monkeypatch.setattr("honua_sdk.arrow.result_to_arrow", lambda res: {"rows": len(res.features)})
    monkeypatch.setattr("honua_sdk.arrow.arrow_to_polars", lambda tbl: {"polars_rows": tbl["rows"]})
    monkeypatch.setattr("honua_sdk.arrow.arrow_to_duckdb", lambda tbl, **kw: {"duckdb_rows": tbl["rows"]})
    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(lambda r: httpx.Response(200))) as client:
        src = client.layer("maui-zoning", 2, protocol="grpc")
        schema = src.schema()
        assert schema.geometry_type == "Point" and schema.srid == 4326 and schema.fields[0].name == "zone"
        assert src.to_arrow(where="1=1") == {"rows": 1}
        assert src.to_polars(where="1=1") == {"polars_rows": 1}
        assert src.to_duckdb(where="1=1") == {"duckdb_rows": 1}
        assert list(src.iter_arrow(where="1=1", idempotency_key="idem-1")) == [{"rows": 1}]


@pytest.mark.anyio
async def test_grpc_source_schema_and_arrow_iter_async(monkeypatch: pytest.MonkeyPatch) -> None:
    class _FakeAsyncGrpc:
        async def __aenter__(self) -> "_FakeAsyncGrpc":
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        async def query_features(self, req: Any) -> QueryFeaturesResponse:
            return QueryFeaturesResponse(
                object_id_field_name="OID",
                geometry_type=GeometryType.POLYGON,
                spatial_reference=SpatialReference(wkid=4326),
                fields=[FieldDefinition(name="zone", field_type=FieldType.STRING)],
                features=[Feature(id=2, attributes={"zone": "C1"}, geometry={"x": 1.0, "y": 2.0})],
                count=1,
            )

        async def query_features_stream(self, req: Any) -> Any:
            yield FeaturePage(
                object_id_field_name="OID",
                features=[Feature(id=2, attributes={"zone": "C1"}, geometry={"x": 1.0, "y": 2.0})],
                is_last_page=True,
            )

    monkeypatch.setattr(AsyncHonuaClient, "grpc", lambda self, **kw: _FakeAsyncGrpc())
    monkeypatch.setattr("honua_sdk.arrow.result_to_arrow", lambda res: {"rows": len(res.features)})
    async with AsyncHonuaClient(
        "https://demo.honua.io", transport=httpx.MockTransport(lambda r: httpx.Response(200))
    ) as client:
        src = client.layer("maui-zoning", 2, protocol="grpc")
        schema = await src.schema()
        assert schema.geometry_type == "Polygon" and schema.srid == 4326
        assert await src.to_arrow(where="1=1") == {"rows": 1}
        assert [b async for b in src.iter_arrow(where="1=1")] == [{"rows": 1}]


@pytest.mark.anyio
async def test_async_connect_works_as_context_manager_and_awaitable() -> None:
    transport = httpx.MockTransport(lambda r: httpx.Response(200, json={"protocols": ["grpc"]}))
    async with async_connect("https://demo.honua.io", transport=transport) as client:
        assert isinstance(client, AsyncHonuaClient)
        assert not client._client.is_closed
    assert client._client.is_closed

    direct = await async_connect("https://demo.honua.io", transport=transport)
    assert isinstance(direct, AsyncHonuaClient)
    await direct.close()
    assert direct._client.is_closed

    task = asyncio.create_task(async_connect("https://demo.honua.io", transport=transport))
    from_task = await task
    assert isinstance(from_task, AsyncHonuaClient)
    await from_task.close()


def test_geoprocessing_chain_run_timeout_and_dismiss_on_cancel_sync() -> None:
    dismissed: list[str] = []
    waits: list[WaitOptions] = []

    class _FakeGp:
        def _ensure_succeeded(self, terminal: GeoprocessingJob, opts: ExecutionOptions) -> GeoprocessingJob:
            return terminal

        def submit_request(self, process_id: str, inputs: Any, options: Any = None) -> GeoprocessingJob:
            return GeoprocessingJob(job_id="job-1", status="running", process_id=process_id)

        def wait_for_job(self, job: GeoprocessingJob | str, options: WaitOptions | None = None) -> GeoprocessingJob:
            assert options is not None
            waits.append(options)
            raise KeyboardInterrupt

        def dismiss(self, job_id: str) -> None:
            dismissed.append(job_id)

        def results(self, job_id: Any) -> dict[str, Any]:
            return {}

    chain = GeoprocessingChain(_FakeGp(), initial_chain_state(LayerReference.from_catalog_layer(42), None)).buffer(10)
    with pytest.raises(ValueError, match="positive"):
        chain.run(timeout=0)
    with pytest.raises(KeyboardInterrupt):
        chain.run(timeout=5.0, dismiss_on_cancel=True)
    assert dismissed == ["job-1"]
    assert waits[0].timeout is not None and waits[0].timeout <= 5.0
    assert waits[0].dismiss_on_timeout is True


@pytest.mark.anyio
async def test_geoprocessing_chain_run_dismiss_on_cancel_async() -> None:
    dismissed: list[str] = []

    class _FakeAsyncGp:
        def _ensure_succeeded(self, terminal: GeoprocessingJob, opts: ExecutionOptions) -> GeoprocessingJob:
            return terminal

        async def submit_request(self, process_id: str, inputs: Any, options: Any = None) -> GeoprocessingJob:
            return GeoprocessingJob(job_id="async-job-1", status="running", process_id=process_id)

        async def wait_for_job(self, job: GeoprocessingJob | str, options: WaitOptions | None = None) -> GeoprocessingJob:
            raise asyncio.CancelledError

        async def dismiss(self, job_id: str) -> None:
            dismissed.append(job_id)

        async def results(self, job_id: Any) -> dict[str, Any]:
            return {}

    chain = AsyncGeoprocessingChain(
        _FakeAsyncGp(), initial_chain_state(LayerReference.from_catalog_layer(42), None)
    ).buffer(10)
    with pytest.raises(asyncio.CancelledError):
        await chain.run(timeout=5.0, dismiss_on_cancel=True)
    assert dismissed == ["async-job-1"]


def test_geoprocessing_chain_dismiss_error_never_masks_cancel_sync() -> None:
    class _FailingDismissGp:
        def _ensure_succeeded(self, terminal: GeoprocessingJob, opts: ExecutionOptions) -> GeoprocessingJob:
            return terminal

        def submit_request(self, process_id: str, inputs: Any, options: Any = None) -> GeoprocessingJob:
            return GeoprocessingJob(job_id="job-err", status="running", process_id=process_id)

        def wait_for_job(self, job: GeoprocessingJob | str, options: WaitOptions | None = None) -> GeoprocessingJob:
            raise KeyboardInterrupt

        def dismiss(self, job_id: str) -> None:
            raise RuntimeError("dismiss failed")

        def results(self, job_id: Any) -> dict[str, Any]:
            return {}

    chain = GeoprocessingChain(_FailingDismissGp(), initial_chain_state(LayerReference.from_catalog_layer(42), None)).buffer(10)
    with pytest.raises(KeyboardInterrupt):
        chain.run(dismiss_on_cancel=True)


@pytest.mark.anyio
async def test_geoprocessing_chain_dismiss_error_never_masks_cancel_async() -> None:
    class _FailingDismissAsyncGp:
        def _ensure_succeeded(self, terminal: GeoprocessingJob, opts: ExecutionOptions) -> GeoprocessingJob:
            return terminal

        async def submit_request(self, process_id: str, inputs: Any, options: Any = None) -> GeoprocessingJob:
            return GeoprocessingJob(job_id="async-err", status="running", process_id=process_id)

        async def wait_for_job(self, job: GeoprocessingJob | str, options: WaitOptions | None = None) -> GeoprocessingJob:
            raise asyncio.CancelledError

        async def dismiss(self, job_id: str) -> None:
            raise RuntimeError("dismiss failed")

        async def results(self, job_id: Any) -> dict[str, Any]:
            return {}

    chain = AsyncGeoprocessingChain(
        _FailingDismissAsyncGp(), initial_chain_state(LayerReference.from_catalog_layer(42), None)
    ).buffer(10)
    with pytest.raises(asyncio.CancelledError):
        await chain.run(dismiss_on_cancel=True)


def test_grpc_channel_pool_closes_all_channels_when_one_raises() -> None:
    ch1 = MagicMock()
    ch1.close.side_effect = RuntimeError("ch1 close failed")
    ch2 = MagicMock()
    with (
        patch("honua_sdk.grpc._client.grpc.secure_channel", side_effect=[ch1, ch2]),
        patch("honua_sdk.grpc._client.grpc.ssl_channel_credentials", return_value=object()),
        patch("honua_sdk.grpc._generated.geospatial.v1.feature_service_pb2_grpc.FeatureServiceStub"),
    ):
        client = HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(lambda r: httpx.Response(200)))
        client.grpc(target="demo.honua.io:443")
        client.grpc(target="demo.honua.io:8443")
        with pytest.raises(RuntimeError, match="ch1 close failed"):
            client.close()
        assert ch1.close.call_count == 1
        assert ch2.close.call_count == 1


def test_grpc_channel_pool_shared_when_clone_opens_before_parent() -> None:
    fake_channel = MagicMock()
    with (
        patch("honua_sdk.grpc._client.grpc.secure_channel", return_value=fake_channel) as mock_secure,
        patch("honua_sdk.grpc._client.grpc.ssl_channel_credentials", return_value=object()),
        patch("honua_sdk.grpc._generated.geospatial.v1.feature_service_pb2_grpc.FeatureServiceStub"),
    ):
        with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(lambda r: httpx.Response(200))) as c:
            clone = c.with_options(timeout=60.0)
            g1 = clone.grpc()
            g2 = c.grpc()
            assert g1._channel is g2._channel
            assert mock_secure.call_count == 1
            clone.close()
            assert fake_channel.close.call_count == 0
        assert fake_channel.close.call_count == 1


def test_grpc_iter_arrow_enforces_max_pages(monkeypatch: pytest.MonkeyPatch) -> None:
    class _ThreePageGrpc:
        def __enter__(self) -> "_ThreePageGrpc":
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def query_features_stream(self, req: Any) -> Any:
            for idx in range(3):
                yield FeaturePage(features=[Feature(id=idx, attributes={"n": idx})], is_last_page=(idx == 2))

    monkeypatch.setattr(HonuaClient, "grpc", lambda self, **kw: _ThreePageGrpc())
    monkeypatch.setattr("honua_sdk.arrow.result_to_arrow", lambda res: res.features[0].id)
    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(lambda r: httpx.Response(200))) as client:
        src = client.layer("parcels", 0, protocol="grpc")
        assert list(src.iter_arrow(max_pages=1)) == [0]
        assert list(src.iter_arrow(max_pages=2)) == [0, 1]


def test_geoprocessing_chain_charges_submission_time_to_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [100.0]
    monkeypatch.setattr("honua_sdk._geoprocessing_chain.time.monotonic", lambda: clock[0])
    seen_waits: list[WaitOptions] = []

    class _SlowSubmitGp:
        def _ensure_succeeded(self, terminal: GeoprocessingJob, opts: ExecutionOptions) -> GeoprocessingJob:
            return terminal

        def submit_request(self, process_id: str, inputs: Any, options: Any = None) -> GeoprocessingJob:
            clock[0] += 8.0
            return GeoprocessingJob(job_id="j1", status="running", process_id=process_id)

        def wait_for_job(self, job: GeoprocessingJob | str, options: WaitOptions | None = None) -> GeoprocessingJob:
            assert options is not None
            seen_waits.append(options)
            return GeoprocessingJob(job_id="j1", status="successful", process_id="analytics.buffer-aggregate")

        def results(self, job_id: Any) -> dict[str, Any]:
            return {"ok": True}

    chain = GeoprocessingChain(_SlowSubmitGp(), initial_chain_state(LayerReference.from_catalog_layer(42), None)).buffer(10)
    chain.run(timeout=10.0)
    assert seen_waits[0].timeout == pytest.approx(2.0)
