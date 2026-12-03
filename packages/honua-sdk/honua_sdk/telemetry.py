"""Optional zero-overhead OpenTelemetry instrumentation for Honua Python SDK.

Emits client spans, request duration histograms, request error counters, and
W3C ``traceparent`` context propagation when ``opentelemetry-api`` is installed
(or when a custom tracer/meter/propagator is registered via
:func:`configure_telemetry`).

When ``opentelemetry-api`` is absent and no custom hooks are configured, every
instrumentation call takes a fast boolean no-op path with zero runtime
overhead and no external dependencies.

Semantic conventions match the cross-SDK ``HonuaTelemetry`` contract:

- Instrumentation scope / meter name: ``"Honua.Sdk"``
- Duration histogram: ``"honua.client.request.duration"`` (unit ``"s"``)
- Error counter: ``"honua.client.request.errors"`` (unit ``"{error}"``)
- Attributes: ``"honua.sdk.protocol"``, ``"honua.sdk.status_code"``,
  ``"error.type"``, ``"http.request.method"``, ``"url.path"``
"""

from __future__ import annotations

import importlib
import time
from collections.abc import Iterator, Mapping, MutableMapping
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Protocol

__all__ = [
    "ATTR_ERROR_TYPE",
    "ATTR_HTTP_METHOD",
    "ATTR_PROTOCOL",
    "ATTR_STATUS_CODE",
    "ATTR_URL_PATH",
    "METER_NAME",
    "REQUEST_DURATION_METRIC_NAME",
    "REQUEST_ERRORS_METRIC_NAME",
    "SOURCE_NAME",
    "HonuaTelemetry",
    "TelemetrySpan",
    "configure_telemetry",
    "get_telemetry",
    "infer_protocol",
    "is_otel_available",
    "reset_telemetry",
]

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


_GEOSERVICES_SUBTYPES: tuple[tuple[str, str], ...] = (
    ("/featureserver", "geoservices-feature-service"),
    ("/mapserver", "geoservices-map-service"),
    ("/imageserver", "geoservices-image-service"),
    ("/vectortileserver", "geoservices-vector-tiles"),
    ("/naserver", "geoservices-routing"),
    ("/geometryserver", "geoservices-geometry"),
)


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


class HonuaTelemetry:
    """Zero-overhead optional OpenTelemetry facade for Honua SDK transports."""

    def __init__(
        self,
        *,
        tracer: Any | None = None,
        meter: Any | None = None,
        propagator: Any | None = None,
        enabled: bool | None = None,
        trace_mod: Any | None = None,
    ) -> None:
        self._trace_mod = trace_mod
        self._tracer = tracer
        self._meter = meter
        self._propagator = propagator
        self._duration_histogram: Any | None = None
        self._error_counter: Any | None = None
        if enabled is False:
            self._active = False
            self._initialized = True
        elif tracer is not None or meter is not None or propagator is not None:
            self._active = True
            self._initialized = True
            self._init_instruments()
        else:
            self._active = False
            self._initialized = False

    def _ensure_initialized(self) -> bool:
        if self._initialized:
            return self._active
        self._initialized = True
        loaded = _load_otel_modules()
        if loaded is None:
            self._active = False
            return False
        trace_mod, metrics_mod, propagate_mod = loaded
        self._trace_mod = trace_mod
        self._tracer = trace_mod.get_tracer(SOURCE_NAME)
        self._meter = metrics_mod.get_meter(METER_NAME)
        self._propagator = propagate_mod
        self._init_instruments()
        self._active = True
        return True

    def _init_instruments(self) -> None:
        if self._meter is None:
            return
        self._duration_histogram = self._meter.create_histogram(
            REQUEST_DURATION_METRIC_NAME,
            unit="s",
            description="Duration of outbound Honua SDK client requests.",
        )
        self._error_counter = self._meter.create_counter(
            REQUEST_ERRORS_METRIC_NAME,
            unit="{error}",
            description="Number of failed outbound Honua SDK client requests.",
        )

    @property
    def active(self) -> bool:
        """Whether OpenTelemetry instrumentation is active."""
        return self._ensure_initialized()

    @contextmanager
    def start_client_span(
        self,
        operation_name: str,
        *,
        protocol: str,
        attributes: Mapping[str, Any] | None = None,
    ) -> Iterator[Any]:
        """Start a ``CLIENT`` span when instrumentation is active, else yield a no-op span."""
        if not self._ensure_initialized() or self._tracer is None:
            yield _NOOP_SPAN
            return

        span_attrs: dict[str, Any] = {ATTR_PROTOCOL: protocol}
        if attributes:
            span_attrs.update(attributes)

        span_kind = None
        if self._trace_mod is not None:
            span_kind_enum = getattr(self._trace_mod, "SpanKind", None)
            span_kind = getattr(span_kind_enum, "CLIENT", None)

        kwargs: dict[str, Any] = {"attributes": span_attrs}
        if span_kind is not None:
            kwargs["kind"] = span_kind

        with self._tracer.start_as_current_span(operation_name, **kwargs) as span:
            yield span

    def inject_trace_context(
        self,
        headers: MutableMapping[str, str],
        *,
        span: Any | None = None,
    ) -> None:
        """Inject W3C ``traceparent`` / trace context into outbound *headers* if absent."""
        if not self._ensure_initialized():
            return
        # Never clobber an explicit caller-supplied traceparent header.
        has_traceparent = any(k.lower() == "traceparent" for k in headers)
        if self._propagator is not None and not has_traceparent:
            inject = getattr(self._propagator, "inject", None)
            if callable(inject):
                inject(headers)
                has_traceparent = any(k.lower() == "traceparent" for k in headers)
        if not has_traceparent and span is not None and span is not _NOOP_SPAN:
            formatted = _format_traceparent(span)
            if formatted is not None:
                headers["traceparent"] = formatted

    def record_request_duration(
        self,
        duration_seconds: float,
        *,
        protocol: str,
        status_code: str | int | None = None,
    ) -> None:
        """Record an outbound SDK request duration in seconds."""
        if not self._ensure_initialized() or self._duration_histogram is None:
            return
        self._duration_histogram.record(
            max(0.0, float(duration_seconds)),
            _build_base_attributes(protocol, status_code),
        )

    def record_request_error(
        self,
        *,
        protocol: str,
        error_type: str,
        status_code: str | int | None = None,
    ) -> None:
        """Increment the outbound SDK request error counter."""
        if not self._ensure_initialized() or self._error_counter is None:
            return
        attrs = _build_base_attributes(protocol, status_code)
        attrs[ATTR_ERROR_TYPE] = error_type
        self._error_counter.add(1, attrs)

    def record_span_error(
        self,
        span: Any,
        *,
        error_type: str,
        description: str | None = None,
    ) -> None:
        """Mark *span* as failed with ``error.type`` and OpenTelemetry error status."""
        if span is None or span is _NOOP_SPAN:
            return
        span.set_attribute(ATTR_ERROR_TYPE, error_type)
        status_code_enum = getattr(self._trace_mod, "StatusCode", None) if self._trace_mod is not None else None
        error_code = getattr(status_code_enum, "ERROR", "ERROR")
        status_cls = getattr(self._trace_mod, "Status", None) if self._trace_mod is not None else None
        if callable(status_cls):
            span.set_status(status_cls(error_code, description))
        else:
            span.set_status(error_code, description)

    @contextmanager
    def observe_http_request(
        self,
        *,
        method: str,
        url_or_path: Any,
        headers: MutableMapping[str, str],
        protocol: str | None = None,
    ) -> Iterator[_RequestObservation]:
        """Observe one outbound HTTP request end-to-end (span + traceparent + metrics)."""
        if not self._ensure_initialized():
            yield _RequestObservation(span=_NOOP_SPAN, protocol=protocol or "http", start_time=0.0)
            return

        resolved_protocol = protocol or infer_protocol(url_or_path)
        path = str(getattr(url_or_path, "path", url_or_path) or "/")
        method_upper = method.upper()
        operation_name = f"honua.{resolved_protocol} {method_upper}"
        start = time.perf_counter()

        with self.start_client_span(
            operation_name,
            protocol=resolved_protocol,
            attributes={
                ATTR_HTTP_METHOD: method_upper,
                ATTR_URL_PATH: path,
            },
        ) as span:
            self.inject_trace_context(headers, span=span)
            obs = _RequestObservation(span=span, protocol=resolved_protocol, start_time=start)
            try:
                yield obs
            except BaseException as exc:
                obs.record_exception(exc)
                raise
            finally:
                elapsed = time.perf_counter() - start
                self.record_request_duration(
                    elapsed,
                    protocol=resolved_protocol,
                    status_code=obs.status_code,
                )
                if obs.error_type is not None:
                    self.record_span_error(
                        span,
                        error_type=obs.error_type,
                        description=obs.error_description,
                    )
                    self.record_request_error(
                        protocol=resolved_protocol,
                        error_type=obs.error_type,
                        status_code=obs.status_code,
                    )


_DEFAULT_TELEMETRY: HonuaTelemetry = HonuaTelemetry()


def get_telemetry() -> HonuaTelemetry:
    """Return the active process-wide :class:`HonuaTelemetry` instance."""
    return _DEFAULT_TELEMETRY


def configure_telemetry(
    *,
    tracer: Any | None = None,
    meter: Any | None = None,
    propagator: Any | None = None,
    enabled: bool | None = None,
) -> HonuaTelemetry:
    """Configure the active :class:`HonuaTelemetry` instance used by SDK transports."""
    global _DEFAULT_TELEMETRY  # noqa: PLW0603
    _DEFAULT_TELEMETRY = HonuaTelemetry(
        tracer=tracer,
        meter=meter,
        propagator=propagator,
        enabled=enabled,
    )
    return _DEFAULT_TELEMETRY


def reset_telemetry() -> HonuaTelemetry:
    """Reset the active telemetry instance to automatic optional-dependency discovery."""
    global _DEFAULT_TELEMETRY  # noqa: PLW0603
    _DEFAULT_TELEMETRY = HonuaTelemetry()
    return _DEFAULT_TELEMETRY
