"""Unit tests for optional zero-overhead OpenTelemetry HTTP instrumentation."""

from __future__ import annotations

import asyncio
import importlib
import time
import tomllib
import types
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient, HonuaHttpError, HonuaTransportError
from honua_sdk.http import AsyncRetryTransport, RetryTransport
from honua_sdk.telemetry import (
    ATTR_ERROR_TYPE,
    ATTR_FAILURE_CODE,
    ATTR_FAILURE_CORRELATION_ID,
    ATTR_FAILURE_KIND,
    ATTR_FAILURE_RETRY_AFTER_SECONDS,
    ATTR_FAILURE_RETRYABLE,
    ATTR_HTTP_METHOD,
    ATTR_PROTOCOL,
    ATTR_RETRY_BACKOFF_SECONDS,
    ATTR_RETRY_COUNT,
    ATTR_RETRY_REASON,
    ATTR_STATUS_CODE,
    ATTR_URL_PATH,
    METER_NAME,
    REQUEST_COUNT_METRIC_NAME,
    REQUEST_DURATION_METRIC_NAME,
    REQUEST_ERRORS_METRIC_NAME,
    REQUEST_RETRIES_METRIC_NAME,
    SOURCE_NAME,
    HonuaTelemetry,
    TelemetryConfig,
    configure_telemetry,
    disable_telemetry,
    infer_protocol,
    is_otel_available,
    reset_telemetry,
)
from tests._telemetry_fakes import (
    _FakeMeter,
    _FakePropagator,
    _FakeSpanContext,
    _FakeTracer,
    _TraceStateHeader,
)

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _restore_telemetry() -> Iterator[None]:
    reset_telemetry()
    try:
        yield
    finally:
        reset_telemetry()


def test_pyproject_declares_otel_optional_extra_without_core_dependency() -> None:
    pyproject = tomllib.loads((ROOT / "packages" / "honua-sdk" / "pyproject.toml").read_text(encoding="utf-8"))
    core_deps = " ".join(pyproject["project"]["dependencies"])
    assert "opentelemetry" not in core_deps
    extras = pyproject["project"]["optional-dependencies"]
    assert "otel" in extras
    assert any(dep.startswith("opentelemetry-api") for dep in extras["otel"])
    assert any(dep.startswith("opentelemetry-api") for dep in extras["all"])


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
    assert "tracestate" not in seen_headers[0]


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
    assert tracer.spans[0].attributes[ATTR_RETRY_COUNT] == 0
    assert tracer.spans[2].attributes[ATTR_ERROR_TYPE] == "500"
    assert meter.histograms[REQUEST_DURATION_METRIC_NAME].records[0][1] == {ATTR_PROTOCOL: "odata", ATTR_STATUS_CODE: "200"}
    assert meter.counters[REQUEST_COUNT_METRIC_NAME].adds[0] == (1, {ATTR_PROTOCOL: "odata", ATTR_STATUS_CODE: "200"})
    assert meter.counters[REQUEST_ERRORS_METRIC_NAME].adds == [(1, {ATTR_PROTOCOL: "odata", ATTR_STATUS_CODE: "500", ATTR_ERROR_TYPE: "500"})]


def test_tracestate_propagation_and_caller_header_preservation() -> None:
    propagator = _FakePropagator(tracestate="vendor=from-propagator")
    tel = HonuaTelemetry(TelemetryConfig(tracer=_FakeTracer(), propagator=propagator))

    h1: dict[str, str] = {}
    tel.inject_trace_context(h1)
    assert h1 == {"traceparent": propagator.traceparent, "tracestate": "vendor=from-propagator"}

    h2: dict[str, str] = {"TraceState": "caller=keep-me"}
    tel.inject_trace_context(h2)
    assert h2["traceparent"] == propagator.traceparent
    assert h2["TraceState"] == "caller=keep-me"
    assert "tracestate" not in h2

    h3: dict[str, str] = {"traceparent": "00-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa-bbbbbbbbbbbbbbbb-01"}
    tel.inject_trace_context(h3)
    assert "tracestate" not in h3

    for raw_state, expected in (
        (_TraceStateHeader("rojo=00f067aa0ba902b7"), "rojo=00f067aa0ba902b7"),
        ("congo=t61rcWkgMzE", "congo=t61rcWkgMzE"),
        ({"alpha": "1", "beta": "2"}, "alpha=1,beta=2"),
    ):
        span_tracer = _FakeTracer(context=_FakeSpanContext(trace_state=raw_state))
        span_tel = HonuaTelemetry(TelemetryConfig(tracer=span_tracer))
        req = httpx.Request("GET", "https://demo.honua.io/odata/Features")
        with span_tel.observe_http_request(req) as obs:
            obs.record_response(200)
        assert req.headers["tracestate"] == expected


def test_sync_http_retry_attributes_events_and_counter(monkeypatch: pytest.MonkeyPatch) -> None:
    tracer, meter = _FakeTracer(), _FakeMeter()
    configure_telemetry(TelemetryConfig(tracer=tracer, meter=meter))
    monkeypatch.setattr(time, "sleep", lambda _delay: None)
    attempts = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(503, headers={"Retry-After": "0.25"}, json={"error": "warming"})
        return httpx.Response(200, json={"value": []})

    transport = RetryTransport(httpx.MockTransport(handler), max_retries=1, backoff_initial=0.1, backoff_max=2.0, jitter=False)
    with HonuaClient(
        "https://demo.honua.io",
        client=httpx.Client(base_url="https://demo.honua.io", transport=transport),
    ) as client:
        assert client._request_json("GET", "/odata/retry-ok") == {"value": []}

    retry_span = tracer.spans[0]
    assert retry_span.attributes[ATTR_RETRY_COUNT] == 1
    assert retry_span.attributes[ATTR_RETRY_BACKOFF_SECONDS] == pytest.approx(0.25)
    assert retry_span.attributes[ATTR_RETRY_REASON] == "HTTP 503"
    assert retry_span.events == [
        ("honua.sdk.retry", {ATTR_RETRY_COUNT: 1, ATTR_RETRY_BACKOFF_SECONDS: pytest.approx(0.25), ATTR_RETRY_REASON: "HTTP 503"})
    ]
    assert meter.counters[REQUEST_RETRIES_METRIC_NAME].adds == [
        (1, {ATTR_PROTOCOL: "odata", ATTR_STATUS_CODE: "503", ATTR_RETRY_REASON: "HTTP 503"})
    ]
    assert meter.counters[REQUEST_ERRORS_METRIC_NAME].adds == []


def test_sync_http_failure_receipt_attributes(monkeypatch: pytest.MonkeyPatch) -> None:
    tracer, meter = _FakeTracer(), _FakeMeter()
    configure_telemetry(TelemetryConfig(tracer=tracer, meter=meter))
    monkeypatch.setattr(time, "sleep", lambda _delay: None)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/odata/throttled":
            return httpx.Response(
                429,
                headers={"Retry-After": "2", "X-Correlation-ID": "hdr-corr"},
                json={
                    "error": {
                        "kind": "throttled",
                        "machineCode": "quota_exceeded",
                        "retryable": True,
                        "correlationId": "corr-429",
                    }
                },
            )
        return httpx.Response(
            200,
            headers={"X-Request-Id": "geo-req-1"},
            json={"error": {"code": 498, "message": "Invalid token", "retryable": False}},
        )

    transport = RetryTransport(httpx.MockTransport(handler), max_retries=1, backoff_initial=0.1, backoff_max=2.0, jitter=False)
    with HonuaClient(
        "https://demo.honua.io",
        client=httpx.Client(base_url="https://demo.honua.io", transport=transport),
    ) as client:
        with pytest.raises(HonuaHttpError):
            client._request_json("GET", "/odata/throttled")
        with pytest.raises(HonuaHttpError):
            client._request_json("GET", "/rest/services/parcels/FeatureServer/0/query")

    throttled_span, geo_span = tracer.spans
    assert throttled_span.attributes[ATTR_RETRY_COUNT] == 1
    assert throttled_span.attributes[ATTR_FAILURE_KIND] == "throttled"
    assert throttled_span.attributes[ATTR_FAILURE_CODE] == "quota_exceeded"
    assert throttled_span.attributes[ATTR_FAILURE_RETRYABLE] is True
    assert throttled_span.attributes[ATTR_FAILURE_CORRELATION_ID] == "corr-429"
    assert throttled_span.attributes[ATTR_FAILURE_RETRY_AFTER_SECONDS] == pytest.approx(2.0)

    assert geo_span.attributes[ATTR_ERROR_TYPE] == "498"
    assert geo_span.attributes[ATTR_FAILURE_KIND] == "authentication"
    assert geo_span.attributes[ATTR_FAILURE_CODE] == "authentication_required"
    assert geo_span.attributes[ATTR_FAILURE_RETRYABLE] is False
    assert geo_span.attributes[ATTR_FAILURE_CORRELATION_ID] == "geo-req-1"
    assert meter.counters[REQUEST_RETRIES_METRIC_NAME].adds == [
        (1, {ATTR_PROTOCOL: "odata", ATTR_STATUS_CODE: "429", ATTR_RETRY_REASON: "HTTP 429"})
    ]
    assert len(meter.counters[REQUEST_ERRORS_METRIC_NAME].adds) == 2


@pytest.mark.anyio
async def test_async_transport_records_transport_exception_retries_and_span_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tracer, meter = _FakeTracer(), _FakeMeter()
    configure_telemetry(TelemetryConfig(tracer=tracer, meter=meter))
    seen_headers: list[dict[str, str]] = []
    attempts = {"flaky": 0}

    async def _no_sleep(_delay: float) -> None:
        return None

    monkeypatch.setattr(asyncio, "sleep", _no_sleep)

    def handler(request: httpx.Request) -> httpx.Response:
        seen_headers.append(dict(request.headers))
        if request.url.path.endswith("/boom"):
            raise httpx.ConnectError("connection refused", request=request)
        if request.url.path.endswith("/flaky"):
            attempts["flaky"] += 1
            if attempts["flaky"] == 1:
                raise httpx.ConnectError("transient socket drop", request=request)
            return httpx.Response(200, json={"features": []})
        return httpx.Response(200, json={"features": []})

    async with AsyncHonuaClient("https://demo.honua.io", max_retries=0, transport=httpx.MockTransport(handler)) as client:
        await client.ogc_features().items("parcels")
        with pytest.raises(HonuaTransportError):
            await client._request_json("GET", "/ogc/features/boom")

    retry_transport = AsyncRetryTransport(
        httpx.MockTransport(handler), max_retries=1, backoff_initial=0.2, backoff_max=1.0, jitter=False
    )
    async with AsyncHonuaClient(
        "https://demo.honua.io",
        client=httpx.AsyncClient(base_url="https://demo.honua.io", transport=retry_transport),
    ) as retry_client:
        await retry_client._request_json("GET", "/ogc/features/flaky")

    assert seen_headers[0]["traceparent"] == "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"
    assert tracer.spans[1].attributes[ATTR_ERROR_TYPE] == "ConnectError"
    assert meter.counters[REQUEST_ERRORS_METRIC_NAME].adds == [(1, {ATTR_PROTOCOL: "ogc-features", ATTR_ERROR_TYPE: "ConnectError"})]
    assert tracer.spans[2].attributes[ATTR_RETRY_COUNT] == 1
    assert tracer.spans[2].attributes[ATTR_RETRY_BACKOFF_SECONDS] == pytest.approx(0.2)
    assert tracer.spans[2].attributes[ATTR_RETRY_REASON] == "ConnectError"
    assert meter.counters[REQUEST_RETRIES_METRIC_NAME].adds == [(1, {ATTR_PROTOCOL: "ogc-features", ATTR_RETRY_REASON: "ConnectError"})]


def test_non_recording_span_skips_attribute_writes_and_invalid_traceparent() -> None:
    noop_tracer = _FakeTracer(context=_FakeSpanContext(trace_id=0, span_id=0, trace_state="k=v"), recording=False)
    tel = HonuaTelemetry(TelemetryConfig(tracer=noop_tracer))
    req = httpx.Request("GET", "https://demo.honua.io/odata/Features")
    with tel.observe_http_request(req) as obs:
        obs.record_http_response(httpx.Response(500, json={"error": {"code": "boom"}}))
    assert "traceparent" not in req.headers
    assert "tracestate" not in req.headers
    assert ATTR_FAILURE_CODE not in noop_tracer.spans[0].attributes
    assert ATTR_ERROR_TYPE not in noop_tracer.spans[0].attributes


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

    explicit_tracer = _FakeTracer()
    explicit_tel = HonuaTelemetry(TelemetryConfig(tracer=explicit_tracer))
    err_req = httpx.Request("GET", "https://demo.honua.io/odata/Layers")
    with explicit_tel.observe_http_request(err_req) as err_obs:
        err_obs.record_response(500)
    assert explicit_tracer.spans[0].kind == "CLIENT"
    assert explicit_tracer.spans[0].status == (("Status", "OTEL_ERROR", "HTTP 500"), None)
