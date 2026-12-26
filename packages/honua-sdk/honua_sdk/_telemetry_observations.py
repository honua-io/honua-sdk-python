"""HTTP and gRPC request observation state and failure-receipt mapping for HonuaTelemetry."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from ._error_receipts import _grpc_code_number, _http_failure_receipt
from ._http import parse_retry_after
from ._masked_printing import print_without_credentials
from ._retry_core import _read_buffered_json_mapping, extract_geoservices_error
from ._telemetry_protocol import (
    _NOOP_SPAN,
    ATTR_FAILURE_CODE,
    ATTR_FAILURE_CORRELATION_ID,
    ATTR_FAILURE_KIND,
    ATTR_FAILURE_RETRY_AFTER_SECONDS,
    ATTR_FAILURE_RETRYABLE,
    ATTR_RETRY_BACKOFF_SECONDS,
    ATTR_RETRY_COUNT,
    ATTR_RETRY_REASON,
    ATTR_RPC_GRPC_STATUS_CODE,
    ATTR_STATUS_CODE,
    _is_span_recording,
)
from .errors import HonuaGrpcError, TerminalFailureReceipt

_HTTP_OK_STATUS = 200
_HTTP_ERROR_STATUS_THRESHOLD = 400
_GRPC_OK_CODE = 0
_GRPC_CANCELLED_CODE = 1
_GRPC_UNKNOWN_CODE = 2
_RETRY_EVENT_NAME = "honua.sdk.retry"


def _apply_failure_receipt_attributes(span: Any, receipt: TerminalFailureReceipt) -> None:
    if not _is_span_recording(span):
        return
    span.set_attribute(ATTR_FAILURE_KIND, receipt.kind.value)
    span.set_attribute(ATTR_FAILURE_CODE, receipt.code)
    span.set_attribute(ATTR_FAILURE_RETRYABLE, receipt.retryable)
    if receipt.correlation_id:
        span.set_attribute(ATTR_FAILURE_CORRELATION_ID, receipt.correlation_id)
    if receipt.retry_after_seconds is not None:
        span.set_attribute(ATTR_FAILURE_RETRY_AFTER_SECONDS, receipt.retry_after_seconds)


def _extract_grpc_previous_attempts(receipt: TerminalFailureReceipt) -> int:
    for mapping in (receipt.protocol_metadata.trailing, receipt.protocol_metadata.initial):
        values = mapping.get("grpc-previous-rpc-attempts")
        if not values:
            continue
        try:
            parsed = int(values[0].strip())
        except ValueError:
            continue
        if parsed > 0:
            return parsed
    return 0


def _build_http_failure_receipt(
    response: Any,
    *,
    protocol_code: int | None = None,
) -> TerminalFailureReceipt:
    headers = getattr(response, "headers", None)
    retry_after = parse_retry_after(headers.get("retry-after")) if headers is not None else None
    body = _read_buffered_json_mapping(response)
    return _http_failure_receipt(
        transport_status=int(response.status_code),
        body=body,
        headers=headers,
        protocol_code=protocol_code,
        retry_after_seconds=retry_after,
    )


@dataclass
class _BaseObservation:
    """Shared span, retry, and failure-receipt state for HTTP and gRPC observations."""

    span: Any
    protocol: str
    start_time: float
    telemetry: Any | None = None
    status_code: str | int | None = None
    error_type: str | None = None
    error_description: str | None = None
    retry_count: int = 0
    backoff_seconds: float = 0.0

    def record_retry(
        self,
        delay_seconds: float,
        *,
        reason: str,
        status_code: str | int | None = None,
    ) -> None:
        """Record one retry attempt, backoff delay, span event, and retry metric."""
        if self.span is _NOOP_SPAN and self.telemetry is None:
            return
        self.retry_count += 1
        delay = max(0.0, float(delay_seconds))
        self.backoff_seconds += delay
        self._annotate_retry_span(delay, reason)
        if self.telemetry is not None:
            self.telemetry.record_request_retry(
                protocol=self.protocol,
                reason=reason,
                status_code=status_code,
            )

    def _annotate_retry_span(self, delay: float, reason: str) -> None:
        if not _is_span_recording(self.span):
            return
        self.span.set_attribute(ATTR_RETRY_COUNT, self.retry_count)
        self.span.set_attribute(ATTR_RETRY_BACKOFF_SECONDS, self.backoff_seconds)
        self.span.set_attribute(ATTR_RETRY_REASON, reason)
        add_event = getattr(self.span, "add_event", None)
        if callable(add_event):
            add_event(
                _RETRY_EVENT_NAME,
                {
                    ATTR_RETRY_COUNT: self.retry_count,
                    ATTR_RETRY_BACKOFF_SECONDS: delay,
                    ATTR_RETRY_REASON: reason,
                },
            )

    def record_failure_receipt(self, receipt: TerminalFailureReceipt) -> None:
        """Attach structured Honua failure-receipt attributes to the active span."""
        _apply_failure_receipt_attributes(self.span, receipt)


@dataclass
class _RequestObservation(_BaseObservation):
    """Mutable state carried inside a :meth:`HonuaTelemetry.observe_http_request` block."""

    def record_response(self, status_code: int) -> None:
        self.status_code = status_code
        if _is_span_recording(self.span):
            self.span.set_attribute(ATTR_STATUS_CODE, str(status_code))
        if status_code >= _HTTP_ERROR_STATUS_THRESHOLD:
            self.error_type = str(status_code)
            self.error_description = f"HTTP {status_code}"

    def record_http_response(self, response: Any) -> None:
        """Record HTTP status and, on failure responses, Honua failure-receipt attributes."""
        if self.span is _NOOP_SPAN and self.telemetry is None:
            return
        status_code = int(response.status_code)
        self.record_response(status_code)
        if status_code >= _HTTP_ERROR_STATUS_THRESHOLD:
            if _is_span_recording(self.span):
                self.record_failure_receipt(_build_http_failure_receipt(response))
            return
        if status_code == _HTTP_OK_STATUS:
            self._record_geoservices_envelope_failure(response)

    def _record_geoservices_envelope_failure(self, response: Any) -> None:
        geo_error = extract_geoservices_error(response)
        if geo_error is None:
            return
        code = geo_error.get("code")
        protocol_code = code if isinstance(code, int) and not isinstance(code, bool) else None
        receipt = _build_http_failure_receipt(response, protocol_code=protocol_code)
        self.error_type = str(protocol_code) if protocol_code is not None else receipt.code
        self.error_description = f"GeoServices {protocol_code}" if protocol_code is not None else receipt.code
        self.record_failure_receipt(receipt)

    def record_exception(self, exc: BaseException) -> None:
        self.error_type = type(exc).__name__
        self.error_description = str(exc) or type(exc).__name__


@print_without_credentials
@dataclass
class _GrpcObservation(_BaseObservation):
    """Mutable state carried inside a :meth:`HonuaTelemetry.observe_grpc_call` block."""

    metadata: Sequence[tuple[str, str]] = ()
    grpc_status_code: int | None = None

    def _set_grpc_status(self, code_number: int, status_name: str) -> None:
        self.grpc_status_code = code_number
        self.status_code = status_name
        if _is_span_recording(self.span):
            self.span.set_attribute(ATTR_RPC_GRPC_STATUS_CODE, code_number)
            self.span.set_attribute(ATTR_STATUS_CODE, status_name)

    def record_ok(self) -> None:
        self._set_grpc_status(_GRPC_OK_CODE, "OK")

    def record_cancelled(self) -> None:
        self._set_grpc_status(_GRPC_CANCELLED_CODE, "CANCELLED")

    def record_grpc_error(self, exc: HonuaGrpcError) -> None:
        code_number = _grpc_code_number(exc.code)
        status_name = str(getattr(exc.code, "name", code_number))
        self._set_grpc_status(code_number, status_name)
        self.record_failure_receipt(exc.receipt)
        previous_attempts = _extract_grpc_previous_attempts(exc.receipt)
        if self.retry_count == 0 and previous_attempts > 0:
            for _ in range(previous_attempts):
                self.record_retry(0.0, reason=status_name, status_code=status_name)
        if code_number != _GRPC_CANCELLED_CODE:
            self.error_type = status_name
            self.error_description = exc.message or status_name

    def record_exception(self, exc: BaseException) -> None:
        if isinstance(exc, HonuaGrpcError):
            self.record_grpc_error(exc)
            return
        self._set_grpc_status(_GRPC_UNKNOWN_CODE, "UNKNOWN")
        self.error_type = type(exc).__name__
        self.error_description = str(exc) or type(exc).__name__
