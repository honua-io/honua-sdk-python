"""Error types for the Honua Python SDK.

Hierarchy:

* :class:`HonuaError` — root for every SDK failure.

  * :class:`HonuaCapabilityNotSupportedError` — a source/protocol cannot
    satisfy the requested capability.
  * :class:`HonuaIncompleteResultError` — a paged read could not reach the
    last row.
  * :class:`HonuaHttpError` — server returned a non-success HTTP response.

    * :class:`HonuaAuthError` — 401 / 403 (auth or authorization failure).
    * :class:`HonuaNotFoundError` — 404 (resource not found).
    * :class:`HonuaRateLimitError` — 429 (with optional ``retry_after``).
    * :class:`HonuaResponseError` — the server answered with a success status,
      but the body is an error report, a web page or not the requested data.
  * :class:`HonuaTransportError` — request failed before any HTTP response
    (DNS, connect, TLS, read-on-broken-socket, etc.).

    * :class:`HonuaTimeoutError` — the request exceeded its timeout (shared base
      for HTTP, gRPC, geoprocessing, and printing timeouts).
  * :class:`HonuaGrpcError` — gRPC call failed.
  * :class:`HonuaGrpcAuthError` — gRPC ``UNAUTHENTICATED`` / ``PERMISSION_DENIED`` (also a :class:`HonuaAuthError`).
  * :class:`HonuaGrpcNotFoundError` — gRPC ``NOT_FOUND`` (also a :class:`HonuaNotFoundError`).
  * :class:`HonuaGrpcRateLimitError` — gRPC ``RESOURCE_EXHAUSTED`` (also a :class:`HonuaRateLimitError`).
  * :class:`HonuaGrpcTransportError` — no reply arrived, so the outcome of the call is unknown.
  * :class:`HonuaGrpcTimeoutError` — the time limit passed before a reply arrived.

The subclasses of :class:`HonuaHttpError` are drop-in: existing
``except HonuaHttpError`` handlers continue to catch them. Likewise
:class:`HonuaTimeoutError` is a :class:`HonuaTransportError`, so a single
``except HonuaTransportError`` catches both.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Any, TypeAlias

from ._error_text import error_details, explained_message
from ._json_parse_errors import JSON_PARSE_ERRORS
from ._masked_printing import print_without_credentials
from ._redaction import (
    is_credential_name,
    redact_document,
    redact_document_around_features,
    redact_headers,
    redact_text,
)

__all__ = [
    "CogUnsupportedDetails",
    "FailureKind",
    "FieldFailure",
    "HonuaAuthError",
    "HonuaCapabilityNotSupportedError",
    "HonuaCogError",
    "HonuaCogUnsupportedError",
    "HonuaError",
    "HonuaGrpcAuthError",
    "HonuaGrpcError",
    "HonuaGrpcNotFoundError",
    "HonuaGrpcRateLimitError",
    "HonuaGrpcTimeoutError",
    "HonuaGrpcTransportError",
    "HonuaHttpError",
    "HonuaIncompleteResultError",
    "HonuaInvalidFeatureError",
    "HonuaNotFoundError",
    "HonuaRasterBudgetError",
    "HonuaRasterConcurrencyError",
    "HonuaRateLimitError",
    "HonuaResponseError",
    "HonuaTimeoutError",
    "HonuaTransportError",
    "HonuaWcsExceptionError",
    "ProtocolMetadata",
    "RasterBudgetDetails",
    "RasterPromotionHint",
    "TerminalFailureReceipt",
    "WcsExceptionDetails",
]


class FailureKind(StrEnum):
    """Stable failure classes shared across Honua transports."""

    UNKNOWN = "unknown"
    AUTHENTICATION = "authentication"
    AUTHORIZATION = "authorization"
    NOT_FOUND = "not-found"
    VALIDATION = "validation"
    CONFLICT = "conflict"
    THROTTLED = "throttled"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True, slots=True)
class FieldFailure:
    """One field- or item-addressable failure."""

    code: str | None = None
    severity: str | None = None
    path: str | None = None
    field_id: str | None = None
    item_index: int | None = None
    message: str | None = None


ProtocolValues: TypeAlias = Mapping[str, tuple[str, ...]]


@dataclass(frozen=True, slots=True)
class ProtocolMetadata:
    """Safe protocol metadata, separated into initial headers and trailers."""

    initial: ProtocolValues
    trailing: ProtocolValues


@print_without_credentials
@dataclass(frozen=True, slots=True)
class TerminalFailureReceipt:
    """Machine-actionable terminal failure data retained without flattening."""

    transport_status: int | None
    protocol_code: str | None
    kind: FailureKind
    code: str
    retryable: bool
    retry_after_seconds: float | None
    correlation_id: str | None
    field_errors: tuple[FieldFailure, ...]
    protocol_metadata: ProtocolMetadata


_HTTP_KINDS = {
    400: FailureKind.VALIDATION,
    401: FailureKind.AUTHENTICATION,
    403: FailureKind.AUTHORIZATION,
    404: FailureKind.NOT_FOUND,
    409: FailureKind.CONFLICT,
    412: FailureKind.CONFLICT,
    422: FailureKind.VALIDATION,
    428: FailureKind.CONFLICT,
    429: FailureKind.THROTTLED,
    498: FailureKind.AUTHENTICATION,
    499: FailureKind.AUTHENTICATION,
}
_RETRYABLE_HTTP_CODES = frozenset({408, 429, 500, 502, 503, 504})
_SERVER_ERROR_MIN = 500


def _metadata(values: Mapping[str, Any] | None) -> dict[str, tuple[str, ...]]:
    result: dict[str, tuple[str, ...]] = {}
    for key, value in (values or {}).items():
        normalized = str(key).lower()
        if is_credential_name(normalized):
            continue
        sequence = value if isinstance(value, (list, tuple)) else (value,)
        result[normalized] = tuple(
            redact_text(item.decode("utf-8", errors="replace") if isinstance(item, bytes) else str(item))
            for item in sequence
        )
    return result


def _first(metadata: ProtocolValues, *keys: str) -> str | None:
    for key in keys:
        values = metadata.get(key)
        if values:
            return values[0]
    return None


def _kind(value: object, fallback: FailureKind) -> FailureKind:
    if isinstance(value, str):
        try:
            return FailureKind(value)
        except ValueError:
            pass
    return fallback


def _http_kind(code: int, transport_status: int) -> FailureKind:
    kind = _HTTP_KINDS.get(code)
    if kind is not None:
        return kind
    if code in _RETRYABLE_HTTP_CODES or transport_status >= _SERVER_ERROR_MIN:
        return FailureKind.UNAVAILABLE
    return FailureKind.UNKNOWN


def _grpc_kind(code: int) -> FailureKind:
    return {
        16: FailureKind.AUTHENTICATION,
        7: FailureKind.AUTHORIZATION,
        5: FailureKind.NOT_FOUND,
        3: FailureKind.VALIDATION,
        6: FailureKind.CONFLICT,
        10: FailureKind.CONFLICT,
        8: FailureKind.THROTTLED,
        4: FailureKind.UNAVAILABLE,
        14: FailureKind.UNAVAILABLE,
    }.get(code, FailureKind.UNKNOWN)


def _default_code(kind: FailureKind) -> str:
    return {
        FailureKind.AUTHENTICATION: "authentication_required",
        FailureKind.AUTHORIZATION: "permission_denied",
        FailureKind.NOT_FOUND: "resource_not_found",
        FailureKind.VALIDATION: "validation_failed",
        FailureKind.CONFLICT: "resource_conflict",
        FailureKind.THROTTLED: "rate_limit_exceeded",
        FailureKind.UNAVAILABLE: "service_unavailable",
    }.get(kind, "unknown_failure")


def _masked_text(value: object) -> str | None:
    return redact_text(value) if isinstance(value, str) else None


def _field_errors(value: object) -> tuple[FieldFailure, ...]:
    failures: list[FieldFailure] = []
    if isinstance(value, list):
        for item in value:
            if not isinstance(item, Mapping):
                continue
            failures.append(
                FieldFailure(
                    code=_masked_text(item.get("code")),
                    severity=_masked_text(item.get("severity")),
                    path=_masked_text(item.get("path")),
                    field_id=_masked_text(item.get("fieldId")),
                    item_index=item.get("itemIndex") if isinstance(item.get("itemIndex"), int) else None,
                    message=_masked_text(item.get("message")),
                )
            )
    elif isinstance(value, Mapping):
        for name, messages in value.items():
            field_id = redact_text(str(name))
            if isinstance(messages, list):
                failures.extend(
                    FieldFailure(path=field_id, field_id=field_id, message=redact_text(message))
                    for message in messages
                    if isinstance(message, str)
                )
    return tuple(failures)


def _number(value: object) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0:
        return float(value)
    return None


def _declared_http_retryable(body_value: object, header_value: str | None) -> bool | None:
    normalized = header_value.strip().lower() if header_value is not None else None
    if normalized == "false":
        return False
    if isinstance(body_value, bool):
        return body_value
    if normalized == "true":
        return True
    return None


def _http_failure_receipt(  # noqa: PLR0913 - explicit carriers prevent receipt data loss
    *,
    transport_status: int,
    body: Any | None,
    headers: Mapping[str, Any] | None,
    protocol_code: int | None = None,
    retry_after_seconds: float | None = None,
    correlation_id: str | None = None,
) -> TerminalFailureReceipt:
    root = body if isinstance(body, Mapping) else {}
    error = root.get("error")
    source = error if isinstance(error, Mapping) else root
    classification_code = protocol_code if protocol_code is not None else transport_status
    kind = _kind(source.get("kind"), _http_kind(classification_code, transport_status))
    declared_code = source.get("machineCode") or source.get("code")
    code = _masked_text(declared_code) or _default_code(kind)
    safe_headers = _metadata(headers)
    header_retryable = _first(safe_headers, "honua-retryable", "honua-error-retryable")
    declared_retryable = _declared_http_retryable(source.get("retryable"), header_retryable)
    retryable = (
        declared_retryable
        if declared_retryable is not None
        else classification_code in _RETRYABLE_HTTP_CODES or transport_status in _RETRYABLE_HTTP_CODES
    )
    correlation_id = (
        source.get("correlationId")
        or root.get("correlationId")
        or _first(safe_headers, "x-correlation-id", "honua-request-id", "x-request-id", "honua-correlation-id")
        or correlation_id
    )
    declared_retry_after = _number(source.get("retryAfterSeconds"))
    return TerminalFailureReceipt(
        transport_status=transport_status,
        protocol_code=str(protocol_code) if protocol_code is not None else None,
        kind=kind,
        code=code,
        retryable=retryable,
        retry_after_seconds=(declared_retry_after if declared_retry_after is not None else retry_after_seconds),
        correlation_id=_masked_text(correlation_id),
        field_errors=_field_errors(source.get("errors") or root.get("errors")),
        protocol_metadata=ProtocolMetadata(initial=safe_headers, trailing={}),
    )


def _grpc_code_number(code: Any) -> int:
    value = getattr(code, "value", code)
    if isinstance(value, tuple):
        value = value[0]
    return value if isinstance(value, int) else 2


def _grpc_failure_receipt(
    code: Any,
    initial_metadata: Mapping[str, Any] | None,
    trailing_metadata: Mapping[str, Any] | None,
) -> TerminalFailureReceipt:
    number = _grpc_code_number(code)
    initial = _metadata(initial_metadata)
    trailing = _metadata(trailing_metadata)
    declared_kind = _first(trailing, "honua-error-kind") or _first(initial, "honua-error-kind")
    kind = _kind(declared_kind, _grpc_kind(number))
    machine_code = _first(trailing, "honua-error-code") or _first(initial, "honua-error-code")
    declared_retryable = _first(trailing, "honua-retryable", "honua-error-retryable") or _first(
        initial, "honua-retryable", "honua-error-retryable"
    )
    retryable = declared_retryable == "true" if declared_retryable in ("true", "false") else number in (4, 8, 10, 14)
    retry_after = _number_from_string(_first(trailing, "retry-after") or _first(initial, "retry-after"))
    details = _first(trailing, "honua-error-details") or _first(initial, "honua-error-details")
    try:
        errors: object = json.loads(details) if details else None
    except JSON_PARSE_ERRORS:
        errors = None
    return TerminalFailureReceipt(
        transport_status=None,
        protocol_code=str(number),
        kind=kind,
        code=machine_code or _default_code(kind),
        retryable=retryable,
        retry_after_seconds=retry_after,
        correlation_id=_first(trailing, "x-correlation-id", "honua-request-id", "x-request-id", "honua-correlation-id")
        or _first(initial, "x-correlation-id", "honua-request-id", "x-request-id", "honua-correlation-id"),
        field_errors=_field_errors(errors),
        protocol_metadata=ProtocolMetadata(initial=initial, trailing=trailing),
    )


def _number_from_string(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        return _number(float(value))
    except ValueError:
        return None


def _restore_error(error_type: type[HonuaError], args: tuple[Any, ...]) -> HonuaError:
    """Rebuild an error from its arguments and attributes, which its own constructor may not take."""
    return error_type.__new__(error_type, *args)


class HonuaError(Exception):
    """Base exception for SDK failures.

    Root of the SDK error hierarchy. Catch this (rather than the
    builtin :class:`Exception`) to scope ``try``/``except`` blocks to
    failures originating in honua-sdk transport, protocol, or
    capability resolution. Subclasses surface protocol-specific
    diagnostics (status code, request id, retry-after, gRPC status,
    etc.). Every error can be copied and pickled, so that it also
    reaches the caller from a worker process.
    """

    def __reduce__(self) -> tuple[Any, ...]:
        return _restore_error, (type(self), self.args), self.__dict__


class HonuaInvalidArgumentError(HonuaError, ValueError):
    """Raised before any request when an argument has a value that the SDK cannot use. The message names it."""


class HonuaInvalidFeatureError(HonuaInvalidArgumentError):
    """Raised before any request when a value passed as an edit is not a feature the server can store."""


class HonuaCapabilityNotSupportedError(HonuaError):
    """Raised when a source protocol does not support a requested capability."""

    def __init__(
        self,
        capability: str,
        protocol: str,
        *,
        source_id: str | None = None,
        reason: str | None = None,
    ) -> None:
        message = f"Capability {capability!r} is not supported for protocol {protocol!r}"
        if source_id is not None:
            message = f"{message} on source {source_id!r}"
        if reason:
            message = f"{message}: {reason}"
        super().__init__(message)
        self.capability = capability
        self.protocol = protocol
        self.source_id = source_id
        self.reason = reason


class HonuaIncompleteResultError(HonuaError):
    """Raised when a paged read stops before the server's last row.

    Attributes:
        reason: Why the read could not continue.
        rows_read: Rows received before the read stopped.
        resume_offset: Offset of the first row that was not read. Pass it as
            ``offset`` to continue from there.
    """

    def __init__(self, reason: str, *, rows_read: int, resume_offset: int) -> None:
        super().__init__(
            f"Incomplete result: {reason}. Read {rows_read} rows; resume from offset {resume_offset}."
        )
        self.reason = reason
        self.rows_read = rows_read
        self.resume_offset = resume_offset


class HonuaHttpError(HonuaError):
    """Raised when an API request returns a non-success response.

    Holds the HTTP ``status_code``, a server-supplied ``message``, and the
    raw response ``body`` (parsed JSON when available, raw text otherwise).
    The ``request_id`` attribute carries the server's correlation identifier
    (extracted from ``x-request-id``, ``Honua-Request-Id``, or
    ``X-Correlation-ID`` response headers, case-insensitive) when available,
    and ``headers`` exposes the full response headers as a plain ``dict`` for
    debugging.

    Status-specific subclasses (:class:`HonuaAuthError`,
    :class:`HonuaRateLimitError`) are raised for well-known codes so callers
    can ``except`` them individually while still catching
    :class:`HonuaHttpError` for the general case.

    Attributes:
        status_code: HTTP response status code.
        message: Server-supplied error message (defaults to the
            response reason phrase when none was provided in the body).
        details: What the server explained besides the message, such as the
            name of an unknown field. ``str(error)`` includes these texts.
        body: Parsed JSON body when available, otherwise the raw
            response text or ``None``, with credentials masked.
        request_id: Server correlation id parsed from the response
            headers (``x-request-id`` / ``Honua-Request-Id`` /
            ``X-Correlation-ID``), or ``None`` when not present.
        headers: Response headers as a plain ``dict[str, str]`` with sensitive
            headers (``Authorization``, ``Cookie``, ``Proxy-Authorization``,
            ``Set-Cookie``, ``X-API-Key``) stripped.
        error_code: The application-level error code reported by a GeoServices REST
            error envelope (e.g. ``498``/``499`` token errors), when
            the failure originated from such an envelope. ``None`` for ordinary
            transport-level HTTP failures. Distinct from ``status_code`` because
            GeoServices codes are an application code space, not HTTP statuses.
        retries: How often the client sent the request again after a lost reply or
            a temporary failure. This error answers the last attempt only.
    """

    retries: int = 0

    #: Machine code of a failure that the server gave no code and no known kind.
    _unnamed_failure_code: str = _default_code(FailureKind.UNKNOWN)

    status_code: int
    message: str
    details: tuple[str, ...]
    body: Any | None
    request_id: str | None
    headers: Mapping[str, str]
    error_code: int | None
    receipt: TerminalFailureReceipt
    failure_kind: FailureKind
    machine_code: str
    retryable: bool
    retry_after: float | None
    correlation_id: str | None
    field_errors: tuple[FieldFailure, ...]
    protocol_metadata: ProtocolMetadata

    def __init__(  # noqa: PLR0913 — kwarg-only fields surface server diagnostics
        self,
        status_code: int,
        message: str,
        *,
        body: Any | None = None,
        request_id: str | None = None,
        headers: Mapping[str, str] | None = None,
        error_code: int | None = None,
        receipt: TerminalFailureReceipt | None = None,
    ) -> None:
        message = redact_text(message)
        self.details = error_details(body)
        super().__init__(f"HTTP {status_code}: {explained_message(message, self.details)}")
        self.status_code = status_code
        self.message = message
        self.body = redact_document_around_features(body).value
        self.request_id = _masked_text(request_id)
        self.headers: Mapping[str, str] = redact_headers(headers)
        self.error_code = error_code
        self.receipt = receipt or _http_failure_receipt(
            transport_status=status_code,
            body=body,
            headers=headers,
            protocol_code=error_code,
            correlation_id=request_id,
        )
        if self.receipt.code == _default_code(FailureKind.UNKNOWN):
            self.receipt = replace(self.receipt, code=self._unnamed_failure_code)
        self.failure_kind = self.receipt.kind
        self.machine_code = self.receipt.code
        self.retryable = self.receipt.retryable
        self.retry_after = self.receipt.retry_after_seconds
        self.correlation_id = self.receipt.correlation_id
        self.field_errors = self.receipt.field_errors
        self.protocol_metadata = self.receipt.protocol_metadata


class HonuaAuthError(HonuaHttpError):
    """HTTP 401/403 — authentication or authorization failure.

    Subclass of :class:`HonuaHttpError`; existing ``except HonuaHttpError``
    handlers catch these unchanged.

    Attributes:
        status_code: ``401`` (auth failure) or ``403`` (authorization
            failure).
        message: Server-supplied error message.
        body: Parsed JSON body when available, otherwise the raw text,
            with credentials masked.
        request_id: Server correlation id, when present in the response
            headers.
        headers: Response headers as a plain ``dict[str, str]`` with sensitive
            headers (``Authorization``, ``Cookie``, ``Proxy-Authorization``,
            ``Set-Cookie``, ``X-API-Key``) stripped.
    """


class HonuaNotFoundError(HonuaHttpError):
    """HTTP 404 or gRPC ``NOT_FOUND`` — the requested resource does not exist.

    Subclass of :class:`HonuaHttpError`; existing ``except HonuaHttpError``
    handlers catch these unchanged.
    """


class HonuaRateLimitError(HonuaHttpError):
    """HTTP 429 — the server rejected the request as rate-limited.

    Subclass of :class:`HonuaHttpError`. The optional ``retry_after``
    attribute carries the parsed ``Retry-After`` response header (seconds)
    when present and well-formed, otherwise ``None``.

    Attributes:
        status_code: HTTP ``429``.
        message: Server-supplied error message.
        body: Parsed JSON body when available, otherwise the raw text,
            with credentials masked.
        retry_after: Parsed ``Retry-After`` value in seconds (float),
            or ``None`` when the header was absent / unparseable.
        request_id: Server correlation id, when present in the response
            headers.
        headers: Response headers as a plain ``dict[str, str]`` with sensitive
            headers (``Authorization``, ``Cookie``, ``Proxy-Authorization``,
            ``Set-Cookie``, ``X-API-Key``) stripped.
    """

    def __init__(  # noqa: PLR0913 — kwarg-only fields surface server diagnostics
        self,
        status_code: int,
        message: str,
        *,
        body: Any | None = None,
        retry_after: float | None = None,
        request_id: str | None = None,
        headers: Mapping[str, str] | None = None,
        error_code: int | None = None,
        receipt: TerminalFailureReceipt | None = None,
    ) -> None:
        resolved_receipt = receipt or _http_failure_receipt(
            transport_status=status_code,
            body=body,
            headers=headers,
            protocol_code=error_code,
            retry_after_seconds=retry_after,
            correlation_id=request_id,
        )
        super().__init__(
            status_code,
            message,
            body=body,
            request_id=request_id,
            headers=headers,
            error_code=error_code,
            receipt=resolved_receipt,
        )
        self.retry_after = self.receipt.retry_after_seconds


class HonuaResponseError(HonuaHttpError):
    """The server answered with a success status, but the body is not a usable answer.

    Raised when the body is a web page, an error report without a numeric
    code, a reply with ``"success": false``, JSON without a required member, or
    data that does not fit the expected model. An empty result never raises
    this error.

    Attributes:
        status_code: The success status of the response, usually ``200``.
        message: What the server reported, or what is wrong with the body.
        body: Parsed JSON body when available, otherwise the raw text,
            with credentials masked.
        machine_code: The text code that the server reported, or
            ``invalid_response``.
    """

    _unnamed_failure_code = "invalid_response"


class HonuaTransportError(HonuaError):
    """Network-level failure with no HTTP response.

    Covers DNS errors, connection refusals, TLS handshake failures, and
    other transport-level conditions where no HTTP status was received.
    Catch this (or its parent :class:`HonuaError`) for retry-style logic
    that does not depend on a response body. Wraps the underlying
    :class:`httpx.HTTPError` via the standard ``__cause__`` chain when
    raised by the SDK transport layer.

    Attributes:
        cause_type: Class name of the underlying HTTP library error, or
            ``None``.
        url: URL of the failed request with credentials masked, or ``None``.
    """

    cause_type: str | None = None
    url: str | None = None

    def __init__(self, *args: object) -> None:
        super().__init__(*(redact_text(arg) if isinstance(arg, str) else arg for arg in args))


class HonuaTimeoutError(HonuaTransportError, TimeoutError):
    """Request or operation exceeded the configured timeout.

    Shared base for HTTP, gRPC, geoprocessing, and printing timeouts.
    Subclass of both :class:`HonuaTransportError` and builtin
    :class:`TimeoutError`.

    Attributes:
        request_path: Path of the request, with credentials masked, or
            ``None`` when no single HTTP request timed out.
        limit_seconds: The time limit that passed, for each attempt, or
            ``None`` when the request had no such limit.
        attempts: How often the request was sent.
    """

    request_path: str | None = None
    limit_seconds: float | None = None
    attempts: int = 1


class HonuaGrpcError(HonuaError):
    """Raised when a gRPC call fails."""

    code: Any
    message: str
    details: Any
    receipt: TerminalFailureReceipt
    failure_kind: FailureKind
    machine_code: str
    retryable: bool
    retry_after: float | None
    correlation_id: str | None
    field_errors: tuple[FieldFailure, ...]
    protocol_metadata: ProtocolMetadata

    def __init__(
        self,
        code: Any,
        message: str,
        details: Any = None,
        *,
        initial_metadata: Mapping[str, Any] | None = None,
        trailing_metadata: Mapping[str, Any] | None = None,
    ) -> None:
        code_display = getattr(code, "name", code)
        message = redact_text(message)
        HonuaError.__init__(self, f"gRPC {code_display}: {message}")
        self.code = code
        self.message = message
        self.details = redact_document(details).value
        self.receipt = _grpc_failure_receipt(code, initial_metadata, trailing_metadata)
        self.failure_kind = self.receipt.kind
        self.machine_code = self.receipt.code
        self.retryable = self.receipt.retryable
        self.retry_after = self.receipt.retry_after_seconds
        self.correlation_id = self.receipt.correlation_id
        self.field_errors = self.receipt.field_errors
        self.protocol_metadata = self.receipt.protocol_metadata


_GRPC_HTTP_STATUS = {
    16: 401,  # UNAUTHENTICATED
    7: 403,  # PERMISSION_DENIED
    5: 404,  # NOT_FOUND
    8: 429,  # RESOURCE_EXHAUSTED
}


class _HonuaGrpcHttpErrorMixin(HonuaGrpcError, HonuaHttpError):
    """Populate both gRPC and HTTP error attributes for shared failure classes."""

    def __init__(self, code: Any, message: str, *args: Any, **kwargs: Any) -> None:
        HonuaGrpcError.__init__(self, code, message, *args, **kwargs)
        self.status_code = _GRPC_HTTP_STATUS.get(_grpc_code_number(code), 500)
        self.body = self.details
        self.request_id = self.correlation_id
        self.headers = {}
        self.error_code = None


class HonuaGrpcAuthError(_HonuaGrpcHttpErrorMixin, HonuaAuthError):
    """gRPC ``UNAUTHENTICATED`` (401) or ``PERMISSION_DENIED`` (403)."""


class HonuaGrpcNotFoundError(_HonuaGrpcHttpErrorMixin, HonuaNotFoundError):
    """gRPC ``NOT_FOUND`` (404)."""


class HonuaGrpcRateLimitError(_HonuaGrpcHttpErrorMixin, HonuaRateLimitError):
    """gRPC ``RESOURCE_EXHAUSTED`` (429)."""


class HonuaGrpcTransportError(HonuaGrpcError, HonuaTransportError):
    """No reply to a gRPC call arrived. A write may have been applied all the same."""


class HonuaGrpcTimeoutError(HonuaGrpcTransportError, HonuaTimeoutError):
    """The time limit of a gRPC call passed before its reply arrived."""


@print_without_credentials
@dataclass(frozen=True, slots=True)
class RasterPromotionHint:
    """Async geoprocessing promotion target suggested for an oversized or unsupported raster request."""

    process_id: str | None = None
    submit_url: str | None = None
    guidance: str | None = None


@print_without_credentials
@dataclass(frozen=True, slots=True)
class RasterBudgetDetails:
    """Structured admission-budget metadata carried by :class:`HonuaRasterBudgetError`."""

    dimension: str | None = None
    requested: int | None = None
    limit: int | None = None
    promotion: RasterPromotionHint | None = None
    surface: str | None = None
    operation: str | None = None
    code: str | None = None
    exception_code: str | None = None
    body: Any | None = None
    request_id: str | None = None
    headers: Mapping[str, str] | None = None
    error_code: int | None = None
    retry_after: float | None = None
    receipt: TerminalFailureReceipt | None = None


class HonuaRasterBudgetError(HonuaHttpError):
    """HTTP 413/429 raised when a raster request exceeds synchronous budgets or concurrency limits."""

    def __init__(
        self,
        status_code: int,
        message: str,
        *,
        budget: RasterBudgetDetails | None = None,
    ) -> None:
        info = budget or RasterBudgetDetails()
        resolved_receipt = info.receipt or _http_failure_receipt(
            transport_status=status_code,
            body=info.body,
            headers=info.headers,
            protocol_code=info.error_code,
            retry_after_seconds=info.retry_after,
            correlation_id=info.request_id,
        )
        if info.retry_after is not None and resolved_receipt.retry_after_seconds is None:
            resolved_receipt = replace(resolved_receipt, retry_after_seconds=info.retry_after)
        super().__init__(
            status_code,
            message,
            body=info.body,
            request_id=info.request_id,
            headers=info.headers,
            error_code=info.error_code,
            receipt=resolved_receipt,
        )
        self.dimension = info.dimension
        self.requested = info.requested
        self.limit = info.limit
        self.promotion = info.promotion
        self.surface = info.surface
        self.operation = info.operation
        self.code = info.code
        self.exception_code = info.exception_code
        self.retry_after = self.receipt.retry_after_seconds


class HonuaRasterConcurrencyError(HonuaRasterBudgetError, HonuaRateLimitError):
    """HTTP 429 raised when a raster request exceeds concurrency limits.

    Subclasses both :class:`HonuaRasterBudgetError` and
    :class:`HonuaRateLimitError`, so callers catching either receive it.
    """


class HonuaCogError(HonuaError):
    """Fail-closed client-side error from bounded direct-COG inspection or range reads."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


@print_without_credentials
@dataclass(frozen=True, slots=True)
class CogUnsupportedDetails:
    """Structured metadata for a server HTTP 501 unsupported-COG-capability response."""

    code: str | None = None
    disposition: str | None = None
    promotion: RasterPromotionHint | None = None
    body: Any | None = None
    request_id: str | None = None
    headers: Mapping[str, str] | None = None
    receipt: TerminalFailureReceipt | None = None


class HonuaCogUnsupportedError(HonuaHttpError):
    """HTTP 501 raised when a managed COG cannot be served directly without GDAL promotion."""

    def __init__(
        self,
        status_code: int,
        message: str,
        *,
        details: CogUnsupportedDetails | None = None,
    ) -> None:
        info = details or CogUnsupportedDetails()
        super().__init__(
            status_code,
            message,
            body=info.body,
            request_id=info.request_id,
            headers=info.headers,
            receipt=info.receipt,
        )
        self.code = info.code
        self.disposition = info.disposition
        self.promotion = info.promotion


@print_without_credentials
@dataclass(frozen=True, slots=True)
class WcsExceptionDetails:
    """Structured metadata for an OGC WCS OWS ExceptionReport failure."""

    exception_code: str = "NoApplicableCode"
    locator: str | None = None
    body: Any | None = None
    request_id: str | None = None
    headers: Mapping[str, str] | None = None
    receipt: TerminalFailureReceipt | None = None


class HonuaWcsExceptionError(HonuaHttpError):
    """Raised when a WCS endpoint returns an OWS ExceptionReport."""

    def __init__(
        self,
        status_code: int,
        message: str,
        *,
        details: WcsExceptionDetails | None = None,
    ) -> None:
        info = details or WcsExceptionDetails()
        super().__init__(
            status_code,
            message,
            body=info.body,
            request_id=info.request_id,
            headers=info.headers,
            receipt=info.receipt,
        )
        self.exception_code = info.exception_code
        self.locator = info.locator
