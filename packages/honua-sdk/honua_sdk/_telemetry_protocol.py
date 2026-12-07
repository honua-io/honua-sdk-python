"""Semantic constants, protocol inference, and W3C propagation helpers for HonuaTelemetry."""

from __future__ import annotations

import importlib
from collections.abc import Mapping, MutableMapping, Sequence
from typing import Any, Protocol

SOURCE_NAME = "Honua.Sdk"
METER_NAME = "Honua.Sdk"
REQUEST_COUNT_METRIC_NAME = "honua.client.requests"
REQUEST_DURATION_METRIC_NAME = "honua.client.request.duration"
REQUEST_ERRORS_METRIC_NAME = "honua.client.request.errors"
REQUEST_RETRIES_METRIC_NAME = "honua.client.request.retries"

ATTR_PROTOCOL = "honua.sdk.protocol"
ATTR_STATUS_CODE = "honua.sdk.status_code"
ATTR_ERROR_TYPE = "error.type"
ATTR_HTTP_METHOD = "http.request.method"
ATTR_URL_PATH = "url.path"

ATTR_RPC_SYSTEM = "rpc.system"
ATTR_RPC_SERVICE = "rpc.service"
ATTR_RPC_METHOD = "rpc.method"
ATTR_RPC_GRPC_STATUS_CODE = "rpc.grpc.status_code"

ATTR_RETRY_COUNT = "honua.sdk.retry.count"
ATTR_RETRY_BACKOFF_SECONDS = "honua.sdk.retry.backoff_seconds"
ATTR_RETRY_REASON = "honua.sdk.retry.reason"

ATTR_FAILURE_KIND = "honua.failure.kind"
ATTR_FAILURE_CODE = "honua.failure.code"
ATTR_FAILURE_RETRYABLE = "honua.failure.retryable"
ATTR_FAILURE_CORRELATION_ID = "honua.failure.correlation_id"
ATTR_FAILURE_RETRY_AFTER_SECONDS = "honua.failure.retry_after_seconds"


class TelemetrySpan(Protocol):
    """Minimal duck-typed span protocol compatible with OpenTelemetry spans."""

    def set_attribute(self, key: str, value: Any) -> Any: ...

    def set_status(self, status: Any, description: str | None = None) -> Any: ...


class _NoopSpan:
    """Zero-cost fallback span when telemetry is inactive."""

    __slots__ = ()

    def set_attribute(self, key: str, value: Any) -> None:
        del key, value

    def set_status(self, status: Any, description: str | None = None) -> None:
        del status, description

    def get_span_context(self) -> None:
        return None


_NOOP_SPAN = _NoopSpan()

_GEOSERVICES_SUBTYPES: tuple[tuple[str, str], ...] = (
    ("/featureserver", "geoservices-feature-service"),
    ("/mapserver", "geoservices-map-service"),
    ("/imageserver", "geoservices-image-service"),
    ("/vectortileserver", "geoservices-vector-tiles"),
    ("/naserver", "geoservices-routing"),
    ("/geometryserver", "geoservices-geometry"),
)

_PROTOCOL_PATH_PREFIXES: tuple[tuple[str, str], ...] = (
    ("/ogc/features", "ogc-features"),
    ("/ogc/styles", "ogc-styles"),
    ("/ogc/tiles", "ogc-tiles"),
    ("/ogc/maps", "ogc-maps"),
    ("/ogc/records", "ogc-records"),
    ("/ogc/processes", "ogc-processes"),
    ("/ogc/coverages", "ogc-coverages"),
    ("/odata", "odata"),
    ("/stac", "stac"),
    ("/wfs", "wfs"),
    ("/wms", "wms"),
    ("/wmts", "wmts"),
    ("/wcs", "wcs"),
    ("/terrain", "terrain"),
    ("/zarr", "zarr"),
    ("/pmtiles", "pmtiles"),
    ("/api/v1/admin", "admin"),
    ("/api/v1/streaming", "realtime"),
    ("/mcp", "mcp"),
)


def _load_trace_module() -> Any | None:
    try:
        return importlib.import_module("opentelemetry.trace")
    except ImportError:
        return None


def _load_otel_modules() -> tuple[Any, Any, Any] | None:
    try:
        trace_mod = importlib.import_module("opentelemetry.trace")
        metrics_mod = importlib.import_module("opentelemetry.metrics")
    except ImportError:
        return None
    try:
        propagate_mod: Any = importlib.import_module("opentelemetry.propagate")
    except ImportError:
        propagate_mod = None
    return trace_mod, metrics_mod, propagate_mod


def is_otel_available() -> bool:
    """Return ``True`` when ``opentelemetry-api`` can be imported."""
    return _load_otel_modules() is not None


def _is_span_recording(span: Any) -> bool:
    if span is None or span is _NOOP_SPAN:
        return False
    checker = getattr(span, "is_recording", None)
    return bool(checker()) if callable(checker) else True


def infer_protocol(url_or_path: Any) -> str:
    """Infer a canonical ``honua.sdk.protocol`` tag from a request URL or path."""
    raw = str(getattr(url_or_path, "path", url_or_path) or "")
    lower = raw.lower()
    if "/rest/services" in lower:
        for marker, protocol in _GEOSERVICES_SUBTYPES:
            if marker in lower:
                return protocol
        return "geoservices"
    for prefix, protocol in _PROTOCOL_PATH_PREFIXES:
        if prefix in lower:
            return protocol
    return "http"


def _span_context(span: Any) -> Any | None:
    get_ctx = getattr(span, "get_span_context", None)
    if not callable(get_ctx):
        return None
    return get_ctx()


def _format_traceparent(span: Any) -> str | None:
    ctx = _span_context(span)
    if ctx is None:
        return None
    trace_id = getattr(ctx, "trace_id", 0)
    span_id = getattr(ctx, "span_id", 0)
    if not isinstance(trace_id, int) or not isinstance(span_id, int) or trace_id <= 0 or span_id <= 0:
        return None
    raw_flags = getattr(ctx, "trace_flags", 1)
    flags = int(raw_flags) if isinstance(raw_flags, int) and not isinstance(raw_flags, bool) else 1
    return f"00-{trace_id:032x}-{span_id:016x}-{flags & 0xFF:02x}"


def _format_tracestate(span: Any) -> str | None:
    ctx = _span_context(span)
    raw = getattr(ctx, "trace_state", None) if ctx is not None else None
    if raw is None:
        return None
    to_header = getattr(raw, "to_header", None)
    if callable(to_header):
        rendered = str(to_header()).strip()
        return rendered or None
    if isinstance(raw, str):
        stripped = raw.strip()
        return stripped or None
    if isinstance(raw, Mapping):
        pairs = [f"{k}={v}" for k, v in raw.items() if str(k).strip() and str(v).strip()]
        return ",".join(pairs) if pairs else None
    return None


def _build_base_attributes(protocol: str, status_code: str | int | None = None) -> dict[str, str]:
    attrs: dict[str, str] = {ATTR_PROTOCOL: protocol}
    if status_code is not None:
        code_text = str(status_code).strip()
        if code_text:
            attrs[ATTR_STATUS_CODE] = code_text
    return attrs


def _inject_from_propagator(
    propagator: Any,
    headers: MutableMapping[str, str],
    existing_lower: set[str],
) -> None:
    inject = getattr(propagator, "inject", None)
    if not callable(inject):
        return
    carrier: dict[str, str] = {}
    inject(carrier)
    for key, value in carrier.items():
        lowered = key.lower()
        if lowered not in existing_lower and value:
            headers[key] = value
            existing_lower.add(lowered)


def _inject_w3c_headers(
    headers: MutableMapping[str, str],
    propagator: Any | None,
    span: Any | None,
) -> None:
    existing_lower = {k.lower() for k in headers}
    if "traceparent" in existing_lower:
        return
    if propagator is not None:
        _inject_from_propagator(propagator, headers, existing_lower)
    if span is None or span is _NOOP_SPAN:
        return
    if "traceparent" not in existing_lower:
        formatted = _format_traceparent(span)
        if formatted is not None:
            headers["traceparent"] = formatted
            existing_lower.add("traceparent")
    if "traceparent" in existing_lower and "tracestate" not in existing_lower:
        tracestate = _format_tracestate(span)
        if tracestate is not None:
            headers["tracestate"] = tracestate


def _inject_w3c_grpc_metadata(
    metadata: Sequence[tuple[str, str]],
    propagator: Any | None,
    span: Any | None,
) -> list[tuple[str, str]]:
    result = list(metadata)
    carrier: dict[str, str] = {}
    existing_lower: set[str] = set()
    for key, value in result:
        lowered = key.lower()
        existing_lower.add(lowered)
        if lowered in {"traceparent", "tracestate"} and lowered not in carrier:
            carrier[lowered] = value
    _inject_w3c_headers(carrier, propagator, span)
    for key, value in carrier.items():
        lowered = key.lower()
        if lowered not in existing_lower and value:
            result.append((lowered, value))
            existing_lower.add(lowered)
    return result
