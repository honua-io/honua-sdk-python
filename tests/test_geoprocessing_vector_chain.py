"""Real-geometry sync and async tests for Buffer -> Clip -> Dissolve chaining."""

from __future__ import annotations

import base64
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest

pytest.importorskip("shapely")

from shapely.geometry import Point, Polygon, mapping, shape
from shapely.ops import unary_union

from examples.geoprocessing_vector_chain import (
    VectorChainConfig,
    _build_parser,
    run_vector_chain,
    run_vector_chain_async,
)
from honua_sdk.geoprocessing import (
    LayerSelection,
    StorageLayerId,
    encode_geojson_data_uri,
)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _status(job_id: str, status: str, process_id: str) -> dict[str, Any]:
    return {"jobID": job_id, "status": status, "processID": process_id, "type": "process"}


def _decode_data_uri_json(uri: str) -> Any:
    prefix = ";base64,"
    assert prefix in uri
    return json.loads(base64.b64decode(uri.split(prefix, 1)[1]).decode("utf-8"))


_WEB_MERCATOR = {"schemaVersion": "honua.feature-crs/v1", "state": "known", "srid": 3857}


def _in_web_mercator(features: list[dict[str, Any]]) -> dict[str, Any]:
    return {"type": "FeatureCollection", "honua:spatialReference": _WEB_MERCATOR, "features": features}


@dataclass
class _MockVectorServer:
    """Stateful mock server computing real Shapely geometry ops for GP chain tests."""

    source_features: list[dict[str, Any]]
    timeout_first_buffer_poll: bool = True
    spill_intermediates: bool = False
    seen_requests: list[tuple[str, str]] = field(default_factory=list)
    seen_idempotency_keys: dict[str, str] = field(default_factory=dict)
    buffer_poll_count: int = 0
    jobs: dict[str, dict[str, Any]] = field(default_factory=dict)
    spilled_streams: dict[str, dict[str, Any]] = field(default_factory=dict)

    def _emit_feature_layer(self, art_id: str, features: list[dict[str, Any]]) -> dict[str, Any]:
        fc = _in_web_mercator(features)
        if self.spill_intermediates:
            uri = f"honua-feature-stream:{art_id}"
            self.spilled_streams[uri] = fc
            return {"outputFeatureLayer": {"id": art_id, "kind": "FeatureLayer", "href": uri}}
        return {
            "outputFeatureLayer": {
                "id": art_id,
                "kind": "FeatureLayer",
                "type": "application/geo+json",
                "href": encode_geojson_data_uri(fc),
            }
        }

    def _read_input_fc(self, raw_input: str) -> dict[str, Any]:
        if raw_input.startswith("honua-feature-stream:"):
            return self.spilled_streams[raw_input]
        return dict(_decode_data_uri_json(raw_input))

    def _run_buffer(self, inputs: Mapping[str, Any]) -> dict[str, Any]:
        assert inputs["layerId"] == "10"
        assert inputs["unit"] == "meters"
        distance = float(inputs["distance"])
        selected_ids = {int(tok) for tok in inputs.get("objectIds", "").split(",") if tok}
        buffered: list[dict[str, Any]] = []
        for feat in self.source_features:
            props = dict(feat["properties"])
            if selected_ids and props["objectid"] not in selected_ids:
                continue
            if inputs.get("where") == "active = 1" and props.get("active") != 1:
                continue
            geom = shape(feat["geometry"]).buffer(distance, quad_segs=16)
            buffered.append({"type": "Feature", "properties": props, "geometry": mapping(geom)})
        return self._emit_feature_layer("buf-art", buffered)

    def _run_clip(self, inputs: Mapping[str, Any]) -> dict[str, Any]:
        in_fc = self._read_input_fc(inputs["input"])
        clip_fc = _decode_data_uri_json(inputs["clip"])
        assert clip_fc["honua:spatialReference"] == in_fc["honua:spatialReference"] == _WEB_MERCATOR
        clip_region = unary_union([shape(f["geometry"]) for f in clip_fc["features"]])
        clipped: list[dict[str, Any]] = []
        for feat in in_fc["features"]:
            inter = shape(feat["geometry"]).intersection(clip_region)
            if not inter.is_empty:
                clipped.append(
                    {"type": "Feature", "properties": dict(feat["properties"]), "geometry": mapping(inter)}
                )
        return self._emit_feature_layer("clip-art", clipped)

    def _run_dissolve(self, inputs: Mapping[str, Any]) -> dict[str, Any]:
        in_fc = self._read_input_fc(inputs["input"])
        group_field = inputs.get("groupByFields", "zone")
        grouped: dict[str, list[dict[str, Any]]] = {}
        for feat in in_fc["features"]:
            grouped.setdefault(str(feat["properties"].get(group_field)), []).append(feat)
        dissolved: list[dict[str, Any]] = []
        for group_val, members in grouped.items():
            merged = unary_union([shape(m["geometry"]) for m in members])
            notes = next((m["properties"].get("notes") for m in members if m["properties"].get("notes")), None)
            dissolved.append(
                {
                    "type": "Feature",
                    "properties": {group_field: group_val, "COUNT": len(members), "notes": notes},
                    "geometry": mapping(merged),
                }
            )
        return self._emit_feature_layer("dissolve-art", dissolved)

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.seen_requests.append((request.method, path))
        assert request.headers.get("X-API-Key") == "secret-gp-key"
        if path == "/ogc/processes/processes":
            return httpx.Response(
                200,
                json={
                    "processes": [
                        {"id": "analytics.buffer-aggregate"},
                        {"id": "overlay.clip"},
                        {"id": "analytics.buffer-aggregate-managed"},
                    ]
                },
            )
        if path.startswith("/ogc/processes/processes/") and not path.endswith("/execution"):
            pid = path.rsplit("/", 1)[-1]
            return httpx.Response(200, json={"id": pid, "jobControlOptions": ["async-execute"]})
        if request.method == "POST" and path.endswith("/execution"):
            return self._handle_execute(request)
        if path.startswith("/ogc/processes/jobs/") and path.endswith("/results"):
            return httpx.Response(200, json=self.jobs[path.split("/")[-2]]["results"])
        if path.startswith("/ogc/processes/jobs/"):
            return self._handle_job_status(request)
        raise AssertionError(f"unexpected request {request.method} {path}")

    def _handle_execute(self, request: httpx.Request) -> httpx.Response:
        pid = request.url.path.split("/")[-2]
        body = json.loads(request.content)
        idem = request.headers.get("Idempotency-Key")
        assert idem is not None
        self.seen_idempotency_keys[pid] = idem
        job_id = f"job-{len(self.jobs) + 1}-{pid.replace('.', '-')}"
        inputs = body["inputs"]
        handlers = {
            "analytics.buffer-aggregate": lambda: self._run_buffer(inputs),
            "overlay.clip": lambda: self._run_clip(inputs),
            "analytics.buffer-aggregate-managed": lambda: self._run_dissolve(inputs),
        }
        self.jobs[job_id] = {"process_id": pid, "results": handlers[pid]()}
        return httpx.Response(
            201,
            json=_status(job_id, "accepted", pid),
            headers={"Location": f"https://gp.example.test/ogc/processes/jobs/{job_id}"},
        )

    def _handle_job_status(self, request: httpx.Request) -> httpx.Response:
        job_id = request.url.path.rsplit("/", 1)[-1]
        assert request.method == "GET", f"unexpected {request.method} on {job_id}"
        entry = self.jobs[job_id]
        if entry["process_id"] == "analytics.buffer-aggregate" and self.timeout_first_buffer_poll:
            self.buffer_poll_count += 1
            if self.buffer_poll_count == 1:
                return httpx.Response(200, json=_status(job_id, "running", entry["process_id"]))
        return httpx.Response(200, json=_status(job_id, "successful", entry["process_id"]))

def _seed_chain_config() -> tuple[list[dict[str, Any]], VectorChainConfig]:
    source_features = [
        {
            "type": "Feature",
            "properties": {"objectid": 1, "active": 1, "zone": "north", "notes": "primary"},
            "geometry": mapping(Point(150.0, 200.0)),
        },
        {
            "type": "Feature",
            "properties": {"objectid": 2, "active": 1, "zone": "north", "notes": None},
            "geometry": mapping(Point(220.0, 200.0)),
        },
        {
            "type": "Feature",
            "properties": {"objectid": 3, "active": 1, "zone": "south", "notes": None},
            "geometry": mapping(Point(480.0, 200.0)),
        },
        {
            "type": "Feature",
            "properties": {"objectid": 4, "active": 0, "zone": "excluded", "notes": "skip"},
            "geometry": mapping(Point(250.0, 250.0)),
        },
        {
            "type": "Feature",
            "properties": {"objectid": 5, "active": 1, "zone": "outside", "notes": "far"},
            "geometry": mapping(Point(2000.0, 2000.0)),
        },
    ]
    study_area = Polygon([(0.0, 0.0), (500.0, 0.0), (500.0, 500.0), (0.0, 500.0), (0.0, 0.0)])
    aoi = _in_web_mercator([{"type": "Feature", "properties": {"aoi": "study"}, "geometry": mapping(study_area)}])
    config = VectorChainConfig(
        base_url="https://gp.example.test",
        storage_layer_id=StorageLayerId(10),
        clip_aoi=aoi,
        api_key="secret-gp-key",
        selection=LayerSelection(where="active = 1", object_ids=[1, 2, 3, 4, 5]),
        buffer_distance=100.0,
        buffer_unit="meters",
        group_by_fields=("zone",),
        poll_interval=0.0,
        initial_poll_timeout=0.0,
        reconnect_timeout=10.0,
    )
    return source_features, config


def _assert_vector_chain_semantics(summary: Any, server: _MockVectorServer) -> None:
    assert summary.reconnected_buffer_job is True
    assert not any(method == "DELETE" for method, _ in server.seen_requests)
    assert set(server.seen_idempotency_keys) == {
        "analytics.buffer-aggregate",
        "overlay.clip",
        "analytics.buffer-aggregate-managed",
    }

    features = summary.dissolved_features["features"]
    assert len(features) == 2
    by_zone = {feat["properties"]["zone"]: feat for feat in features}
    assert set(by_zone) == {"north", "south"}
    assert by_zone["north"]["properties"]["COUNT"] == 2
    assert by_zone["north"]["properties"]["notes"] == "primary"
    assert by_zone["south"]["properties"]["COUNT"] == 1
    assert by_zone["south"]["properties"]["notes"] is None

    aoi_box = Polygon([(0.0, 0.0), (500.0, 0.0), (500.0, 500.0), (0.0, 500.0), (0.0, 0.0)])
    expected_north = unary_union(
        [Point(150.0, 200.0).buffer(100.0, quad_segs=16), Point(220.0, 200.0).buffer(100.0, quad_segs=16)]
    ).intersection(aoi_box)
    expected_south = Point(480.0, 200.0).buffer(100.0, quad_segs=16).intersection(aoi_box)

    north_geom = shape(by_zone["north"]["geometry"])
    south_geom = shape(by_zone["south"]["geometry"])
    assert north_geom.is_valid and south_geom.is_valid
    assert north_geom.area == pytest.approx(expected_north.area, rel=1e-4)
    assert south_geom.area == pytest.approx(expected_south.area, rel=1e-4)
    assert south_geom.bounds[2] == pytest.approx(500.0, abs=1e-6)
    assert south_geom.area < Point(480.0, 200.0).buffer(100.0, quad_segs=16).area



def test_sync_vector_chain_buffer_clip_dissolve() -> None:
    source_features, config = _seed_chain_config()
    server = _MockVectorServer(source_features=source_features)
    summary = run_vector_chain(config, transport=httpx.MockTransport(server.handle))
    _assert_vector_chain_semantics(summary, server)


@pytest.mark.anyio
async def test_async_vector_chain_buffer_clip_dissolve() -> None:
    source_features, config = _seed_chain_config()
    server = _MockVectorServer(source_features=source_features)
    summary = await run_vector_chain_async(config, transport=httpx.MockTransport(server.handle))
    _assert_vector_chain_semantics(summary, server)


@pytest.mark.anyio
async def test_vector_chain_spilled_streams_and_distinct_idempotency_prefixes() -> None:
    source_features, config_a = _seed_chain_config()
    _, config_b = _seed_chain_config()
    assert config_a.idempotency_prefix != config_b.idempotency_prefix
    parsed = _build_parser().parse_args(
        [
            "--storage-layer-id",
            "10",
            "--clip-aoi-json",
            json.dumps({"type": "FeatureCollection", "features": []}),
            "--idempotency-prefix",
            "replay-42",
        ]
    )
    assert parsed.idempotency_prefix == "replay-42"

    sync_server = _MockVectorServer(source_features=source_features, spill_intermediates=True)
    sync_summary = run_vector_chain(config_a, transport=httpx.MockTransport(sync_server.handle))
    assert sync_summary.dissolved_features is None

    async_server = _MockVectorServer(source_features=source_features, spill_intermediates=True)
    async_summary = await run_vector_chain_async(config_b, transport=httpx.MockTransport(async_server.handle))
    assert async_summary.dissolved_features is None
