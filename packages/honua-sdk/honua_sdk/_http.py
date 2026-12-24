"""Shared HTTP utilities used by all Honua SDK client modules."""

from __future__ import annotations

import ipaddress
import math
import os
import re
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import quote, unquote_plus

import httpx
from anyio import to_thread

from ._auth_core import (
    SENSITIVE_AUTH_HEADER_NAMES,
    AsyncAuthProvider,
    AuthProvider,
    normalize_auth_headers,
)
from ._grpc_address import grpc_addresses
from ._raster_errors import HttpErrorContext, build_specialized_raster_error
from ._redaction import authorizes_a_request, redact_headers, redact_url
from .errors import (
    HonuaAuthError,
    HonuaError,
    HonuaHttpError,
    HonuaRateLimitError,
    HonuaResponseError,
    HonuaTimeoutError,
    HonuaTransportError,
    _http_failure_receipt,
)

#: Longest query URL sent as a GET. Servers and proxies refuse longer ones, from about 2,000 characters up.
MAX_QUERY_URL_LENGTH = 2_000

REQUESTS_WITHOUT_A_BODY = frozenset({"GET", "HEAD", "OPTIONS"})
_HEADERS_FOR_ANY_ORIGIN = frozenset(
    {
        "accept",
        "accept-encoding",
        "accept-language",
        "cache-control",
        "connection",
        "host",
        "if-match",
        "if-modified-since",
        "if-none-match",
        "if-range",
        "if-unmodified-since",
        "range",
        "traceparent",
        "tracestate",
        "user-agent",
    }
)
_MIN_CREDENTIAL_LENGTH_INSIDE_TEXT = 8

#: Holds the names of the sign-in headers that the call states itself.
CALL_CREDENTIALS_EXTENSION = "honua_call_credentials"
_ADDRESS_CREDENTIALS_EXTENSION = "honua_address_credentials"
#: Holds the method of a request that may have a body. A redirect can turn it into a GET.
_FIRST_METHOD_EXTENSION = "honua_first_method"


def normalize_base_url(base_url: str) -> str:
    return base_url.rstrip("/") + "/"


def _has_control_character(value: str) -> bool:
    return any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value)


def encode_path_segment(value: str) -> str:
    if not value or not value.strip():
        raise ValueError("Path segment must be a non-empty string.")
    if value in {".", ".."}:
        raise ValueError("Path segment must not be '.' or '..'.")
    if _has_control_character(value):
        raise ValueError("Path segment must not contain control characters.")
    return quote(value, safe="")


def join_base_path(base_url: httpx.URL, path: str) -> str:
    """Join an endpoint *path* onto the base URL's existing path prefix.

    The core clients build each request URL by overriding the raw path on the
    base URL (via ``copy_with(raw_path=...)``) so httpx does not percent-decode
    already-encoded segments. That override would otherwise discard any path
    prefix on the configured base URL — so a deployment mounted behind a reverse
    proxy at a sub-path (e.g. ``https://host/honua/``) would have every call
    silently rewritten to ``/rest/services/...`` and hit the wrong endpoint.

    Prepend the base URL's path so sub-path hosting resolves correctly. A
    root base URL (path ``"/"`` or empty) leaves *path* unchanged.
    """
    prefix = base_url.path.rstrip("/")
    if not prefix:
        return path
    if not path.startswith("/"):
        path = "/" + path
    return prefix + path


def encode_request_path(raw_path: str) -> bytes:
    """Encode a joined request path to bytes for ``URL.copy_with(raw_path=…)``.

    The core clients override the raw path on the base URL so httpx does not
    percent-decode already-encoded segments — which requires an ASCII byte
    string. A server-controlled pagination ``next``-link path may however carry
    non-ASCII characters; ``str.encode("ascii")`` would raise an unwrapped
    :class:`UnicodeEncodeError` and crash the pagination walk.

    Encode the common all-ASCII case directly, and otherwise percent-encode
    **only** the non-ASCII characters (as UTF-8), leaving any existing
    percent-encoding (and reserved delimiters) untouched so already-encoded
    segments are not double-encoded.
    """
    if _has_control_character(raw_path):
        raise ValueError("Request path must not contain control characters.")
    try:
        return raw_path.encode("ascii")
    except UnicodeEncodeError:
        encoded = "".join(
            char if ord(char) < 128 else quote(char, safe="") for char in raw_path
        )
        return encoded.encode("ascii")


def build_idempotency_headers(
    idempotency_key: str | None,
    *,
    retry_methods: frozenset[str],
    extra: Mapping[str, str] | None = None,
) -> dict[str, str] | None:
    """Build an ``Idempotency-Key`` header dict, auto-generating when needed.

    ``extra`` is merged first, then an explicit ``idempotency_key`` wins. A
    blank key is no key. When no explicit key is supplied and ``POST`` has been opted into retryable
    methods, a fresh UUID hex key is generated so retried mutations can be
    de-duplicated server-side.
    """
    headers: dict[str, str] = {}
    if extra:
        headers.update(extra)
    if idempotency_key and idempotency_key.strip():
        headers["Idempotency-Key"] = idempotency_key
    elif "POST" in retry_methods:
        headers["Idempotency-Key"] = uuid.uuid4().hex
    return headers or None


def merge_request_headers(
    headers: Mapping[str, str] | None,
    extra_headers: Mapping[str, str] | None,
    idempotency_key: str | None,
) -> dict[str, str] | None:
    """Merge per-request header overrides with stable precedence.

    Precedence from lowest to highest is ``extra_headers`` -> ``headers`` ->
    explicit ``idempotency_key``. Names that differ only in case are one header.
    Returns ``None`` when no headers are set so httpx's default header handling
    remains untouched.
    """
    if headers is None and extra_headers is None and idempotency_key is None:
        return None
    key_header = {} if idempotency_key is None else {"Idempotency-Key": idempotency_key}
    merged: dict[str, tuple[str, str]] = {}
    for source in (extra_headers or {}, headers or {}, key_header):
        merged.update({name.lower(): (name, value) for name, value in source.items()})
    return dict(merged.values())


def build_sensitive_auth_headers(
    *,
    api_key: str | None,
    bearer_token: str | None,
) -> dict[str, str]:
    headers: dict[str, str] = {}
    if api_key:
        headers["X-API-Key"] = api_key
    if bearer_token:
        headers["Authorization"] = f"Bearer {bearer_token}"
    return headers


def validate_auth_configuration(
    *,
    bearer_token: str | None,
    auth_provider: AuthProvider | None,
) -> None:
    if bearer_token is not None and auth_provider is not None:
        raise ValueError("Provide either `bearer_token` or `auth_provider`, not both.")


INSECURE_HTTP_OPT_IN_ENV = "HONUA_ALLOW_INSECURE_HTTP"
"""Environment variable that opts in to sending credentials over plain HTTP."""

_TRUTHY_ENV_VALUES = frozenset({"1", "true", "yes", "on"})


def _is_loopback_host(host: str) -> bool:
    """Return whether *host* is ``localhost`` or a loopback IP (127.0.0.0/8, ``::1``)."""
    candidate = _normalize_host(host)
    if candidate == "localhost":
        return True
    try:
        return ipaddress.ip_address(candidate).is_loopback
    except ValueError:
        return False


def _normalize_host(host: str) -> str:
    return host.strip().strip("[]").rstrip(".").lower()


def _ensure_grpc_credential_target(target: str, *, configured_target: str, refuse_plaintext: bool) -> None:
    """Refuse a gRPC target that the credential or the extra metadata of the client is not meant for.

    Every address of *target* must be one of *configured_target*, by host and
    port, and with *refuse_plaintext* every address must be loopback.
    """
    configured = grpc_addresses(configured_target)
    for origin in grpc_addresses(target):
        if origin not in configured:
            raise HonuaError(
                f"Refusing to send credentials or extra metadata to gRPC target {target!r}, because the client "
                f"is configured for {configured_target!r}. Name another address with "
                "`grpc_target=` when you create the client."
            )
        if refuse_plaintext and not _is_loopback_host(origin.host):
            raise ValueError(
                f"Refusing to send credentials over plaintext gRPC to non-loopback target {target!r}. "
                "Use TLS (`insecure=False`) or opt in explicitly with `allow_insecure_http=True` on the client."
            )


def _insecure_http_opted_in_by_env() -> bool:
    return os.environ.get(INSECURE_HTTP_OPT_IN_ENV, "").strip().lower() in _TRUTHY_ENV_VALUES


def is_credential_parameter(name: str, path: str) -> bool:
    """Whether the query or form parameter *name* authorizes a request to *path*.

    A parameter called just ``token`` does so under a GeoServices REST path. Elsewhere it
    holds a position in a list.
    """
    if name == "token" and "/rest/" not in f"{path}/":
        return False
    return authorizes_a_request(name)


def ensure_secure_credential_transport(
    base_url: str | httpx.URL,
    *,
    has_credentials: bool,
    allow_insecure_http: bool = False,
) -> None:
    """Refuse to send credentials over plain HTTP to a non-loopback host.

    Mirrors the .NET SDK: an ``http://`` base URL is accepted with an API key,
    bearer token or auth provider only when the host is ``localhost`` or a
    loopback address (127.0.0.0/8, ``::1``). Any other host requires
    ``allow_insecure_http=True`` or ``HONUA_ALLOW_INSECURE_HTTP=1``. A user name or
    password in the URL counts as a credential. Anonymous clients and ``https://``
    base URLs are never affected.

    Raises:
        ValueError: credentials are configured for a non-loopback ``http://``
            base URL and the caller has not opted in.
    """
    url = base_url if isinstance(base_url, httpx.URL) else httpx.URL(base_url)
    if allow_insecure_http or not (has_credentials or url.userinfo):
        return
    if url.scheme != "http" or _is_loopback_host(url.host):
        return
    if _insecure_http_opted_in_by_env():
        return
    raise ValueError(
        f"Refusing to send credentials over plain HTTP to {url.host!r}. "
        "Use an https:// base URL, or opt in explicitly with "
        f"`allow_insecure_http=True` or {INSECURE_HTTP_OPT_IN_ENV}=1. "
        "Plain HTTP is allowed without opting in only for localhost and loopback addresses."
    )


def validate_external_client_auth_configuration(
    *,
    client: object | None,
    api_key: str | None,
    bearer_token: str | None,
    auth_provider: AuthProvider | None,
) -> None:
    if client is None:
        return
    if api_key is None and bearer_token is None and auth_provider is None:
        return
    raise ValueError(
        "Configure authentication on the supplied `client`; "
        "`api_key`, `bearer_token`, and `auth_provider` are only applied "
        "when the SDK creates the HTTP client."
    )


def supplied_client_base_url(base_url: str, client: httpx.Client | httpx.AsyncClient) -> httpx.URL:
    """Return the base URL for the requests over *client*, which may leave its own unset.

    Raises :class:`ValueError` when *client* is bound to another address than *base_url*.
    """
    wanted = httpx.URL(normalize_base_url(base_url))
    if client.base_url == httpx.URL(""):
        return wanted
    bound = httpx.URL(normalize_base_url(str(client.base_url)))
    if wanted != bound:
        raise ValueError(
            f"`base_url` names {_shown(wanted)}, but the supplied `client` is bound to {_shown(bound)}. "
            "Use the same address for both, or leave `base_url` of the client unset."
        )
    return wanted


def _shown(url: httpx.URL) -> str:
    return str(url.copy_with(username=None, password=None, query=None, fragment=None))


def under_base_path(reference: str, base_url: httpx.URL) -> str:
    """Put a root-relative *reference* under the path of *base_url*, unless it already is there."""
    prefix = base_url.path.rstrip("/")
    path = reference.partition("?")[0].partition("#")[0]
    if not path.startswith("/") or path == prefix or path.startswith(f"{prefix}/"):
        return reference
    return join_base_path(base_url, reference)


def supplied_client_base_url_error() -> ValueError:
    """Build the error for a new base URL on a client whose HTTP client the caller supplied."""
    return ValueError(
        "with_options() cannot change `base_url` of a client that uses a supplied HTTP client. "
        "Build a new client with an HTTP client configured for that base URL."
    )


def sticky_timeout(client: object, default: float = 30.0) -> float:
    """Return the timeout of *client*: the ``with_options`` override, or else the constructor value."""
    override: float | None = getattr(client, "_options_timeout", None)
    if override is not None:
        return override
    configured: float = getattr(client, "_init_timeout", default)
    return configured


def extract_trusted_authority(url: httpx.URL) -> tuple[str, str, int | None]:
    """Return ``(scheme, host, port)`` from *url* for use as a trusted-origin key.

    Including the **scheme** alongside host and port prevents two distinct
    leaks on redirects: credentials configured for ``example.test:443`` are not
    sent to ``example.test:9999`` (different port), and — critically — they are
    not re-attached after an ``https`` → ``http`` downgrade. Without the scheme,
    ``https://api.example`` and ``http://api.example`` both normalize to host
    ``api.example`` / port ``None`` and would compare equal, leaking the
    ``Authorization`` / ``X-API-Key`` headers over plaintext.
    """
    return (url.scheme, url.host, url.port)


def _ensure_same_origin_continuation(url: httpx.URL, base_url: httpx.URL) -> None:
    """Refuse an absolute request URL outside the client's configured origin.

    Pagination continuation links (``@odata.nextLink``, STAC ``rel="next"``)
    and explicit Service addresses may be absolute. A caller-supplied
    :class:`httpx.Client` applies its own default headers / ``auth`` to every
    request and bypasses the SDK's trusted-authority hook, so following such a
    link to another ``(scheme, host, port)`` would leak those credentials.
    Fail closed for every client instead of following it.
    """
    if extract_trusted_authority(url) == extract_trusted_authority(base_url):
        return
    raise HonuaError(
        f"Refusing request URL {url.scheme}://{url.netloc.decode('ascii')} "
        "outside the client's configured origin "
        f"{base_url.scheme}://{base_url.netloc.decode('ascii')}."
    )


def apply_sensitive_auth_headers(
    request: httpx.Request,
    *,
    trusted_authority: tuple[str, str, int | None] | None,
    auth_headers: Mapping[str, str],
    auth_provider: AuthProvider | None = None,
) -> None:
    """Attach or strip sensitive headers depending on the request target.

    Headers are only attached when the request's ``(scheme, host, port)``
    matches *trusted_authority* exactly; otherwise they are stripped to prevent
    credential leakage on redirects (including ``https`` → ``http`` downgrades).

    Raises:
        HonuaError: A request that may hold a credential in its body is redirected
            to another origin, or the redirect repeats a credential of the address.
    """
    if trusted_authority is None:
        return

    request_authority = (request.url.scheme, request.url.host, request.url.port)
    if request_authority == trusted_authority:
        _attach_credentials(request, {**_auth_provider_headers(auth_provider), **auth_headers})
        return

    _withhold_credentials(request)


def _withhold_credentials(request: httpx.Request) -> None:
    """Prepare *request* for another origin than the configured one."""
    method = request.extensions.get(_FIRST_METHOD_EXTENSION, request.method)
    if method not in REQUESTS_WITHOUT_A_BODY:
        raise HonuaError(
            f"Refusing to follow the redirect of a {method} request to {request.url.scheme}://{request.url.host}, "
            "because its body may hold a credential or change something. "
            "Configure the client for the address that answers it."
        )
    if _repeats_a_credential(request):
        raise HonuaError(
            f"Refusing a redirect to {request.url.scheme}://{request.url.host}, because its address repeats a "
            "credential of the first request. Send the credential in a header, or configure the client for that host."
        )
    for name in [name for name in request.headers if name.lower() not in _HEADERS_FOR_ANY_ORIGIN]:
        del request.headers[name]


def _repeats_a_credential(request: httpx.Request) -> bool:
    address = _fully_decoded(str(request.url))
    values = {_fully_decoded(value) for value in request.url.params.values()}
    return any(
        secret in values or (len(secret) >= _MIN_CREDENTIAL_LENGTH_INSIDE_TEXT and secret in address)
        for secret in request.extensions.get(_ADDRESS_CREDENTIALS_EXTENSION, ())
    )


def _fully_decoded(text: str) -> str:
    """Decode *text* as often as an address inside a parameter of another address needs it.

    A plus sign becomes a space, because it can stand for one.
    """
    return unquote_plus(unquote_plus(text)).replace("+", " ")


def _attach_credentials(request: httpx.Request, configured: Mapping[str, str]) -> None:
    """Attach the *configured* headers, except where the call states its own."""
    if request.method not in REQUESTS_WITHOUT_A_BODY:
        request.extensions = {**request.extensions, _FIRST_METHOD_EXTENSION: request.method}
    in_address = {
        _fully_decoded(value)
        for name, value in request.url.params.multi_items()
        if value and is_credential_parameter(name, request.url.path)
    }
    if in_address:
        known = request.extensions.get(_ADDRESS_CREDENTIALS_EXTENSION, frozenset())
        request.extensions = {**request.extensions, _ADDRESS_CREDENTIALS_EXTENSION: known | in_address}
    own = httpx.Headers(configured)
    stated = [name for name in SENSITIVE_AUTH_HEADER_NAMES if request.headers.get(name) not in (None, own.get(name))]
    if stated:
        request.extensions = {**request.extensions, CALL_CREDENTIALS_EXTENSION: tuple(stated)}
    for name, value in configured.items():
        request.headers.setdefault(name, value)


def _auth_provider_headers(auth_provider: AuthProvider | None) -> dict[str, str]:
    if auth_provider is None:
        return {}
    return normalize_auth_headers(auth_provider.auth_headers())


async def _resolve_dynamic_auth_headers_async(
    auth_provider: AuthProvider | AsyncAuthProvider | None,
) -> dict[str, str]:
    """Resolve dynamic provider headers without blocking the event loop.

    Prefers an awaitable ``auth_headers_async`` (see
    :class:`~honua_sdk.auth.AsyncAuthProvider`) so a network token refresh is
    awaited rather than run inline. A purely synchronous provider's
    ``auth_headers`` is executed in a worker thread so a blocking refresh does
    not stall the event loop.
    """
    if auth_provider is None:
        return {}
    if isinstance(auth_provider, AsyncAuthProvider):
        return normalize_auth_headers(await auth_provider.auth_headers_async())
    headers = await to_thread.run_sync(auth_provider.auth_headers)
    return normalize_auth_headers(headers)


async def apply_sensitive_auth_headers_async(
    request: httpx.Request,
    *,
    trusted_authority: tuple[str, str, int | None] | None,
    auth_headers: Mapping[str, str],
    auth_provider: AuthProvider | None = None,
) -> None:
    """Async variant of :func:`apply_sensitive_auth_headers`.

    Resolves dynamic provider headers via
    :func:`_resolve_dynamic_auth_headers_async` so a refreshable bearer
    provider does not block the event loop, then applies the same
    trusted-origin gate (attach only on an exact ``(scheme, host, port)``
    match; strip the sensitive headers otherwise).
    """
    if trusted_authority is None:
        return

    request_authority = (request.url.scheme, request.url.host, request.url.port)
    if request_authority == trusted_authority:
        _attach_credentials(request, {**await _resolve_dynamic_auth_headers_async(auth_provider), **auth_headers})
        return

    _withhold_credentials(request)


def parse_retry_after(value: str | None) -> float | None:
    """Parse a ``Retry-After`` header value into seconds, if possible.

    Accepts either the delta-seconds form (``"120"``) or the RFC 7231
    HTTP-date form (``"Wed, 21 Oct 2026 07:28:00 GMT"``). For HTTP-date
    values the returned delay is ``max(0, target - now)`` so a date in
    the past becomes ``0.0``. Returns ``None`` for ``None`` input or any
    value that cannot be parsed as either form.

    Non-finite delta-seconds values (``"inf"``, ``"infinity"``, ``"nan"``,
    ``"1e400"``) are rejected as unparseable rather than producing an
    effectively infinite (or instant-retry) sleep. The caller is then free
    to fall back to bounded exponential backoff.
    """
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    try:
        seconds = float(text)
    except (TypeError, ValueError):
        seconds = None
    # Reject inf/-inf/nan: a non-finite ``Retry-After`` would otherwise flow
    # un-capped into ``time.sleep`` and hang the client forever (or, for
    # ``nan``, silently coerce to retry-immediately). Treat it as "not a
    # delta-seconds value" so the HTTP-date branch (also a no-match here)
    # ultimately yields ``None``.
    if seconds is not None and not math.isfinite(seconds):
        seconds = None
    if seconds is not None:
        return max(0.0, seconds)
    try:
        target = parsedate_to_datetime(text)
    except (TypeError, ValueError):
        return None
    if target is None:
        return None
    if target.tzinfo is None:
        # RFC 7231 dates carry a zone; treat naive as UTC for safety.
        target = target.replace(tzinfo=UTC)
    return max(0.0, (target - datetime.now(UTC)).total_seconds())


def _dispatch_error_from_context(ctx: HttpErrorContext) -> HonuaHttpError:
    specialized = build_specialized_raster_error(ctx)
    if specialized is not None:
        return specialized
    is_geoservices = ctx.error_code is not None
    is_auth = (ctx.error_code in _GEOSERVICES_AUTH_CODES) if is_geoservices else (ctx.status_code in (401, 403))
    if is_auth:
        return HonuaAuthError(
            ctx.status_code,
            ctx.message,
            body=ctx.body,
            request_id=ctx.request_id,
            headers=ctx.headers,
            error_code=ctx.error_code,
            receipt=ctx.receipt,
        )
    is_rate_limit = (ctx.error_code == 429) if is_geoservices else (ctx.status_code == 429)
    if is_rate_limit:
        return HonuaRateLimitError(
            ctx.status_code,
            ctx.message,
            body=ctx.body,
            retry_after=ctx.retry_after,
            request_id=ctx.request_id,
            headers=ctx.headers,
            error_code=ctx.error_code,
            receipt=ctx.receipt,
        )
    return HonuaHttpError(
        ctx.status_code,
        ctx.message,
        body=ctx.body,
        request_id=ctx.request_id,
        headers=ctx.headers,
        error_code=ctx.error_code,
        receipt=ctx.receipt,
    )


def _with_retry_count(error: HonuaHttpError, response: httpx.Response) -> HonuaHttpError:
    # ``response.request`` raises when the response was built without a request.
    request: httpx.Request | None = getattr(response, "_request", None)
    if request is not None:
        error.retries = request.extensions.get(RETRIES_EXTENSION, 0)
    return error


def _build_http_error(
    *,
    status_code: int,
    message: str,
    body: Any | None,
    response: httpx.Response,
) -> HonuaHttpError:
    """Construct the right :class:`HonuaHttpError` subtype for *status_code*."""
    request_id = _response_request_id(response)
    headers = redact_headers(response.headers)
    retry_after = parse_retry_after(response.headers.get("retry-after"))
    receipt = _http_failure_receipt(
        transport_status=response.status_code,
        body=body,
        headers=headers,
        retry_after_seconds=retry_after,
    )
    error = _dispatch_error_from_context(
        HttpErrorContext(
            status_code=status_code,
            message=message,
            body=body,
            request_id=request_id,
            headers=headers,
            retry_after=retry_after,
            receipt=receipt,
        )
    )
    return _with_retry_count(error, response)


def _first_non_empty_str(mapping: Mapping[str, Any], keys: tuple[str, ...]) -> str | None:
    for key in keys:
        candidate = mapping.get(key)
        if isinstance(candidate, str) and candidate:
            return candidate
    return None


def to_http_error(response: httpx.Response) -> HonuaHttpError:
    body: Any | None = None
    message = response.reason_phrase or "Request failed"

    if response.content:
        try:
            body = response.json()
        except ValueError:
            body = response.text
    if isinstance(body, Mapping):
        message = describe_failure(body) or message

    return _build_http_error(
        status_code=response.status_code,
        message=message,
        body=body,
        response=response,
    )


def describe_failure(body: Mapping[str, Any]) -> str | None:
    """Return the server's own explanation from an error body, or ``None`` when it gives none."""
    error = body.get("error")
    if isinstance(error, Mapping):
        return _first_non_empty_str(error, ("message", "detail", "title", "code"))
    if isinstance(error, str) and error:
        return _first_non_empty_str(body, ("detail", "message", "title", "error_description")) or error
    return _first_non_empty_str(body, ("detail", "message", "title"))


#: The members of a JSON object that only reports an outcome. A body with any
#: other member, such as a job document or edit results, carries an answer.
_ENVELOPE_MEMBERS = frozenset(
    {
        "code",
        "correlationId",
        "data",
        "detail",
        "details",
        "error",
        "errorCode",
        "errors",
        "instance",
        "message",
        "requestId",
        "status",
        "success",
        "timestamp",
        "title",
        "traceId",
        "type",
    }
)


def declares_failure(body: Mapping[str, Any]) -> bool:
    """Return whether *body* says that the request failed."""
    if body.get("success") is False:
        return True
    error = body.get("error")
    return isinstance(error, Mapping) and _first_non_empty_str(error, ("message", "code")) is not None


def raise_for_error_envelope(response: httpx.Response, payload: Mapping[str, Any]) -> None:
    """Raise when the JSON body of a successful response reports a failure.

    The GeoServices REST protocol answers HTTP 200 with a body of the form
    ``{"error": {"code": 400, "message": "...", "details": [...]}}``. Such an
    error raises the exception for its code. A body that has no numeric code
    but says that the request failed raises :class:`HonuaResponseError`, unless
    it also carries an answer, such as the status of a failed job.
    """
    error = payload.get("error")
    code = _integer_code(error.get("code")) if isinstance(error, Mapping) else None
    if code is not None:
        raise _build_geoservices_error(
            error_code=code,
            message=describe_failure(payload) or response.reason_phrase or "GeoServices request failed",
            body=payload,
            response=response,
        )
    if declares_failure(payload) and _ENVELOPE_MEMBERS.issuperset(payload):
        message = describe_failure(payload) or "The server reported that the request failed."
        raise build_response_error(response, message, payload)


def build_response_error(response: httpx.Response, message: str, body: Any = None) -> HonuaResponseError:
    """Construct the error for a successful *response* whose body is not a usable answer."""
    return HonuaResponseError(
        response.status_code,
        message,
        body=response.text if body is None else body,
        request_id=_response_request_id(response),
        headers=redact_headers(response.headers),
    )


def _integer_code(code: object) -> int | None:
    if isinstance(code, int) and not isinstance(code, bool):
        return code
    if isinstance(code, str) and re.fullmatch(r"-?\d{1,10}", code):
        return int(code)
    return None


def _response_request_id(response: httpx.Response) -> str | None:
    request_id: str | None = (
        response.headers.get("x-request-id")
        or response.headers.get("honua-request-id")
        or response.headers.get("x-correlation-id")
    )
    return request_id


# GeoServices auth/token error codes. These are an application code space,
# NOT HTTP statuses: 498 = Invalid Token, 499 = Token Required, 403 = permission
# denied. They must map to HonuaAuthError so ``except HonuaAuthError`` catches a
# token-required rejection.
_GEOSERVICES_AUTH_CODES = frozenset({401, 403, 498, 499})


def _normalize_geoservices_status(error_code: int) -> int:
    """Map a GeoServices envelope ``code`` onto a sane ``status_code`` surface.

    GeoServices codes are an application code space, so an arbitrary code (e.g. a
    large negative HRESULT-style value such as ``-2147217395``) must not be
    surfaced verbatim as an HTTP ``status_code``. Codes that already fall in the
    valid HTTP range are passed through; token authentication codes (``498``/``499``)
    normalize to ``401`` rather than ``403``; everything else normalizes to ``500``
    (server-side failure). The original code is always preserved on ``error_code``.
    """
    if error_code in (498, 499):
        return 401
    if error_code in _GEOSERVICES_AUTH_CODES:
        return error_code
    if 100 <= error_code <= 599:
        return error_code
    return 500


def _build_geoservices_error(
    *,
    error_code: int,
    message: str,
    body: Any | None,
    response: httpx.Response,
) -> HonuaHttpError:
    """Construct a Honua exception from a GeoServices error envelope.

    Chooses the exception subtype from a GeoServices-aware mapping (auth/token
    codes -> :class:`HonuaAuthError`) rather than reinterpreting the envelope
    code as an HTTP status, and records the original GeoServices REST code on ``error_code``.
    """
    request_id = _response_request_id(response)
    headers = redact_headers(response.headers)
    status_code = _normalize_geoservices_status(error_code)
    retry_after = parse_retry_after(response.headers.get("retry-after"))
    receipt = _http_failure_receipt(
        transport_status=getattr(response, "status_code", 200),
        body=body,
        headers=headers,
        protocol_code=error_code,
        retry_after_seconds=retry_after,
    )
    error = _dispatch_error_from_context(
        HttpErrorContext(
            status_code=status_code,
            message=message,
            body=body,
            request_id=request_id,
            headers=headers,
            retry_after=retry_after,
            receipt=receipt,
            error_code=error_code,
        )
    )
    return _with_retry_count(error, response)


#: Every error type the HTTP library raises. They share no base class.
HTTP_LIBRARY_ERRORS = (httpx.HTTPError, httpx.InvalidURL, httpx.StreamError, httpx.CookieConflict)


def to_transport_error(error: Exception) -> HonuaTransportError:
    """Map one of :data:`HTTP_LIBRARY_ERRORS` to the Honua exception hierarchy.

    ``httpx.TimeoutException`` becomes :class:`HonuaTimeoutError`; every
    other error becomes :class:`HonuaTransportError`.
    """
    # ``error.request`` raises when the error was built without a request.
    request: httpx.Request | None = getattr(error, "_request", None)
    if isinstance(error, httpx.TimeoutException) and request is not None:
        exc: HonuaTransportError = _to_timeout_error(error, request)
    else:
        kind = HonuaTimeoutError if isinstance(error, httpx.TimeoutException) else HonuaTransportError
        exc = kind(f"Transport error: {str(error) or error.__class__.__name__}")
    exc.cause_type = error.__class__.__name__
    exc.url = redact_url(str(request.url)) if request is not None else None
    return exc


_TIMEOUT_PHASES: dict[type[httpx.TimeoutException], str] = {
    httpx.ConnectTimeout: "connect",
    httpx.ReadTimeout: "read",
    httpx.WriteTimeout: "write",
    httpx.PoolTimeout: "pool",
}

#: Request extension in which the retry transports count how often they sent the request.
ATTEMPTS_EXTENSION = "honua_attempts"

#: Request extension in which they count the attempts that followed a failure, without a renewed sign-in.
RETRIES_EXTENSION = "honua_retries"


def _to_timeout_error(error: httpx.TimeoutException, request: httpx.Request) -> HonuaTimeoutError:
    phase = _TIMEOUT_PHASES.get(type(error), "read")
    limit = (request.extensions.get("timeout") or {}).get(phase)
    attempts = request.extensions.get(ATTEMPTS_EXTENSION, 1)
    path = redact_url(request.url.path)
    limit_text = f" ({phase} limit: {limit:g} seconds)" if limit is not None else ""
    exc = HonuaTimeoutError(
        f"Transport error: {request.method} {path} timed out after "
        f"{attempts} {'attempt' if attempts == 1 else 'attempts'}{limit_text}."
    )
    exc.request_path = path
    exc.limit_seconds = limit
    exc.attempts = attempts
    return exc
