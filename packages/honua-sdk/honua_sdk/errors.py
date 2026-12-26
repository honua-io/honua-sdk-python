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

from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any

from ._error_receipts import (
    FailureKind,
    FieldFailure,
    ProtocolMetadata,
    TerminalFailureReceipt,
    _default_code,
    _grpc_code_number,
    _grpc_failure_receipt,
    _http_failure_receipt,
    _masked_text,
)
from ._error_text import error_details, explained_message
from ._masked_printing import print_without_credentials
from ._redaction import (
    redact_document,
    redact_document_around_features,
    redact_headers,
    redact_text,
)

for _public_type in (FailureKind, FieldFailure, ProtocolMetadata, TerminalFailureReceipt):
    _public_type.__module__ = __name__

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
