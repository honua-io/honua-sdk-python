"""Unit tests for optional zero-overhead OpenTelemetry instrumentation."""

from __future__ import annotations

import importlib
import types
from collections.abc import Iterator, Mapping, MutableMapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient, HonuaHttpError, HonuaTransportError
from honua_sdk.telemetry import (
    ATTR_ERROR_TYPE,
    ATTR_HTTP_METHOD,
    ATTR_PROTOCOL,
    ATTR_STATUS_CODE,
    ATTR_URL_PATH,
    METER_NAME,
    REQUEST_DURATION_METRIC_NAME,
    REQUEST_ERRORS_METRIC_NAME,
    SOURCE_NAME,
    HonuaTelemetry,
    configure_telemetry,
    infer_protocol,
    is_otel_available,
    reset_telemetry,
)


@dataclass
class _FakeSpanContext:
    trace_id: int = 0x4BF92F3577B34DA6A3CE929D0E0E4736
    span_id: int = 0x00F067AA0BA902B7
    trace_flags: int = 1


@dataclass
class _FakeSpan:
    name: str
    kind: Any
    attributes: dict[str, Any] = field(default_factory=dict)
    status: tuple[Any, str | None] | None = None
    context: _FakeSpanContext = field(default_factory=_FakeSpanContext)

    def set_attribute(self, key: str, value: Any) -> None:
        self.attributes[key] = value

    def set_status(self, status: Any, description: str | None = None) -> None:
        self.status = (status, description)

    def get_span_context(self) -> _FakeSpanContext:
        return self.context


class _FakeTracer:
    def __init__(self) -> None:
        self.spans: list[_FakeSpan] = []

    @contextmanager
    def start_as_current_span(
        self,
        name: str,
        *,
        kind: Any = None,
        attributes: Mapping[str, Any] | None = None,
    ) -> Iterator[_FakeSpan]:
        span = _FakeSpan(name=name, kind=kind, attributes=dict(attributes or {}))
        self.spans.append(span)
        yield span


class _FakeHistogram:
    def __init__(self, name: str, unit: str, description: str) -> None:
        self.name = name
        self.unit = unit
        self.description = description
        self.records: list[tuple[float, dict[str, Any]]] = []

    def record(self, value: float, attributes: Mapping[str, Any] | None = None) -> None:
        self.records.append((value, dict(attributes or {})))


class _FakeCounter:
    def __init__(self, name: str, unit: str, description: str) -> None:
        self.name = name
        self.unit = unit
        self.description = description
        self.adds: list[tuple[int, dict[str, Any]]] = []

    def add(self, amount: int, attributes: Mapping[str, Any] | None = None) -> None:
        self.adds.append((amount, dict(attributes or {})))


class _FakeMeter:
    def __init__(self) -> None:
        self.histograms: dict[str, _FakeHistogram] = {}
        self.counters: dict[str, _FakeCounter] = {}

    def create_histogram(self, name: str, *, unit: str = "", description: str = "") -> _FakeHistogram:
        hist = _FakeHistogram(name, unit, description)
        self.histograms[name] = hist
        return hist

    def create_counter(self, name: str, *, unit: str = "", description: str = "") -> _FakeCounter:
        counter = _FakeCounter(name, unit, description)
        self.counters[name] = counter
        return counter


class _FakePropagator:
    def __init__(self, traceparent: str = "00-11111111111111111111111111111111-2222222222222222-01") -> None:
        self.traceparent = traceparent
        self.calls = 0

    def inject(self, carrier: MutableMapping[str, str]) -> None:
        self.calls += 1
        carrier["traceparent"] = self.traceparent


@pytest.fixture(autouse=True)
def _restore_telemetry() -> Iterator[None]:
    reset_telemetry()
    try:
        yield
    finally:
        reset_telemetry()


def test_infer_protocol_canonical_mappings() -> None:
    assert infer_protocol("/rest/services/parcels/FeatureServer/0/query") == "geoservices-feature-service"
    assert infer_protocol("/rest/services/parcels/MapServer/export") == "geoservices-map-service"
    assert infer_protocol("/rest/services/dem/ImageServer/exportImage") == "geoservices-image-service"
    assert infer_protocol("/rest/services/roads/VectorTileServer/tile/0/0/0.pbf") == "geoservices-vector-tiles"
    assert infer_protocol("/rest/services/routing/NAServer/Route/solve") == "geoservices-routing"
    assert infer_protocol("/rest/services/Utilities/GeometryServer/project") == "geoservices-geometry"
    assert infer_protocol("/rest/services") == "geoservices"
    assert infer_protocol("/ogc/features/collections/parcels/items") == "ogc-features"
    assert infer_protocol("/ogc/styles/streets") == "ogc-styles"
    assert infer_protocol("/ogc/tiles/collections") == "ogc-tiles"
    assert infer_protocol("/ogc/maps/collections") == "ogc-maps"
    assert infer_protocol("/ogc/records/collections") == "ogc-records"
    assert infer_protocol("/ogc/processes/buffer") == "ogc-processes"
    assert infer_protocol("/ogc/coverages/collections") == "ogc-coverages"
    assert infer_protocol("/odata/Features") == "odata"
    assert infer_protocol("/stac/search") == "stac"
    assert infer_protocol("/wfs") == "wfs"
    assert infer_protocol("/wms") == "wms"
    assert infer_protocol("/wmts") == "wmts"
    assert infer_protocol("/wcs") == "wcs"
    assert infer_protocol("/terrain/dem/tile.json") == "terrain"
    assert infer_protocol("/zarr/climate/zarr.json") == "zarr"
    assert infer_protocol("/pmtiles/basemap/0/0/0.mvt") == "pmtiles"
    assert infer_protocol("/api/v1/admin/services") == "admin"
    assert infer_protocol("/api/v1/streaming/features") == "realtime"
    assert infer_protocol("/mcp") == "mcp"
    assert infer_protocol("/healthz/ready") == "http"


def test_noop_fallback_when_opentelemetry_not_installed(monkeypatch: pytest.MonkeyPatch) -> None:
    real_import = importlib.import_module

    def block_otel(name: str, package: str | None = None) -> Any:
        if name.startswith("opentelemetry"):
            raise ImportError(f"missing {name}")
        return real_import(name, package)

    monkeypatch.setattr(importlib, "import_module", block_otel)
    reset_telemetry()
    assert is_otel_available() is False

    seen_headers: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_headers.append(dict(request.headers))
        return httpx.Response(200, json={"value": []})

    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(handler)) as client:
        assert client.odata().features() == {"value": []}

    assert "traceparent" not in seen_headers[0]


def test_sync_transport_emits_spans_metrics_and_traceparent() -> None:
    tracer = _FakeTracer()
    meter = _FakeMeter()
    propagator = _FakePropagator()
    configure_telemetry(tracer=tracer, meter=meter, propagator=propagator)

    seen_headers: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_headers.append(dict(request.headers))
        if request.url.path.endswith("/error"):
            return httpx.Response(500, json={"error": "boom"})
        return httpx.Response(200, json={"value": []})

    with HonuaClient(
        "https://demo.honua.io",
        max_retries=0,
        transport=httpx.MockTransport(handler),
    ) as client:
        client.odata().features()
        # Explicit caller traceparent must not be overwritten.
        client.odata().features(
            extra_headers={"traceparent": "00-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa-bbbbbbbbbbbbbbbb-01"}
        )
        with pytest.raises(HonuaHttpError):
            client._request_json("GET", "/odata/error")

    assert seen_headers[0]["traceparent"] == propagator.traceparent
    assert seen_headers[1]["traceparent"] == "00-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa-bbbbbbbbbbbbbbbb-01"
    assert propagator.calls == 2

    assert len(tracer.spans) == 3
    first_span = tracer.spans[0]
    assert first_span.name == "honua.odata GET"
    assert first_span.attributes[ATTR_PROTOCOL] == "odata"
    assert first_span.attributes[ATTR_HTTP_METHOD] == "GET"
    assert first_span.attributes[ATTR_URL_PATH] == "/odata/Features"
    assert first_span.attributes[ATTR_STATUS_CODE] == "200"
    assert first_span.status is None

    err_span = tracer.spans[2]
    assert err_span.attributes[ATTR_ERROR_TYPE] == "500"
    assert err_span.status == ("ERROR", "HTTP 500")

    hist = meter.histograms[REQUEST_DURATION_METRIC_NAME]
    assert hist.unit == "s"
    assert len(hist.records) == 3
    assert hist.records[0][0] >= 0.0
    assert hist.records[0][1] == {ATTR_PROTOCOL: "odata", ATTR_STATUS_CODE: "200"}

    errors = meter.counters[REQUEST_ERRORS_METRIC_NAME]
    assert errors.unit == "{error}"
    assert errors.adds == [
        (1, {ATTR_PROTOCOL: "odata", ATTR_STATUS_CODE: "500", ATTR_ERROR_TYPE: "500"}),
    ]


@pytest.mark.anyio
async def test_async_transport_records_transport_exception_and_span_context_traceparent() -> None:
    tracer = _FakeTracer()
    meter = _FakeMeter()
    # No propagator -> falls back to W3C traceparent derived directly from SpanContext.
    configure_telemetry(tracer=tracer, meter=meter, propagator=None)

    seen_headers: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_headers.append(dict(request.headers))
        if request.url.path.endswith("/boom"):
            raise httpx.ConnectError("connection refused", request=request)
        return httpx.Response(200, json={"features": []})

    async with AsyncHonuaClient(
        "https://demo.honua.io",
        max_retries=0,
        transport=httpx.MockTransport(handler),
    ) as client:
        await client.ogc_features().items("parcels")
        with pytest.raises(HonuaTransportError):
            await client._request_json("GET", "/ogc/features/boom")

    assert seen_headers[0]["traceparent"] == "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"

    err_span = tracer.spans[1]
    assert err_span.attributes[ATTR_PROTOCOL] == "ogc-features"
    assert err_span.attributes[ATTR_ERROR_TYPE] == "ConnectError"
    assert err_span.status is not None and err_span.status[0] == "ERROR"

    errors = meter.counters[REQUEST_ERRORS_METRIC_NAME]
    assert errors.adds == [
        (1, {ATTR_PROTOCOL: "ogc-features", ATTR_ERROR_TYPE: "ConnectError"}),
    ]


def test_auto_discovers_installed_opentelemetry_api(monkeypatch: pytest.MonkeyPatch) -> None:
    tracer = _FakeTracer()
    meter = _FakeMeter()
    propagator = _FakePropagator()

    fake_trace = types.ModuleType("opentelemetry.trace")
    fake_trace.SpanKind = types.SimpleNamespace(CLIENT="CLIENT")  # type: ignore[attr-defined]
    fake_trace.StatusCode = types.SimpleNamespace(ERROR="OTEL_ERROR")  # type: ignore[attr-defined]
    fake_trace.Status = lambda code, desc=None: ("Status", code, desc)  # type: ignore[attr-defined]
    captured_sources: list[str] = []

    def _get_tracer(name: str) -> _FakeTracer:
        captured_sources.append(name)
        return tracer

    fake_trace.get_tracer = _get_tracer  # type: ignore[attr-defined]

    fake_metrics = types.ModuleType("opentelemetry.metrics")
    captured_meters: list[str] = []

    def _get_meter(name: str) -> _FakeMeter:
        captured_meters.append(name)
        return meter

    fake_metrics.get_meter = _get_meter  # type: ignore[attr-defined]

    fake_propagate = types.ModuleType("opentelemetry.propagate")
    fake_propagate.inject = propagator.inject  # type: ignore[attr-defined]

    fakes = {
        "opentelemetry.trace": fake_trace,
        "opentelemetry.metrics": fake_metrics,
        "opentelemetry.propagate": fake_propagate,
    }
    real_import = importlib.import_module
    monkeypatch.setattr(
        importlib,
        "import_module",
        lambda name, package=None: fakes[name] if name in fakes else real_import(name, package),
    )

    assert is_otel_available() is True
    tel = HonuaTelemetry()
    assert tel.active is True
    assert captured_sources == [SOURCE_NAME]
    assert captured_meters == [METER_NAME]

    headers: dict[str, str] = {}
    with tel.observe_http_request(method="POST", url_or_path="/stac/search", headers=headers) as obs:
        obs.record_response(503)

    assert headers["traceparent"] == propagator.traceparent
    assert tracer.spans[0].kind == "CLIENT"
    assert tracer.spans[0].status == (("Status", "OTEL_ERROR", "HTTP 503"), None)

    disabled = configure_telemetry(enabled=False)
    assert disabled.active is False
