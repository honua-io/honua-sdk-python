"""Tests for fluent vector geoprocessing helpers, chain builders, and typed process discovery."""

from __future__ import annotations

import base64
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk.errors import HonuaError
from honua_sdk.geoprocessing import (
    ArtifactReference,
    AsyncGeoprocessingChain,
    BufferOptions,
    ChainOptions,
    CrsReference,
    DissolveOptions,
    ExecutionOptions,
    GeoprocessingChain,
    GeoprocessingJobError,
    LayerDestination,
    LayerReference,
    ProcessDescription,
    ProcessSummary,
    SubmissionOptions,
    WaitOptions,
)
from honua_sdk._geoprocessing_fluent import _AsyncFluentGeoprocessingMixin, _SyncFluentGeoprocessingMixin
from honua_sdk._geoprocessing_inputs import (
    build_buffer_inputs,
    build_dissolve_inputs,
    coerce_layer_input,
    coerce_overlay_input,
    format_fields,
    format_number,
)

SAMPLE_FC: dict[str, Any] = {
    "type": "FeatureCollection",
    "features": [{"type": "Feature", "properties": {"zone": "A"}, "geometry": {"type": "Point", "coordinates": [0, 0]}}],
}


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _data_uri(payload: Mapping[str, Any], media: str = "application/geo+json") -> str:
    encoded = base64.b64encode(json.dumps(payload).encode("utf-8")).decode("ascii")
    return f"data:{media};base64,{encoded}"


@dataclass
class _MockFluentGpServer:
    fail_process: str | None = None
    calls: list[tuple[str, dict[str, Any], str | None]] = field(default_factory=list)
    jobs: dict[str, tuple[str, dict[str, Any]]] = field(default_factory=dict)

    def _handle_execute(self, request: httpx.Request) -> httpx.Response:
        pid = request.url.path.split("/")[-2]
        inputs = json.loads(request.content)["inputs"]
        self.calls.append((pid, inputs, request.headers.get("Idempotency-Key")))
        job_id = f"job-{len(self.jobs) + 1}"
        result: dict[str, Any]
        if pid == "sink.honua-layer":
            receipt = {
                "processId": "sink.honua-layer",
                "schema": inputs.get("schema", "public"),
                "layer": inputs["layer"],
                "loadMode": inputs.get("loadMode", "append").title(),
                "batchId": job_id,
                "committed": True,
                "featuresWritten": 3,
                "featuresRejected": 0,
            }
            result = {"outputFeatureLayer": {"kind": "FeatureLayer", "href": _data_uri(receipt, "application/json")}}
        elif pid == "stats.summary":
            result = {"totalArea": 42.5, "count": 7}
        else:
            result = {"outputFeatureLayer": {"kind": "FeatureLayer", "href": _data_uri(SAMPLE_FC)}}
        self.jobs[job_id] = (pid, result)
        return httpx.Response(201, json={"jobID": job_id, "status": "accepted", "processID": pid})

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/ogc/processes/processes":
            return httpx.Response(
                200,
                json={
                    "processes": [
                        {
                            "id": "analytics.buffer-aggregate",
                            "title": "Buffer Aggregate",
                            "version": "1.0.0",
                            "jobControlOptions": ["async-execute"],
                            "outputTransmission": ["value", "reference"],
                        },
                        {"id": "overlay.clip", "title": "Clip"},
                    ]
                },
            )
        if path.startswith("/ogc/processes/processes/") and not path.endswith("/execution"):
            pid = path.rsplit("/", 1)[-1]
            return httpx.Response(
                200,
                json={
                    "id": pid,
                    "title": "Buffer Aggregate",
                    "description": "Buffers vector layers",
                    "version": "1.0.0",
                    "jobControlOptions": ["async-execute"],
                    "inputs": {"distance": {"title": "Distance"}, "unit": {"title": "Unit"}},
                    "outputs": {"outputFeatureLayer": {"title": "Output"}},
                },
            )
        if request.method == "POST" and path.endswith("/execution"):
            return self._handle_execute(request)
        if path.endswith("/results"):
            return httpx.Response(200, json=self.jobs[path.split("/")[-2]][1])
        if path.startswith("/ogc/processes/jobs/"):
            job_id = path.rsplit("/", 1)[-1]
            pid = self.jobs[job_id][0]
            status = "failed" if pid == self.fail_process else "successful"
            return httpx.Response(200, json={"jobID": job_id, "status": status, "processID": pid})
        raise AssertionError(f"Unexpected request: {request.method} {path}")


def test_typed_process_discovery_sync_and_validation() -> None:
    server = _MockFluentGpServer()
    with HonuaClient("https://gp.example.test", transport=httpx.MockTransport(server.handle)) as client:
        gp = client.geoprocessing()
        summaries = gp.list_processes()
        desc = gp.describe_process("analytics.buffer-aggregate")

    assert [item.id for item in summaries] == ["analytics.buffer-aggregate", "overlay.clip"]
    assert isinstance(summaries[0], ProcessSummary)
    assert summaries[0].job_control_options == ("async-execute",)
    assert summaries[0].output_transmission == ("value", "reference")
    assert summaries[0].raw["title"] == "Buffer Aggregate"
    assert isinstance(desc, ProcessDescription)
    assert desc.input_names == ("distance", "unit")
    assert desc.output_names == ("outputFeatureLayer",)
    assert desc.raw["description"] == "Buffers vector layers"

    with pytest.raises(HonuaError, match="missing a non-empty 'id'"):
        ProcessSummary.from_dict({"title": "No id"})


@pytest.mark.anyio
async def test_typed_process_discovery_async() -> None:
    server = _MockFluentGpServer()
    async with AsyncHonuaClient("https://gp.example.test", transport=httpx.MockTransport(server.handle)) as client:
        gp = client.geoprocessing()
        summaries = await gp.list_processes()
        desc = await gp.describe_process("analytics.buffer-aggregate")

    assert len(summaries) == 2 and desc.id == "analytics.buffer-aggregate"


def test_single_step_fluent_vector_helpers_sync() -> None:
    server = _MockFluentGpServer()
    fast = ExecutionOptions(wait=WaitOptions(poll_interval=0.0, timeout=5.0))
    with HonuaClient("https://gp.example.test", transport=httpx.MockTransport(server.handle)) as client:
        gp = client.geoprocessing()
        r_buf = gp.buffer(
            4,
            125.0,
            BufferOptions(unit="feet", dissolve=True, group_by_fields=("zone", "county"), execution=fast),
        )
        gp.clip(r_buf, SAMPLE_FC, fast)
        gp.dissolve(SAMPLE_FC, fields=["zone"], options=DissolveOptions(unit="kilometers", execution=fast))
        gp.intersect(SAMPLE_FC, LayerReference.from_geojson(SAMPLE_FC), fast)
        gp.union(SAMPLE_FC, ArtifactReference(uri="honua-feature-stream:u1"), fast)
        gp.erase(SAMPLE_FC, r_buf, fast)

    assert [call[0] for call in server.calls] == [
        "analytics.buffer-aggregate",
        "overlay.clip",
        "analytics.buffer-aggregate-managed",
        "overlay.intersect",
        "overlay.union",
        "overlay.erase",
    ]
    assert server.calls[0][1] == {
        "layerId": "4",
        "distance": "125",
        "unit": "feet",
        "dissolve": "true",
        "groupByFields": "zone,county",
    }
    assert server.calls[1][1]["clip"].startswith("data:application/geo+json;base64,")
    assert server.calls[2][1]["distance"] == "0" and server.calls[2][1]["groupByFields"] == "zone"
    assert server.calls[4][1]["overlay"] == "honua-feature-stream:u1"
    assert server.calls[5][1]["erase"].startswith("data:application/geo+json;base64,")


@pytest.mark.anyio
async def test_single_step_fluent_vector_helpers_async() -> None:
    server = _MockFluentGpServer()
    fast = ExecutionOptions(wait=WaitOptions(poll_interval=0.0, timeout=5.0))
    async with AsyncHonuaClient("https://gp.example.test", transport=httpx.MockTransport(server.handle)) as client:
        gp = client.geoprocessing()
        res = await gp.buffer(2, 12.5, BufferOptions(execution=fast))
        await gp.clip(res, SAMPLE_FC, fast)
        await gp.dissolve(res, fields="zone", options=DissolveOptions(execution=fast))
        await gp.intersect(res, SAMPLE_FC, fast)
        await gp.union(res, SAMPLE_FC, fast)
        await gp.erase(res, SAMPLE_FC, fast)

    assert len(server.calls) == 6
    assert server.calls[0][1]["distance"] == "12.5" and server.calls[0][1]["dissolve"] == "false"


def test_fluent_chain_sync_persist_and_immutability() -> None:
    server = _MockFluentGpServer()
    opts = ChainOptions(crs=CrsReference.from_epsg(3857), wait=WaitOptions(poll_interval=0.0), idempotency_prefix="p1")
    with HonuaClient("https://gp.example.test", transport=httpx.MockTransport(server.handle)) as client:
        gp = client.geoprocessing()
        base = gp.chain(1, opts).buffer(100.0, unit="meters")
        assert isinstance(base, GeoprocessingChain)
        branch_a = base.clip(SAMPLE_FC).dissolve(fields=["zone"]).persist(layer="parcels_out")
        branch_b = (
            base.intersect(SAMPLE_FC)
            .union(SAMPLE_FC)
            .erase(SAMPLE_FC)
            .step("geometry.make-valid", {"strict": "true"})
            .persist(LayerDestination(layer="other_out", target_srid=3857, load_mode="replace"))
        )
        res_a = branch_a.run()
        res_b = branch_b.run()

    assert len(res_a.steps) == 4
    assert res_a.sink_receipt is not None and res_a.sink_receipt.layer == "parcels_out"
    assert res_a.last_job.job_id == res_a.job_ids[-1]
    assert server.calls[0][2] == "p1-1-buffer"
    assert server.calls[3][1]["targetSrid"] == "3857"
    assert len(res_b.steps) == 6
    assert res_b.sink_receipt is not None and res_b.sink_receipt.layer == "other_out"


@pytest.mark.anyio
async def test_fluent_chain_async_and_failure_handling() -> None:
    server = _MockFluentGpServer()
    opts = ChainOptions(
        crs=CrsReference.from_epsg(3857),
        wait=WaitOptions(poll_interval=0.0),
        execution=ExecutionOptions(submission=SubmissionOptions(idempotency_key="fixed"), wait=WaitOptions(poll_interval=0.0)),
    )
    async with AsyncHonuaClient("https://gp.example.test", transport=httpx.MockTransport(server.handle)) as client:
        gp = client.geoprocessing()
        explicit_clip = ExecutionOptions(
            submission=SubmissionOptions(idempotency_key="explicit-clip"), wait=WaitOptions(poll_interval=0.0)
        )
        chain = (
            gp.chain(1, opts)
            .buffer(50.0, options=BufferOptions(group_by_fields=["zone"]))
            .clip(SAMPLE_FC, options=explicit_clip)
            .persist(layer="out")
        )
        assert isinstance(chain, AsyncGeoprocessingChain)
        outcome = await chain.run()

    assert outcome.sink_receipt is not None and outcome.sink_receipt.committed is True
    assert [call[2] for call in server.calls] == ["fixed-1-buffer", "explicit-clip", "fixed-3-persist"]

    with pytest.raises(ValueError, match="not both"):
        ChainOptions(
            idempotency_prefix="p",
            execution=ExecutionOptions(submission=SubmissionOptions(idempotency_key="k")),
        )

    failing = _MockFluentGpServer(fail_process="overlay.clip")
    async with AsyncHonuaClient("https://gp.example.test", transport=httpx.MockTransport(failing.handle)) as client:
        with pytest.raises(GeoprocessingJobError):
            await client.geoprocessing().chain(SAMPLE_FC, ChainOptions(wait=WaitOptions(poll_interval=0.0))).clip(SAMPLE_FC).run()


def test_chain_rejects_conflicting_crs_between_layer_and_options() -> None:
    layer_4326 = LayerReference.from_catalog_layer(1, output_crs=CrsReference.from_epsg(4326))
    with HonuaClient("https://gp.example.test", transport=httpx.MockTransport(lambda _: httpx.Response(200))) as client:
        gp = client.geoprocessing()
        with pytest.raises(ValueError, match="conflicts with input LayerReference CRS"):
            gp.chain(layer_4326, ChainOptions(crs=CrsReference.from_epsg(3857)))
        same = gp.chain(layer_4326, ChainOptions(crs=CrsReference.from_epsg(4326)))
        assert same._state.crs == CrsReference.from_epsg(4326)


def test_fluent_coercion_and_validation_edge_cases() -> None:
    assert format_number(10, "d") == "10"
    assert format_number(10.0, "d") == "10"
    assert format_number(2.5, "d") == "2.5"
    assert format_fields(None) is None and format_fields("  ") is None and format_fields(["a", " ", "b"]) == "a,b"
    assert coerce_overlay_input("honua-feature-stream:s1") == "honua-feature-stream:s1"
    assert coerce_overlay_input(LayerReference.from_artifact("honua-feature-stream:s2")) == "honua-feature-stream:s2"

    for bad in (True, float("nan"), float("inf")):
        with pytest.raises(ValueError, match="finite number"):
            format_number(bad, "distance")  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="input_layer"):
        coerce_layer_input("bad")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="blank"):
        coerce_overlay_input("   ")
    with pytest.raises(ValueError, match="inlineGeoJson or artifactRef"):
        coerce_overlay_input(LayerReference.from_catalog_layer(1))
    with pytest.raises(TypeError, match="Overlay input"):
        coerce_overlay_input(123)  # type: ignore[arg-type]

    with HonuaClient("https://gp.example.test", transport=httpx.MockTransport(lambda _: httpx.Response(200))) as client:
        gp = client.geoprocessing()
        with pytest.raises(ValueError, match="no steps"):
            gp.chain(1).run()
        with pytest.raises(ValueError, match="either destination or layer"):
            gp.chain(1).persist(LayerDestination(layer="a", target_srid=4326), layer="a")
        with pytest.raises(ValueError, match="requires either"):
            gp.chain(1).persist()
        with pytest.raises(ValueError, match="after persist"):
            gp.chain(1).persist(layer="a").buffer(10.0)


def test_fluent_mixin_sync_async_method_parity() -> None:
    sync_methods = {name for name in vars(_SyncFluentGeoprocessingMixin) if not name.startswith("_")}
    async_methods = {name for name in vars(_AsyncFluentGeoprocessingMixin) if not name.startswith("_")}
    assert sync_methods == async_methods
    assert sync_methods == {
        "list_processes",
        "describe_process",
        "buffer",
        "clip",
        "dissolve",
        "intersect",
        "union",
        "erase",
        "chain",
    }


@pytest.mark.anyio
async def test_example_fluent_vector_chain_helpers_sync_and_async() -> None:
    from examples.geoprocessing_vector_chain import (
        VectorChainConfig,
        run_fluent_vector_chain,
        run_fluent_vector_chain_async,
    )

    config = VectorChainConfig(
        base_url="https://gp.example.test",
        source_layer_id=10,
        clip_aoi=SAMPLE_FC,
        destination=LayerDestination(layer="buffered_zones", target_srid=3857, load_mode="replace"),
        reopen_service_id="buffered_zones",
        reopen_layer_id=0,
        poll_interval=0.0,
        reconnect_timeout=5.0,
    )
    sync_server = _MockFluentGpServer()
    with HonuaClient("https://gp.example.test", transport=httpx.MockTransport(sync_server.handle)) as client:
        sync_out = run_fluent_vector_chain(client.geoprocessing(), config)
    assert sync_out.sink_receipt is not None and sync_out.sink_receipt.committed is True and len(sync_out.steps) == 4

    async_server = _MockFluentGpServer()
    async with AsyncHonuaClient("https://gp.example.test", transport=httpx.MockTransport(async_server.handle)) as client:
        async_out = await run_fluent_vector_chain_async(client.geoprocessing(), config)
    assert async_out.sink_receipt is not None and async_out.sink_receipt.committed is True and len(async_out.steps) == 4


def _decode_geojson_data_uri(uri: str) -> dict[str, Any]:
    prefix = "data:application/geo+json;base64,"
    assert uri.startswith(prefix)
    decoded: dict[str, Any] = json.loads(base64.b64decode(uri[len(prefix) :]).decode("utf-8"))
    return decoded


@pytest.mark.anyio
async def test_overlay_inline_geojson_uses_input_data_uri_sync_and_async() -> None:
    fast = ExecutionOptions(wait=WaitOptions(poll_interval=0.0, timeout=5.0))
    chain_opts = ChainOptions(wait=WaitOptions(poll_interval=0.0))
    crs_layer = LayerReference.from_geojson(SAMPLE_FC, crs=CrsReference.from_epsg(4326))
    server = _MockFluentGpServer()
    with HonuaClient("https://gp.example.test", transport=httpx.MockTransport(server.handle)) as client:
        gp = client.geoprocessing()
        gp.clip(crs_layer, SAMPLE_FC, fast)
        gp.intersect(SAMPLE_FC, SAMPLE_FC, fast)
        gp.union(SAMPLE_FC, SAMPLE_FC, fast)
        gp.erase(SAMPLE_FC, SAMPLE_FC, fast)
        gp.chain(SAMPLE_FC, chain_opts).clip(SAMPLE_FC).run()

    assert len(server.calls) == 5
    for _, inputs, _ in server.calls:
        assert "inputGeoJson" not in inputs
        assert _decode_geojson_data_uri(inputs["input"]) == SAMPLE_FC
    assert server.calls[0][1]["sourceCrs"] == "EPSG:4326"

    async_server = _MockFluentGpServer()
    async with AsyncHonuaClient("https://gp.example.test", transport=httpx.MockTransport(async_server.handle)) as client:
        gp_async = client.geoprocessing()
        await gp_async.erase(SAMPLE_FC, SAMPLE_FC, fast)
        await gp_async.chain(SAMPLE_FC, chain_opts).intersect(SAMPLE_FC).run()

    for _, inputs, _ in async_server.calls:
        assert "inputGeoJson" not in inputs
        assert _decode_geojson_data_uri(inputs["input"]) == SAMPLE_FC


@pytest.mark.anyio
async def test_chain_final_non_layer_step_sync_and_async() -> None:
    opts = ChainOptions(wait=WaitOptions(poll_interval=0.0))
    sync_server = _MockFluentGpServer()
    with HonuaClient("https://gp.example.test", transport=httpx.MockTransport(sync_server.handle)) as client:
        gp = client.geoprocessing()
        res = gp.chain(1, opts).buffer(25.0).step("stats.summary", {"metric": "area"}).run()
        assert res.results == {"totalArea": 42.5, "count": 7}
        assert res.sink_receipt is None and len(res.steps) == 2
        with pytest.raises(HonuaError):
            gp.chain(1, opts).step("stats.summary").buffer(25.0).run()

    async_server = _MockFluentGpServer()
    async with AsyncHonuaClient("https://gp.example.test", transport=httpx.MockTransport(async_server.handle)) as client:
        gp_async = client.geoprocessing()
        res_async = await gp_async.chain(1, opts).buffer(25.0).step("stats.summary", {"metric": "area"}).run()
        assert res_async.results == {"totalArea": 42.5, "count": 7}
        assert res_async.sink_receipt is None and len(res_async.steps) == 2
        with pytest.raises(HonuaError):
            await gp_async.chain(1, opts).step("stats.summary").buffer(25.0).run()


@pytest.mark.anyio
async def test_buffer_wire_contract_dispatches_by_layer_kind_sync_and_async() -> None:
    fast = ExecutionOptions(wait=WaitOptions(poll_interval=0.0, timeout=5.0))
    inline_ref = LayerReference.from_geojson(SAMPLE_FC, crs=CrsReference.from_epsg(3857))
    artifact_ref = LayerReference.from_artifact("honua-feature-stream:buf-1", crs=CrsReference.from_epsg(3857))
    query_ref = LayerReference.from_query_result("qr-1")

    sync_server = _MockFluentGpServer()
    with HonuaClient("https://gp.example.test", transport=httpx.MockTransport(sync_server.handle)) as client:
        gp = client.geoprocessing()
        gp.buffer(4, 100.0, BufferOptions(execution=fast))
        gp.buffer(inline_ref, 200.0, BufferOptions(unit="feet", dissolve=True, execution=fast))
        gp.buffer(artifact_ref, 300.0, BufferOptions(execution=fast))
        with pytest.raises(ValueError, match="queryResult"):
            gp.buffer(query_ref, 50.0, BufferOptions(execution=fast))

    assert [call[0] for call in sync_server.calls] == [
        "analytics.buffer-aggregate",
        "analytics.buffer-aggregate-managed",
        "analytics.buffer-aggregate-managed",
    ]
    assert sync_server.calls[0][1]["layerId"] == "4" and "input" not in sync_server.calls[0][1]
    assert "inputGeoJson" not in sync_server.calls[1][1] and "layerId" not in sync_server.calls[1][1]
    assert _decode_geojson_data_uri(sync_server.calls[1][1]["input"]) == SAMPLE_FC
    assert sync_server.calls[1][1]["sourceCrs"] == "EPSG:3857"
    assert sync_server.calls[2][1]["input"] == "honua-feature-stream:buf-1"

    async_server = _MockFluentGpServer()
    async with AsyncHonuaClient("https://gp.example.test", transport=httpx.MockTransport(async_server.handle)) as client:
        gp_async = client.geoprocessing()
        await gp_async.buffer(inline_ref, 200.0, BufferOptions(execution=fast))
        await gp_async.buffer(artifact_ref, 300.0, BufferOptions(execution=fast))
        with pytest.raises(ValueError, match="queryResult"):
            await gp_async.buffer(query_ref, 50.0, BufferOptions(execution=fast))

    assert [call[0] for call in async_server.calls] == [
        "analytics.buffer-aggregate-managed",
        "analytics.buffer-aggregate-managed",
    ]
    assert _decode_geojson_data_uri(async_server.calls[0][1]["input"]) == SAMPLE_FC
    assert async_server.calls[1][1]["input"] == "honua-feature-stream:buf-1"


@pytest.mark.anyio
async def test_dissolve_wire_contract_dispatches_by_layer_kind_sync_and_async() -> None:
    fast = ExecutionOptions(wait=WaitOptions(poll_interval=0.0, timeout=5.0))
    artifact_ref = LayerReference.from_artifact("honua-feature-stream:dis-1")
    query_ref = LayerReference.from_query_result("qr-2")

    sync_server = _MockFluentGpServer()
    with HonuaClient("https://gp.example.test", transport=httpx.MockTransport(sync_server.handle)) as client:
        gp = client.geoprocessing()
        gp.dissolve(7, fields=["zone"], options=DissolveOptions(unit="kilometers", execution=fast))
        gp.dissolve(SAMPLE_FC, fields="zone", options=DissolveOptions(unit="kilometers", execution=fast))
        gp.dissolve(artifact_ref, options=DissolveOptions(execution=fast))
        with pytest.raises(ValueError, match="queryResult"):
            gp.dissolve(query_ref, options=DissolveOptions(execution=fast))

    assert [call[0] for call in sync_server.calls] == [
        "generalization.dissolve",
        "analytics.buffer-aggregate-managed",
        "analytics.buffer-aggregate-managed",
    ]
    assert sync_server.calls[0][1] == {"layerId": "7", "dissolve": "true", "groupByFields": "zone"}
    assert "inputGeoJson" not in sync_server.calls[1][1]
    assert _decode_geojson_data_uri(sync_server.calls[1][1]["input"]) == SAMPLE_FC
    assert sync_server.calls[1][1]["distance"] == "0" and sync_server.calls[1][1]["unit"] == "kilometers"
    assert sync_server.calls[2][1]["input"] == "honua-feature-stream:dis-1"
    assert sync_server.calls[2][1]["distance"] == "0" and sync_server.calls[2][1]["dissolve"] == "true"

    async_server = _MockFluentGpServer()
    async with AsyncHonuaClient("https://gp.example.test", transport=httpx.MockTransport(async_server.handle)) as client:
        gp_async = client.geoprocessing()
        await gp_async.dissolve(7, fields=["zone"], options=DissolveOptions(execution=fast))
        await gp_async.dissolve(SAMPLE_FC, fields=["zone"], options=DissolveOptions(execution=fast))
        with pytest.raises(ValueError, match="queryResult"):
            await gp_async.dissolve(query_ref, options=DissolveOptions(execution=fast))

    assert [call[0] for call in async_server.calls] == [
        "generalization.dissolve",
        "analytics.buffer-aggregate-managed",
    ]
    assert "distance" not in async_server.calls[0][1] and "unit" not in async_server.calls[0][1]
    assert _decode_geojson_data_uri(async_server.calls[1][1]["input"]) == SAMPLE_FC


@pytest.mark.anyio
async def test_chain_buffer_and_dissolve_dispatch_dynamically_sync_and_async() -> None:
    opts = ChainOptions(wait=WaitOptions(poll_interval=0.0))

    sync_server = _MockFluentGpServer()
    with HonuaClient("https://gp.example.test", transport=httpx.MockTransport(sync_server.handle)) as client:
        gp = client.geoprocessing()
        chained_buf = gp.chain(SAMPLE_FC, opts).clip(SAMPLE_FC).buffer(500.0).run()
        catalog_dis = gp.chain(4, opts).dissolve(fields=["zone"]).run()

    assert [s.process_id for s in chained_buf.steps] == ["overlay.clip", "analytics.buffer-aggregate-managed"]
    assert "input" in sync_server.calls[1][1] and "layerId" not in sync_server.calls[1][1]
    assert [s.process_id for s in catalog_dis.steps] == ["generalization.dissolve"]
    assert sync_server.calls[2][1] == {"layerId": "4", "dissolve": "true", "groupByFields": "zone"}

    async_server = _MockFluentGpServer()
    async with AsyncHonuaClient("https://gp.example.test", transport=httpx.MockTransport(async_server.handle)) as client:
        gp_async = client.geoprocessing()
        chained_async = await gp_async.chain(SAMPLE_FC, opts).buffer(250.0).dissolve(fields=["zone"]).run()
        catalog_async = await gp_async.chain(4, opts).dissolve().run()

    assert [s.process_id for s in chained_async.steps] == [
        "analytics.buffer-aggregate-managed",
        "analytics.buffer-aggregate-managed",
    ]
    assert _decode_geojson_data_uri(async_server.calls[0][1]["input"]) == SAMPLE_FC
    assert async_server.calls[1][1]["input"].startswith("data:application/geo+json;base64,")
    assert [s.process_id for s in catalog_async.steps] == ["generalization.dissolve"]
    assert async_server.calls[2][1] == {"layerId": "4", "dissolve": "true"}


@pytest.mark.anyio
async def test_overlay_rejects_catalog_and_query_result_inputs_sync_and_async() -> None:
    fast = ExecutionOptions(wait=WaitOptions(poll_interval=0.0, timeout=5.0))
    opts = ChainOptions(wait=WaitOptions(poll_interval=0.0))
    unsupported = (1, LayerReference.from_catalog_layer(2), LayerReference.from_query_result("qr-9"))

    sync_server = _MockFluentGpServer()
    with HonuaClient("https://gp.example.test", transport=httpx.MockTransport(sync_server.handle)) as client:
        gp = client.geoprocessing()
        for bad in unsupported:
            for op in ("clip", "intersect", "union", "erase"):
                with pytest.raises(ValueError, match="inlineGeoJson.*artifactRef"):
                    getattr(gp, op)(bad, SAMPLE_FC, fast)
                with pytest.raises(ValueError, match="inlineGeoJson.*artifactRef"):
                    getattr(gp.chain(bad, opts), op)(SAMPLE_FC).run()
    assert sync_server.calls == []

    async_server = _MockFluentGpServer()
    async with AsyncHonuaClient("https://gp.example.test", transport=httpx.MockTransport(async_server.handle)) as client:
        gp_async = client.geoprocessing()
        for bad in unsupported:
            for op in ("clip", "intersect", "union", "erase"):
                with pytest.raises(ValueError, match="inlineGeoJson.*artifactRef"):
                    await getattr(gp_async, op)(bad, SAMPLE_FC, fast)
                with pytest.raises(ValueError, match="inlineGeoJson.*artifactRef"):
                    await getattr(gp_async.chain(bad, opts), op)(SAMPLE_FC).run()
    assert async_server.calls == []

    with pytest.raises(ValueError, match="feature collection"):
        LayerReference(kind="inlineGeoJson").to_managed_inputs()
    with pytest.raises(ValueError, match="ArtifactReference"):
        LayerReference(kind="artifactRef").to_managed_inputs()


def test_build_buffer_and_dissolve_inputs_helpers() -> None:
    assert build_buffer_inputs(4, 25.0)["layerId"] == "4"
    assert build_buffer_inputs(SAMPLE_FC, 25.0)["input"].startswith("data:application/geo+json;base64,")
    assert build_dissolve_inputs(4, fields=["zone"]) == {"layerId": "4", "dissolve": "true", "groupByFields": "zone"}
    assert build_dissolve_inputs(SAMPLE_FC, fields="zone")["distance"] == "0"
