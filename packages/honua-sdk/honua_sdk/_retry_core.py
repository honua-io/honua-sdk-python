"""Pure helpers shared by the sync and async retry transports.

This module is the **single source of truth** for the retry policy
(constants, transient-exception set, backoff math, ``Retry-After``
parsing, and the should-retry decision). The sync transport in
:mod:`honua_sdk._retry` and the async transport in
:mod:`honua_sdk._async_retry` both delegate every non-I/O decision
to functions defined here.

The boundary between this module and the two transport modules is::

    _retry_core (this module)  -> pure functions, no I/O, no sleep
    _retry                     -> sync I/O dispatch + time.sleep
    _async_retry               -> async I/O dispatch + anyio.sleep

After this split, the only meaningful difference between
``RetryTransport`` and ``AsyncRetryTransport`` is the choice of
``handle_request`` vs ``handle_async_request`` and the sleep primitive
they use between attempts.
"""

from __future__ import annotations

import math
import random
import uuid
from collections.abc import Awaitable, Callable, Mapping
from typing import Any, TypeAlias

import httpx

from ._http import parse_retry_after
from ._json_parse_errors import JSON_PARSE_ERRORS

AuthRefreshHook: TypeAlias = Callable[[httpx.Request], bool]
AsyncAuthRefreshHook: TypeAlias = Callable[[httpx.Request], Awaitable[bool]]

_HTTP_OK = 200
_HTTP_UNAUTHORIZED = 401
_MAX_ENVELOPE_INSPECTION_BYTES = 65_536
_DEFAULT_RETRY_STATUSES: frozenset[int] = frozenset({429, 502, 503, 504})
_GEOSERVICES_RETRY_CODES: frozenset[int] = frozenset({429, 503})
_GEOSERVICES_AUTH_CHALLENGE_CODES: frozenset[int] = frozenset({401, 498, 499})
_DEFAULT_RETRY_METHODS: frozenset[str] = frozenset(
    {"GET", "HEAD", "PUT", "DELETE", "OPTIONS"}
)

_HEADERS_ABOUT_RETRIES = frozenset({"retry-after", "honua-retryable", "honua-error-retryable"})

_DEFAULT_MAX_RETRIES = 3
_DEFAULT_INITIAL_BACKOFF = 0.5  # 500 ms
_DEFAULT_MAX_BACKOFF = 5.0  # 5 s

# Transport-level exceptions treated as transient. ``TimeoutException`` is
# included as a base class so its subclasses (``ConnectTimeout``,
# ``ReadTimeout``, ``WriteTimeout``, ``PoolTimeout``) all match.
_RETRIABLE_TRANSPORT_EXCEPTIONS: tuple[type[Exception], ...] = (
    httpx.ConnectError,
    httpx.ReadError,
    httpx.WriteError,
    httpx.RemoteProtocolError,
    httpx.PoolTimeout,
    httpx.ProxyError,
    httpx.TimeoutException,
)


def compute_backoff(
    attempt: int,
    *,
    backoff_initial: float,
    backoff_max: float,
    jitter: bool,
) -> float:
    """Return the (optionally jittered) exponential backoff for ``attempt``.

    For attempt ``n`` (0-indexed), the cap is
    ``min(backoff_initial * 2**n, backoff_max)``. When ``jitter`` is
    ``True`` the actual delay is drawn from ``random.uniform(0, cap)``
    (full-jitter); otherwise the deterministic cap is returned verbatim.
    """
    computed: float = backoff_initial * (2**attempt)
    capped: float = min(computed, backoff_max)
    if jitter:
        # random.uniform is typed as Any in some stubs; declare the float.
        jittered: float = random.uniform(0.0, capped)  # noqa: S311 -- jitter timing, not security
        return jittered
    return capped


def compute_delay(
    response: httpx.Response,
    attempt: int,
    *,
    backoff_initial: float,
    backoff_max: float,
    jitter: bool,
) -> float:
    """Return the delay before the next retry, honouring ``Retry-After``.

    When ``Retry-After`` is present and parseable (delta-seconds or RFC
    7231 HTTP-date), the parsed value is clamped to ``backoff_max`` and
    returned (un-jittered). Clamping keeps a server-sent header (e.g.
    ``Retry-After: 86400``) from blocking far longer than the configured
    ceiling, matching the JS SDK. Otherwise the exponential backoff (see
    :func:`compute_backoff`) is used.
    """
    retry_after = parse_retry_after(response.headers.get("retry-after"))
    if retry_after is None:
        retry_after = _envelope_retry_after(response)
    if retry_after is not None:
        return min(retry_after, backoff_max)
    return compute_backoff(
        attempt,
        backoff_initial=backoff_initial,
        backoff_max=backoff_max,
        jitter=jitter,
    )


def parse_retryable_header(response: httpx.Response) -> bool | None:
    """Parse ``Honua-Retryable`` (or ``Honua-Error-Retryable``) header."""
    raw = response.headers.get("honua-retryable") or response.headers.get("honua-error-retryable")
    if raw is None:
        return None
    normalized = raw.strip().lower()
    if normalized == "true":
        return True
    if normalized == "false":
        return False
    return None


def _is_json_content_type(response: httpx.Response) -> bool:
    raw = response.headers.get("content-type", "")
    media_type = raw.split(";", 1)[0].strip().lower()
    return media_type in ("application/json", "text/json") or media_type.endswith("+json")


def is_stream_bounded_request(request: httpx.Request) -> bool:
    """Return whether *request* opts out of eager HTTP 200 JSON envelope buffering."""
    return bool(request.extensions.get("honua_stream_bounded", False))


#: Request extension that marks a call whose caller waits for the whole body.
WHOLE_BODY_EXTENSION = "honua_whole_body"


def with_whole_body(request_kwargs: dict[str, Any]) -> dict[str, Any]:
    """Mark a call that waits for the whole body, so that a body lost on the way is requested again."""
    extensions = {**(request_kwargs.get("extensions") or {}), WHOLE_BODY_EXTENSION: True}
    return {**request_kwargs, "extensions": extensions}


def reads_whole_body(request: httpx.Request) -> bool:
    """Return whether the caller of *request* gets the response with its body already read."""
    return bool(request.extensions.get(WHOLE_BODY_EXTENSION, False))


def _exceeds_envelope_inspection_cap(response: httpx.Response) -> bool:
    raw_len = response.headers.get("content-length")
    if raw_len is None:
        return False
    try:
        declared = int(raw_len.strip())
    except ValueError:
        return False
    return declared > _MAX_ENVELOPE_INSPECTION_BYTES


def needs_envelope_inspection(response: httpx.Response) -> bool:
    """Return whether an HTTP 200 response should be buffered to inspect for an error envelope."""
    if response.status_code != _HTTP_OK:
        return False
    req = getattr(response, "_request", None)
    if isinstance(req, httpx.Request) and is_stream_bounded_request(req):
        return False
    if _exceeds_envelope_inspection_cap(response):
        return False
    return _is_json_content_type(response) or parse_retryable_header(response) is True


def _read_buffered_json_mapping(response: httpx.Response) -> Mapping[str, Any] | None:
    try:
        raw_content = response.content
    except httpx.ResponseNotRead:
        return None
    if not raw_content:
        return None
    try:
        payload = response.json()
    except JSON_PARSE_ERRORS:
        return None
    return payload if isinstance(payload, Mapping) else None


def extract_geoservices_error(response: httpx.Response) -> Mapping[str, Any] | None:
    """Return the ``error`` mapping from an HTTP 200 GeoServices error envelope, if any."""
    if not needs_envelope_inspection(response):
        return None
    payload = _read_buffered_json_mapping(response)
    error = payload.get("error") if payload is not None else None
    if not isinstance(error, Mapping):
        return None
    code = error.get("code")
    if not isinstance(code, int) or isinstance(code, bool):
        return None
    return error


def _envelope_retry_after(response: httpx.Response) -> float | None:
    error = extract_geoservices_error(response)
    if error is None:
        return None
    value = error.get("retryAfterSeconds")
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0:
        return float(value)
    return None


#: Request extension that marks a POST which only reads, so that it is retried like a GET.
READ_REQUEST_EXTENSION = "honua_read"


class ReadForm(dict[str, Any]):
    """Form fields of a POST that only reads."""


class ReadBody(dict[str, Any]):
    """JSON body of a POST that only reads."""


_BATCH_PATH_END = "/$batch"


def is_batched_read(request: httpx.Request) -> bool:
    """Return whether *request* carries one read in the body of an OData batch request."""
    return bool(request.extensions.get(READ_REQUEST_EXTENSION)) and request.url.path.endswith(_BATCH_PATH_END)


def batched_answer(response: httpx.Response) -> httpx.Response | None:
    """Return the answer to the only read of a batch request, or ``None`` when *response* does not hold one."""
    payload = _read_buffered_json_mapping(response)
    answers = payload.get("responses") if payload is not None else None
    if not isinstance(answers, list) or len(answers) != 1 or not isinstance(answers[0], Mapping):
        return None
    status, headers = answers[0].get("status"), answers[0].get("headers") or {}
    if not isinstance(status, int) or isinstance(status, bool) or not isinstance(headers, Mapping):
        return None
    kept = {name: str(value) for name, value in headers.items() if name.lower() in _HEADERS_ABOUT_RETRIES}
    return httpx.Response(status, json=answers[0].get("body"), headers=kept)


def answer_to(request: httpx.Request, response: httpx.Response) -> httpx.Response:
    """Return what the server answered to the read or write of *request*, also inside a batch answer."""
    if response.status_code != _HTTP_OK or not is_batched_read(request):
        return response
    return batched_answer(response) or response


#: Request extension that marks a write which the server applies once, however often it arrives.
REPEATABLE_WRITE_EXTENSION = "honua_repeatable_write"


class RepeatableWrite(dict[str, Any]):
    """JSON body of a write whose ``Idempotency-Key`` makes the server apply it once."""


def should_retry_request(request: httpx.Request, retry_methods: frozenset[str]) -> bool:
    """Return whether ``request`` is eligible for retry given ``retry_methods``.

    The comparison is case-insensitive: the request method is uppercased
    before being checked against ``retry_methods`` (which the transports
    normalize at construction time).
    """
    if request.extensions.get(REPEATABLE_WRITE_EXTENSION):
        return True
    method = "GET" if request.extensions.get(READ_REQUEST_EXTENSION) else request.method.upper()
    return method in retry_methods


def attach_idempotency_key(request: httpx.Request, retry_budget: int) -> None:
    """Give a write that may be sent more than once one ``Idempotency-Key``.

    The transport is the only layer that knows whether it retries a request, so
    the key is added here. Every attempt reuses *request* and therefore the key.
    Reads and methods that are idempotent by definition do not need one, and a
    key the caller supplied is kept.
    """
    if retry_budget <= 0 or should_retry_request(request, _DEFAULT_RETRY_METHODS):
        return
    request.headers.setdefault("Idempotency-Key", uuid.uuid4().hex)


def should_retry_status(
    status_code: int,
    retry_statuses: frozenset[int],
) -> bool:
    """Return whether a response with ``status_code`` triggers a retry."""
    return status_code in retry_statuses


def should_retry_response(
    response: httpx.Response,
    retry_statuses: frozenset[int],
) -> bool:
    """Return whether ``response`` should be retried.

    Honours explicit ``Honua-Retryable: false`` on any status (so non-retryable
    503 responses such as ``CAPABILITY_UNAVAILABLE`` are never blindly retried),
    and retries HTTP 200 GeoServices error envelopes carrying ``429``/``503`` or
    explicit ``Honua-Retryable: true``.
    """
    header_retryable = parse_retryable_header(response)
    if header_retryable is False:
        return False
    if response.status_code != _HTTP_OK:
        return should_retry_status(response.status_code, retry_statuses)
    return _should_retry_geoservices_envelope(response, retry_statuses, header_retryable=header_retryable)


def _should_retry_geoservices_envelope(
    response: httpx.Response,
    retry_statuses: frozenset[int],
    *,
    header_retryable: bool | None,
) -> bool:
    error = extract_geoservices_error(response)
    if error is None:
        return False
    body_retryable = error.get("retryable")
    if body_retryable is False:
        return False
    if header_retryable is True or body_retryable is True:
        return True
    code = error.get("code")
    return isinstance(code, int) and code in _GEOSERVICES_RETRY_CODES and code in retry_statuses


def is_auth_challenge_response(response: httpx.Response) -> bool:
    """Return whether ``response`` is an HTTP 401 or GeoServices 401/498/499 auth challenge."""
    if response.status_code == _HTTP_UNAUTHORIZED:
        return True
    error = extract_geoservices_error(response)
    if error is None:
        return False
    return error.get("code") in _GEOSERVICES_AUTH_CHALLENGE_CODES


def can_replay_request(request: httpx.Request) -> bool:
    """Return whether ``request`` carries a replayable body stream."""
    return isinstance(request.stream, httpx.ByteStream)


def retry_trigger_label(response: httpx.Response) -> str:
    """Format a concise log label describing why ``response`` triggered a retry."""
    if response.status_code != _HTTP_OK:
        return f"HTTP {response.status_code}"
    error = extract_geoservices_error(response)
    code = error.get("code") if error is not None else response.status_code
    return f"GeoServices error {code} (HTTP 200)"


def normalize_retry_methods(methods: frozenset[str]) -> frozenset[str]:
    """Uppercase every entry in ``methods`` so lookups are case-insensitive."""
    return frozenset(m.upper() for m in methods)


__all__ = [
    "WHOLE_BODY_EXTENSION",
    "_DEFAULT_INITIAL_BACKOFF",
    "_DEFAULT_MAX_BACKOFF",
    "_DEFAULT_MAX_RETRIES",
    "_DEFAULT_RETRY_METHODS",
    "_DEFAULT_RETRY_STATUSES",
    "_RETRIABLE_TRANSPORT_EXCEPTIONS",
    "AsyncAuthRefreshHook",
    "AuthRefreshHook",
    "answer_to",
    "attach_idempotency_key",
    "batched_answer",
    "can_replay_request",
    "compute_backoff",
    "compute_delay",
    "extract_geoservices_error",
    "is_auth_challenge_response",
    "is_batched_read",
    "is_stream_bounded_request",
    "needs_envelope_inspection",
    "normalize_retry_methods",
    "parse_retryable_header",
    "reads_whole_body",
    "retry_trigger_label",
    "should_retry_request",
    "should_retry_response",
    "should_retry_status",
    "with_whole_body",
]
