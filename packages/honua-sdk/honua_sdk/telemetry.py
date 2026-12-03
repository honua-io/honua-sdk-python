"""Optional zero-overhead OpenTelemetry instrumentation for Honua Python SDK.

Emits client spans, request duration histograms, request error counters, and
W3C ``traceparent`` context propagation when ``opentelemetry-api`` is installed
(or when a custom tracer/meter/propagator is registered via
:func:`configure_telemetry`).
"""

from __future__ import annotations

import time
from collections.abc import Iterator, Mapping, MutableMapping
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from ._telemetry_protocol import (
    _NOOP_SPAN,
    ATTR_ERROR_TYPE,
    ATTR_HTTP_METHOD,
    ATTR_PROTOCOL,
    ATTR_STATUS_CODE,
    ATTR_URL_PATH,
    METER_NAME,
    REQUEST_DURATION_METRIC_NAME,
    REQUEST_ERRORS_METRIC_NAME,
    SOURCE_NAME,
    TelemetrySpan,
    _build_base_attributes,
    _format_traceparent,
    _load_otel_modules,
    _load_trace_module,
    _RequestObservation,
    infer_protocol,
    is_otel_available,
)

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
    "TelemetryConfig",
    "TelemetrySpan",
    "configure_telemetry",
    "disable_telemetry",
    "get_telemetry",
    "infer_protocol",
    "is_otel_available",
    "reset_telemetry",
]


@dataclass(frozen=True)
class TelemetryConfig:
    """Explicit OpenTelemetry providers or disable toggle for :class:`HonuaTelemetry`."""

    tracer: Any | None = None
    meter: Any | None = None
    propagator: Any | None = None
    enabled: bool | None = None


class HonuaTelemetry:
    """Zero-overhead optional OpenTelemetry facade for Honua SDK transports."""

    def __init__(self, config: TelemetryConfig | None = None) -> None:
        cfg = config or TelemetryConfig()
        self._trace_mod: Any | None = None
        self._tracer = cfg.tracer
        self._meter = cfg.meter
        self._propagator = cfg.propagator
        self._duration_histogram: Any | None = None
        self._error_counter: Any | None = None
        if cfg.enabled is False:
            self._active = False
            self._initialized = True
        elif cfg.tracer is not None or cfg.meter is not None or cfg.propagator is not None:
            self._trace_mod = _load_trace_module()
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
        request: Any,
        *,
        protocol: str | None = None,
    ) -> Iterator[_RequestObservation]:
        """Observe one outbound ``httpx.Request`` end-to-end (span + traceparent + metrics)."""
        if not self._ensure_initialized():
            yield _RequestObservation(span=_NOOP_SPAN, protocol=protocol or "http", start_time=0.0)
            return

        url_or_path = getattr(request, "url", "/")
        headers: MutableMapping[str, str] = getattr(request, "headers", {})
        resolved_protocol = protocol or infer_protocol(url_or_path)
        path = str(getattr(url_or_path, "path", url_or_path) or "/")
        method_upper = str(getattr(request, "method", "GET")).upper()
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


def configure_telemetry(config: TelemetryConfig | None = None) -> HonuaTelemetry:
    """Configure the active :class:`HonuaTelemetry` instance used by SDK transports."""
    global _DEFAULT_TELEMETRY  # noqa: PLW0603
    _DEFAULT_TELEMETRY = HonuaTelemetry(config)
    return _DEFAULT_TELEMETRY


def disable_telemetry() -> HonuaTelemetry:
    """Explicitly disable OpenTelemetry instrumentation even when ``opentelemetry-api`` is installed."""
    return configure_telemetry(TelemetryConfig(enabled=False))


def reset_telemetry() -> HonuaTelemetry:
    """Reset the active telemetry instance to automatic optional-dependency discovery."""
    global _DEFAULT_TELEMETRY  # noqa: PLW0603
    _DEFAULT_TELEMETRY = HonuaTelemetry()
    return _DEFAULT_TELEMETRY
