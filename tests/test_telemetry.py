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
    TelemetryConfig,
    configure_telemetry,
    disable_telemetry,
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
    cases = {
        "/rest/services/parcels/FeatureServer/0/query": "geoservices-feature-service",
        "/rest/services/parcels/MapServer/export": "geoservices-map-service",
        "/rest/services/dem/ImageServer/exportImage": "geoservices-image-service",
        "/rest/services/roads/VectorTileServer/tile/0/0/0.pbf": "geoservices-vector-tiles",
        "/rest/services/routing/NAServer/Route/solve": "geoservices-routing",
        "/rest/services/Utilities/GeometryServer/project": "geoservices-geometry",
        "/rest/services": "geoservices",
        "/ogc/features/collections/parcels/items": "ogc-features",
        "/ogc/styles/streets": "ogc-styles",
        "/odata/Features": "odata",
        "/stac/search": "stac",
        "/wfs": "wfs",
        "/api/v1/admin/services": "admin",
        "/api/v1/streaming/features": "realtime",
        "/mcp": "mcp",
        "/healthz/ready": "http",
    }
    for path, expected in cases.items():
        assert infer_protocol(path) == expected


def test_noop_fallback_when_opentelemetry_not_installed(monkeypatch: pytest.MonkeyPatch) -> None:
    real_import = importlib.import_module
    monkeypatch.setattr(
        importlib,
        "import_module",
        lambda name, pkg=None: (_ for _ in ()).throw(ImportError(name)) if name.startswith("opentelemetry") else real_import(name, pkg),
    )
    reset_telemetry()
    assert is_otel_available() is False

    seen_headers: list[dict[str, str]] = []
    with HonuaClient(
        "https://demo.honua.io",
        transport=httpx.MockTransport(lambda req: (seen_headers.append(dict(req.headers)), httpx.Response(200, json={"value": []}))[1]),
    ) as client:
        assert client.odata().features() == {"value": []}
    assert "traceparent" not in seen_headers[0]


def test_sync_transport_emits_spans_metrics_and_traceparent() -> None:
    tracer, meter, propagator = _FakeTracer(), _FakeMeter(), _FakePropagator()
    configure_telemetry(TelemetryConfig(tracer=tracer, meter=meter, propagator=propagator))

    seen_headers: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_headers.append(dict(request.headers))
        if request.url.path.endswith("/error"):
            return httpx.Response(500, json={"error": "boom"})
        return httpx.Response(200, json={"value": []})

    with HonuaClient("https://demo.honua.io", max_retries=0, transport=httpx.MockTransport(handler)) as client:
        client.odata().features()
        client.odata().features(extra_headers={"traceparent": "00-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa-bbbbbbbbbbbbbbbb-01"})
        with pytest.raises(HonuaHttpError):
            client._request_json("GET", "/odata/error")

    assert seen_headers[0]["traceparent"] == propagator.traceparent
    assert seen_headers[1]["traceparent"] == "00-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa-bbbbbbbbbbbbbbbb-01"
    assert tracer.spans[0].attributes[ATTR_PROTOCOL] == "odata"
    assert tracer.spans[0].attributes[ATTR_HTTP_METHOD] == "GET"
    assert tracer.spans[0].attributes[ATTR_URL_PATH] == "/odata/Features"
    assert tracer.spans[2].attributes[ATTR_ERROR_TYPE] == "500"
    assert meter.histograms[REQUEST_DURATION_METRIC_NAME].records[0][1] == {ATTR_PROTOCOL: "odata", ATTR_STATUS_CODE: "200"}
    assert meter.counters[REQUEST_ERRORS_METRIC_NAME].adds == [(1, {ATTR_PROTOCOL: "odata", ATTR_STATUS_CODE: "500", ATTR_ERROR_TYPE: "500"})]


@pytest.mark.anyio
async def test_async_transport_records_transport_exception_and_span_context_traceparent() -> None:
    tracer, meter = _FakeTracer(), _FakeMeter()
    configure_telemetry(TelemetryConfig(tracer=tracer, meter=meter))
    seen_headers: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_headers.append(dict(request.headers))
        if request.url.path.endswith("/boom"):
            raise httpx.ConnectError("connection refused", request=request)
        return httpx.Response(200, json={"features": []})

    async with AsyncHonuaClient("https://demo.honua.io", max_retries=0, transport=httpx.MockTransport(handler)) as client:
        await client.ogc_features().items("parcels")
        with pytest.raises(HonuaTransportError):
            await client._request_json("GET", "/ogc/features/boom")

    assert seen_headers[0]["traceparent"] == "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"
    assert tracer.spans[1].attributes[ATTR_ERROR_TYPE] == "ConnectError"
    assert meter.counters[REQUEST_ERRORS_METRIC_NAME].adds == [(1, {ATTR_PROTOCOL: "ogc-features", ATTR_ERROR_TYPE: "ConnectError"})]


def test_auto_discovers_installed_opentelemetry_api(monkeypatch: pytest.MonkeyPatch) -> None:
    tracer, meter, propagator = _FakeTracer(), _FakeMeter(), _FakePropagator()
    fake_trace = types.ModuleType("opentelemetry.trace")
    fake_trace.SpanKind = types.SimpleNamespace(CLIENT="CLIENT")  # type: ignore[attr-defined]
    fake_trace.StatusCode = types.SimpleNamespace(ERROR="OTEL_ERROR")  # type: ignore[attr-defined]
    fake_trace.Status = lambda code, desc=None: ("Status", code, desc)  # type: ignore[attr-defined]
    seen_names: list[str] = []
    fake_trace.get_tracer = lambda name: (seen_names.append(name), tracer)[1]  # type: ignore[attr-defined]
    fake_metrics = types.ModuleType("opentelemetry.metrics")
    fake_metrics.get_meter = lambda name: (seen_names.append(name), meter)[1]  # type: ignore[attr-defined]
    fake_propagate = types.ModuleType("opentelemetry.propagate")
    fake_propagate.inject = propagator.inject  # type: ignore[attr-defined]
    fakes = {"opentelemetry.trace": fake_trace, "opentelemetry.metrics": fake_metrics, "opentelemetry.propagate": fake_propagate}
    real_import = importlib.import_module
    monkeypatch.setattr(importlib, "import_module", lambda name, pkg=None: fakes[name] if name in fakes else real_import(name, pkg))

    tel = HonuaTelemetry()
    assert tel.active is True
    assert seen_names == [SOURCE_NAME, METER_NAME]
    req = httpx.Request("POST", "https://demo.honua.io/stac/search")
    with tel.observe_http_request(req) as obs:
        obs.record_response(503)
    assert req.headers["traceparent"] == propagator.traceparent
    assert disable_telemetry().active is False

    # Explicit TelemetryConfig(tracer=...) also resolves SpanKind.CLIENT and Status/StatusCode.ERROR
    explicit_tracer = _FakeTracer()
    explicit_tel = HonuaTelemetry(TelemetryConfig(tracer=explicit_tracer))
    err_req = httpx.Request("GET", "https://demo.honua.io/odata/Layers")
    with explicit_tel.observe_http_request(err_req) as err_obs:
        err_obs.record_response(500)
    assert explicit_tracer.spans[0].kind == "CLIENT"
    assert explicit_tracer.spans[0].status == (("Status", "OTEL_ERROR", "HTTP 500"), None)
