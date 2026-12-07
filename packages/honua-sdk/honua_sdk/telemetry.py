"""Optional zero-overhead OpenTelemetry instrumentation for Honua Python SDK.

Emits client spans, request counters, request duration histograms, error/retry
counters, failure-receipt attributes, and W3C ``traceparent`` / ``tracestate``
context propagation across HTTP and gRPC transports when ``opentelemetry-api``
is installed (or when explicit providers are registered via
:func:`configure_telemetry`).
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Iterator, Mapping, MutableMapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from ._telemetry_observations import _BaseObservation, _GrpcObservation, _RequestObservation
from ._telemetry_protocol import (
    _NOOP_SPAN,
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
    ATTR_RPC_GRPC_STATUS_CODE,
    ATTR_RPC_METHOD,
    ATTR_RPC_SERVICE,
    ATTR_RPC_SYSTEM,
    ATTR_STATUS_CODE,
    ATTR_URL_PATH,
    METER_NAME,
    REQUEST_COUNT_METRIC_NAME,
    REQUEST_DURATION_METRIC_NAME,
    REQUEST_ERRORS_METRIC_NAME,
    REQUEST_RETRIES_METRIC_NAME,
    SOURCE_NAME,
    TelemetrySpan,
    _build_base_attributes,
    _inject_w3c_grpc_metadata,
    _inject_w3c_headers,
    _is_span_recording,
    _load_otel_modules,
    _load_trace_module,
    infer_protocol,
    is_otel_available,
)

__all__ = [
    "ATTR_ERROR_TYPE",
    "ATTR_FAILURE_CODE",
    "ATTR_FAILURE_CORRELATION_ID",
    "ATTR_FAILURE_KIND",
    "ATTR_FAILURE_RETRYABLE",
    "ATTR_FAILURE_RETRY_AFTER_SECONDS",
    "ATTR_HTTP_METHOD",
    "ATTR_PROTOCOL",
    "ATTR_RETRY_BACKOFF_SECONDS",
    "ATTR_RETRY_COUNT",
    "ATTR_RETRY_REASON",
    "ATTR_RPC_GRPC_STATUS_CODE",
    "ATTR_RPC_METHOD",
    "ATTR_RPC_SERVICE",
    "ATTR_RPC_SYSTEM",
    "ATTR_STATUS_CODE",
    "ATTR_URL_PATH",
    "METER_NAME",
    "REQUEST_COUNT_METRIC_NAME",
    "REQUEST_DURATION_METRIC_NAME",
    "REQUEST_ERRORS_METRIC_NAME",
    "REQUEST_RETRIES_METRIC_NAME",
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
        self._request_counter: Any | None = None
        self._duration_histogram: Any | None = None
        self._error_counter: Any | None = None
        self._retry_counter: Any | None = None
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
        self._request_counter = self._meter.create_counter(
            REQUEST_COUNT_METRIC_NAME,
            unit="{request}",
            description="Total number of outbound Honua SDK client requests.",
        )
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
        self._retry_counter = self._meter.create_counter(
            REQUEST_RETRIES_METRIC_NAME,
            unit="{retry}",
            description="Number of outbound Honua SDK client request retries.",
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
        kwargs: dict[str, Any] = {"attributes": span_attrs}
        span_kind_enum = getattr(self._trace_mod, "SpanKind", None) if self._trace_mod is not None else None
        span_kind = getattr(span_kind_enum, "CLIENT", None)
        if span_kind is not None:
            kwargs["kind"] = span_kind
        with self._tracer.start_as_current_span(operation_name, **kwargs) as span:
            yield span

    def inject_trace_context(self, headers: MutableMapping[str, str], *, span: Any | None = None) -> None:
        """Inject W3C ``traceparent`` and ``tracestate`` into outbound *headers* if absent."""
        if not self._ensure_initialized():
            return
        _inject_w3c_headers(headers, self._propagator, span)

    def inject_grpc_metadata(
        self, metadata: Sequence[tuple[str, str]], *, span: Any | None = None
    ) -> list[tuple[str, str]]:
        """Return gRPC metadata with W3C ``traceparent`` / ``tracestate`` appended if absent."""
        if not self._ensure_initialized():
            return list(metadata)
        return _inject_w3c_grpc_metadata(metadata, self._propagator, span)

    def record_request_count(self, *, protocol: str, status_code: str | int | None = None) -> None:
        """Increment the outbound SDK request counter."""
        if not self._ensure_initialized() or self._request_counter is None:
            return
        self._request_counter.add(1, _build_base_attributes(protocol, status_code))

    def record_request_duration(
        self, duration_seconds: float, *, protocol: str, status_code: str | int | None = None
    ) -> None:
        """Record an outbound SDK request duration in seconds."""
        if not self._ensure_initialized() or self._duration_histogram is None:
            return
        self._duration_histogram.record(
            max(0.0, float(duration_seconds)),
            _build_base_attributes(protocol, status_code),
        )

    def record_request_error(self, *, protocol: str, error_type: str, status_code: str | int | None = None) -> None:
        """Increment the outbound SDK request error counter."""
        if not self._ensure_initialized() or self._error_counter is None:
            return
        attrs = _build_base_attributes(protocol, status_code)
        attrs[ATTR_ERROR_TYPE] = error_type
        self._error_counter.add(1, attrs)

    def record_request_retry(self, *, protocol: str, reason: str, status_code: str | int | None = None) -> None:
        """Increment the outbound SDK request retry counter."""
        if not self._ensure_initialized() or self._retry_counter is None:
            return
        attrs = _build_base_attributes(protocol, status_code)
        if reason:
            attrs[ATTR_RETRY_REASON] = reason
        self._retry_counter.add(1, attrs)

    def record_span_error(self, span: Any, *, error_type: str, description: str | None = None) -> None:
        """Mark *span* as failed with ``error.type`` and OpenTelemetry error status."""
        if not _is_span_recording(span):
            return
        span.set_attribute(ATTR_ERROR_TYPE, error_type)
        status_code_enum = getattr(self._trace_mod, "StatusCode", None) if self._trace_mod is not None else None
        error_code = getattr(status_code_enum, "ERROR", "ERROR")
        status_cls = getattr(self._trace_mod, "Status", None) if self._trace_mod is not None else None
        if callable(status_cls):
            span.set_status(status_cls(error_code, description))
        else:
            span.set_status(error_code, description)

    def _finish_observation(self, obs: _BaseObservation) -> None:
        if _is_span_recording(obs.span):
            obs.span.set_attribute(ATTR_RETRY_COUNT, obs.retry_count)
        elapsed = time.perf_counter() - obs.start_time
        self.record_request_count(protocol=obs.protocol, status_code=obs.status_code)
        self.record_request_duration(elapsed, protocol=obs.protocol, status_code=obs.status_code)
        if obs.error_type is not None:
            self.record_span_error(obs.span, error_type=obs.error_type, description=obs.error_description)
            self.record_request_error(protocol=obs.protocol, error_type=obs.error_type, status_code=obs.status_code)

    @contextmanager
    def observe_http_request(self, request: Any, *, protocol: str | None = None) -> Iterator[_RequestObservation]:
        """Observe one outbound ``httpx.Request`` end-to-end (span + W3C context + metrics)."""
        if not self._ensure_initialized():
            yield _RequestObservation(span=_NOOP_SPAN, protocol=protocol or "http", start_time=0.0)
            return

        url_or_path = getattr(request, "url", "/")
        headers: MutableMapping[str, str] = getattr(request, "headers", {})
        resolved_protocol = protocol or infer_protocol(url_or_path)
        path = str(getattr(url_or_path, "path", url_or_path) or "/")
        method_upper = str(getattr(request, "method", "GET")).upper()
        start = time.perf_counter()

        with self.start_client_span(
            f"honua.{resolved_protocol} {method_upper}",
            protocol=resolved_protocol,
            attributes={ATTR_HTTP_METHOD: method_upper, ATTR_URL_PATH: path},
        ) as span:
            self.inject_trace_context(headers, span=span)
            obs = _RequestObservation(span=span, protocol=resolved_protocol, start_time=start, telemetry=self)
            try:
                yield obs
            except BaseException as exc:
                obs.record_exception(exc)
                raise
            finally:
                self._finish_observation(obs)

    @contextmanager
    def observe_grpc_call(
        self,
        service: str,
        method: str,
        *,
        metadata: Sequence[tuple[str, str]] | None = None,
    ) -> Iterator[_GrpcObservation]:
        """Observe one outbound gRPC unary or streaming call end-to-end."""
        base_metadata: Sequence[tuple[str, str]] = metadata if metadata is not None else ()
        if not self._ensure_initialized():
            yield _GrpcObservation(span=_NOOP_SPAN, protocol="grpc", start_time=0.0, metadata=base_metadata)
            return

        start = time.perf_counter()
        with self.start_client_span(
            f"honua.grpc /{service}/{method}",
            protocol="grpc",
            attributes={ATTR_RPC_SYSTEM: "grpc", ATTR_RPC_SERVICE: service, ATTR_RPC_METHOD: method},
        ) as span:
            injected = self.inject_grpc_metadata(base_metadata, span=span)
            obs = _GrpcObservation(span=span, protocol="grpc", start_time=start, telemetry=self, metadata=injected)
            try:
                yield obs
                if obs.grpc_status_code is None:
                    obs.record_ok()
            except GeneratorExit:
                if obs.grpc_status_code is None:
                    obs.record_ok()
                raise
            except asyncio.CancelledError:
                obs.record_cancelled()
                raise
            except BaseException as exc:
                obs.record_exception(exc)
                raise
            finally:
                self._finish_observation(obs)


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
