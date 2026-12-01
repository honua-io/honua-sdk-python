"""Public HTTP utility surface shared with first-party Honua packages.

This module is the supported import boundary for first-party packages
(e.g. ``honua-admin``) that need to reuse the SDK's HTTP transport,
auth-header handling, URL normalization, retry transports, and error
translation. Importing these symbols from this module — rather than
from the historical leading-underscore :mod:`honua_sdk._shared` or
:mod:`honua_sdk._http` modules — signals that the dependency is part
of the SDK's intentional public-for-first-parties surface.

Canonical public names (use these in new code)
----------------------------------------------

Transports / auth / error helpers:

* :class:`AsyncRetryTransport`
* :class:`RetryTransport`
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
* :func:`ensure_secure_credential_transport` — refuse credentials over
  non-loopback plain HTTP unless opted in (``HONUA_ALLOW_INSECURE_HTTP``)
* :func:`validate_auth_configuration`
* :func:`validate_external_client_auth_configuration`
* :func:`warn_deprecated_bearer_token`
* :func:`to_http_error`             — :class:`httpx.Response` → :class:`HonuaHttpError`
* :func:`to_transport_error`        — :class:`httpx.HTTPError` → :class:`HonuaTransportError`
* :func:`parse_retry_after`         — accepts seconds-int or HTTP-date

Error classes:

* :class:`HonuaAuthError`, :class:`HonuaHttpError`, :class:`HonuaRateLimitError`,
  :class:`HonuaTimeoutError`, :class:`HonuaTransportError`

Back-compat aliases
-------------------

The original leading-underscore names
(``_apply_sensitive_auth_headers``, ``_build_sensitive_auth_headers``,
``_encode_path_segment``, ``_extract_trusted_authority``,
``_normalize_base_url``, ``_to_http_error``, ``_to_transport_error``,
``_validate_auth_configuration``,
``_validate_external_client_auth_configuration``) are kept as aliases
for first-party packages still pinned to the underscore spelling, and
remain re-exported from :mod:`honua_sdk._shared`. New code should use
the canonical names above.
"""

from __future__ import annotations

from ._async_retry import AsyncNonClosingTransport, AsyncRetryTransport
from ._auth_refresh import (
    build_auth_refresh_hook,
    build_auth_refresh_hook_async,
    refresh_auth_headers,
    refresh_auth_headers_async,
)
from ._http import (
    INSECURE_HTTP_OPT_IN_ENV,
    _apply_sensitive_auth_headers,
    _apply_sensitive_auth_headers_async,
    _build_sensitive_auth_headers,
    _encode_path_segment,
    _ensure_secure_credential_transport,
    _extract_trusted_authority,
    _normalize_base_url,
    _parse_retry_after,
    _to_http_error,
    _to_transport_error,
    _validate_auth_configuration,
    _validate_external_client_auth_configuration,
    build_idempotency_headers,
    encode_request_path,
    join_base_path,
    merge_request_headers,
)
from ._retry import NonClosingTransport, RetryTransport
from .auth import AuthProvider
from .errors import (
    HonuaAuthError,
    HonuaHttpError,
    HonuaRateLimitError,
    HonuaTimeoutError,
    HonuaTransportError,
)

# Canonical (non-underscore) aliases. The underscore-prefixed originals
# remain importable for back-compat with code pinned to those names.
apply_sensitive_auth_headers = _apply_sensitive_auth_headers
apply_sensitive_auth_headers_async = _apply_sensitive_auth_headers_async
build_sensitive_auth_headers = _build_sensitive_auth_headers
encode_path_segment = _encode_path_segment
ensure_secure_credential_transport = _ensure_secure_credential_transport
extract_trusted_authority = _extract_trusted_authority
normalize_base_url = _normalize_base_url
parse_retry_after = _parse_retry_after
to_http_error = _to_http_error
to_transport_error = _to_transport_error
validate_auth_configuration = _validate_auth_configuration
validate_external_client_auth_configuration = _validate_external_client_auth_configuration


def warn_deprecated_bearer_token(
    bearer_token: str | None,
    *,
    stacklevel: int = 3,
) -> None:
    """Compatibility no-op retained for first-party ``0.5.x`` callers."""
    _ = bearer_token, stacklevel


_warn_deprecated_bearer_token = warn_deprecated_bearer_token

__all__ = [
    "INSECURE_HTTP_OPT_IN_ENV",
    "AsyncNonClosingTransport",
    "AsyncRetryTransport",
    "AuthProvider",
    "HonuaAuthError",
    "HonuaHttpError",
    "HonuaRateLimitError",
    "HonuaTimeoutError",
    "HonuaTransportError",
    "NonClosingTransport",
    "RetryTransport",
    "_apply_sensitive_auth_headers",
    "_build_sensitive_auth_headers",
    "_encode_path_segment",
    "_extract_trusted_authority",
    "_normalize_base_url",
    "_to_http_error",
    "_to_transport_error",
    "_validate_auth_configuration",
    "_validate_external_client_auth_configuration",
    "_warn_deprecated_bearer_token",
    "apply_sensitive_auth_headers",
    "apply_sensitive_auth_headers_async",
    "build_auth_refresh_hook",
    "build_auth_refresh_hook_async",
    "build_idempotency_headers",
    "build_sensitive_auth_headers",
    "encode_path_segment",
    "encode_request_path",
    "ensure_secure_credential_transport",
    "extract_trusted_authority",
    "join_base_path",
    "merge_request_headers",
    "normalize_base_url",
    "parse_retry_after",
    "refresh_auth_headers",
    "refresh_auth_headers_async",
    "to_http_error",
    "to_transport_error",
    "validate_auth_configuration",
    "validate_external_client_auth_configuration",
    "warn_deprecated_bearer_token",
]
