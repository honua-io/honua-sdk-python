"""Public HTTP utility surface shared with first-party Honua packages.

This module is the supported import boundary for first-party packages
(e.g. ``honua-admin``) that need to reuse the SDK's HTTP transport,
auth-header handling, URL normalization, retry transports, and error
translation.

Public names
------------

Transports / auth / error helpers:

* :class:`AsyncRetryTransport`
* :class:`RetryTransport`
* :class:`AsyncDefaultTransport`, :class:`DefaultTransport` — the route of a client without
  ``client=`` or ``transport=``: direct, or through the proxy that the environment names
* :class:`AsyncClientRoutes`, :class:`ClientRoutes` — the connections of an existing ``httpx``
  client, with its proxies and certificates, without its credentials
* :class:`AsyncRetryingClientRoutes`, :class:`RetryingClientRoutes` — the same with the retries of
  the client, without its renewal of credentials
* :class:`AuthProvider`

HTTP helpers (no leading underscore):

* :func:`normalize_base_url`        — strip + re-append trailing slash
* :func:`encode_path_segment`       — URL-safe path segment encoder
* :func:`join_base_path`            — preserve sub-path deployments
* :func:`encode_request_path`       — raw-path bytes for httpx URL overrides
* :func:`merge_request_headers`
* :func:`build_idempotency_headers`
* :func:`build_sensitive_auth_headers`
* :func:`apply_sensitive_auth_headers`
* :func:`apply_sensitive_auth_headers_async` — awaitable variant for async
  clients; resolves dynamic/async auth providers without blocking the loop
* :func:`extract_trusted_authority`
* :func:`supplied_client_base_url` — the base URL of requests over a supplied HTTP client
* :func:`under_base_path`           — keep a root-relative link under the path of the base URL
* :func:`supplied_client_base_url_error` — the error for a new base URL on a supplied HTTP client
* :func:`sticky_timeout`            — timeout of a client after ``with_options``
* :func:`ensure_secure_credential_transport` — refuse credentials over
  non-loopback plain HTTP unless opted in (``HONUA_ALLOW_INSECURE_HTTP``)
* :func:`validate_auth_configuration`
* :func:`validate_external_client_auth_configuration`
* :func:`to_http_error`             — :class:`httpx.Response` → :class:`HonuaHttpError`
* ``HTTP_LIBRARY_ERRORS``           — every error type that ``httpx`` raises, for ``except`` clauses
* :func:`to_transport_error`        — any of ``HTTP_LIBRARY_ERRORS`` → :class:`HonuaTransportError`
* :func:`decode_json`, :func:`parse_json_response_body`, :func:`check_content`,
  :func:`required_rows`, :func:`with_rows`, :func:`decode_model`,
  :func:`decode_model_list`          — decoders that raise :class:`HonuaResponseError`
  when a success response is not a usable answer
* :func:`with_whole_body`           — ask for a new request when the body is lost on the way
* :func:`parse_retry_after`         — accepts seconds-int or HTTP-date

Paged reads:

* :func:`walk_pages`, :func:`walk_pages_async` — read pages until the last row, or raise
* :class:`PageWindow`, :class:`PagePosition`, :class:`PageReading`, :func:`row_key_set`

Error classes:

* :class:`HonuaAuthError`, :class:`HonuaHttpError`, :class:`HonuaRateLimitError`,
  :class:`HonuaResponseError`, :class:`HonuaTimeoutError`, :class:`HonuaTransportError`
"""

from __future__ import annotations

from ._arguments import time_limit
from ._async_page_walker import walk_pages_async
from ._async_retry import AsyncNonClosingTransport, AsyncRetryTransport
from ._auth_refresh import (
    build_auth_refresh_hook,
    build_auth_refresh_hook_async,
    refresh_auth_headers,
    refresh_auth_headers_async,
)
from ._call_options import apply_call_options
from ._default_transport import (
    AsyncClientRoutes,
    AsyncDefaultTransport,
    AsyncRetryingClientRoutes,
    ClientRoutes,
    DefaultTransport,
    RetryingClientRoutes,
)
from ._http import (
    HTTP_LIBRARY_ERRORS,
    INSECURE_HTTP_OPT_IN_ENV,
    apply_sensitive_auth_headers,
    apply_sensitive_auth_headers_async,
    build_idempotency_headers,
    build_sensitive_auth_headers,
    encode_path_segment,
    encode_request_path,
    ensure_secure_credential_transport,
    extract_trusted_authority,
    join_base_path,
    merge_request_headers,
    normalize_base_url,
    parse_retry_after,
    sticky_timeout,
    supplied_client_base_url,
    supplied_client_base_url_error,
    to_http_error,
    to_transport_error,
    under_base_path,
    validate_auth_configuration,
    validate_external_client_auth_configuration,
)
from ._page_walk import PagePosition, PageReading, PageWindow, row_key_set
from ._page_walker import walk_pages
from ._responses import (
    check_content,
    decode_json,
    decode_model,
    decode_model_list,
    parse_json_response_body,
    required_rows,
    with_rows,
)
from ._retry import NonClosingTransport, RetryTransport
from ._retry_core import with_whole_body
from .auth import AuthProvider
from .errors import (
    HonuaAuthError,
    HonuaHttpError,
    HonuaRateLimitError,
    HonuaResponseError,
    HonuaTimeoutError,
    HonuaTransportError,
)

__all__ = [
    "HTTP_LIBRARY_ERRORS",
    "INSECURE_HTTP_OPT_IN_ENV",
    "AsyncClientRoutes",
    "AsyncDefaultTransport",
    "AsyncNonClosingTransport",
    "AsyncRetryTransport",
    "AsyncRetryingClientRoutes",
    "AuthProvider",
    "ClientRoutes",
    "DefaultTransport",
    "HonuaAuthError",
    "HonuaHttpError",
    "HonuaRateLimitError",
    "HonuaResponseError",
    "HonuaTimeoutError",
    "HonuaTransportError",
    "NonClosingTransport",
    "PagePosition",
    "PageReading",
    "PageWindow",
    "RetryTransport",
    "RetryingClientRoutes",
    "apply_call_options",
    "apply_sensitive_auth_headers",
    "apply_sensitive_auth_headers_async",
    "build_auth_refresh_hook",
    "build_auth_refresh_hook_async",
    "build_idempotency_headers",
    "build_sensitive_auth_headers",
    "check_content",
    "decode_json",
    "decode_model",
    "decode_model_list",
    "encode_path_segment",
    "encode_request_path",
    "ensure_secure_credential_transport",
    "extract_trusted_authority",
    "join_base_path",
    "merge_request_headers",
    "normalize_base_url",
    "parse_json_response_body",
    "parse_retry_after",
    "refresh_auth_headers",
    "refresh_auth_headers_async",
    "required_rows",
    "row_key_set",
    "sticky_timeout",
    "supplied_client_base_url",
    "supplied_client_base_url_error",
    "time_limit",
    "to_http_error",
    "to_transport_error",
    "under_base_path",
    "validate_auth_configuration",
    "validate_external_client_auth_configuration",
    "walk_pages",
    "walk_pages_async",
    "with_rows",
    "with_whole_body",
]
