"""Semantic constants, protocol inference, and no-op span primitives for HonuaTelemetry."""

from __future__ import annotations

import importlib
from dataclasses import dataclass
from typing import Any, Protocol

SOURCE_NAME = "Honua.Sdk"
METER_NAME = "Honua.Sdk"
REQUEST_DURATION_METRIC_NAME = "honua.client.request.duration"
REQUEST_ERRORS_METRIC_NAME = "honua.client.request.errors"

ATTR_PROTOCOL = "honua.sdk.protocol"
ATTR_STATUS_CODE = "honua.sdk.status_code"
ATTR_ERROR_TYPE = "error.type"
ATTR_HTTP_METHOD = "http.request.method"
ATTR_URL_PATH = "url.path"

_HTTP_ERROR_STATUS_THRESHOLD = 400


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


def _format_traceparent(span: Any) -> str | None:
    get_ctx = getattr(span, "get_span_context", None)
    if not callable(get_ctx):
        return None
    ctx = get_ctx()
    if ctx is None:
        return None
    trace_id = getattr(ctx, "trace_id", 0)
    span_id = getattr(ctx, "span_id", 0)
    if not isinstance(trace_id, int) or not isinstance(span_id, int) or trace_id <= 0 or span_id <= 0:
        return None
    raw_flags = getattr(ctx, "trace_flags", 1)
    flags = int(raw_flags) if isinstance(raw_flags, int) and not isinstance(raw_flags, bool) else 1
    return f"00-{trace_id:032x}-{span_id:016x}-{flags & 0xFF:02x}"


def _build_base_attributes(protocol: str, status_code: str | int | None = None) -> dict[str, str]:
    attrs: dict[str, str] = {ATTR_PROTOCOL: protocol}
    if status_code is not None:
        code_text = str(status_code).strip()
        if code_text:
            attrs[ATTR_STATUS_CODE] = code_text
    return attrs


@dataclass
class _RequestObservation:
    """Mutable state carried inside a :meth:`HonuaTelemetry.observe_http_request` block."""

    span: Any
    protocol: str
    start_time: float
    status_code: int | None = None
    error_type: str | None = None
    error_description: str | None = None

    def record_response(self, status_code: int) -> None:
        self.status_code = status_code
        if self.span is not _NOOP_SPAN:
            self.span.set_attribute(ATTR_STATUS_CODE, str(status_code))
        if status_code >= _HTTP_ERROR_STATUS_THRESHOLD:
            self.error_type = str(status_code)
            self.error_description = f"HTTP {status_code}"

    def record_exception(self, exc: BaseException) -> None:
        self.error_type = type(exc).__name__
        self.error_description = str(exc) or type(exc).__name__
