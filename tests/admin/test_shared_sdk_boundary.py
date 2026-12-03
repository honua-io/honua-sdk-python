"""Admin's shared SDK utility boundary."""

from __future__ import annotations

from honua_admin import _async_client as admin_async_client
from honua_admin import _client as admin_client
from honua_sdk import _http, http as honua_http
from honua_sdk._async_retry import AsyncRetryTransport
from honua_sdk._retry import RetryTransport
from honua_sdk.auth import AuthProvider
from honua_sdk.errors import HonuaHttpError

_HTTP_HELPERS = (
    "apply_sensitive_auth_headers",
    "apply_sensitive_auth_headers_async",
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
    "to_http_error",
    "to_transport_error",
    "validate_auth_configuration",
    "validate_external_client_auth_configuration",
)


def test_public_http_module_reexports_admin_dependencies() -> None:
    assert honua_http.AsyncRetryTransport is AsyncRetryTransport
    assert honua_http.AuthProvider is AuthProvider
    assert honua_http.HonuaHttpError is HonuaHttpError
    assert honua_http.RetryTransport is RetryTransport
    for name in _HTTP_HELPERS:
        assert getattr(honua_http, name) is getattr(_http, name), name


def test_public_http_module_exports_no_underscore_names() -> None:
    assert not [name for name in honua_http.__all__ if name.startswith("_")]


def test_admin_clients_use_public_http_boundary() -> None:
    assert admin_client.AuthProvider is honua_http.AuthProvider
    assert admin_client.RetryTransport is honua_http.RetryTransport
    assert admin_client.apply_sensitive_auth_headers is honua_http.apply_sensitive_auth_headers
    assert admin_client.encode_path_segment is honua_http.encode_path_segment
    assert admin_client.encode_request_path is honua_http.encode_request_path
    assert admin_client.join_base_path is honua_http.join_base_path
    assert admin_client.merge_request_headers is honua_http.merge_request_headers
    assert admin_client.to_http_error is honua_http.to_http_error

    assert admin_async_client.AsyncRetryTransport is honua_http.AsyncRetryTransport
    assert admin_async_client.AuthProvider is honua_http.AuthProvider
    assert (
        admin_async_client.apply_sensitive_auth_headers_async
        is honua_http.apply_sensitive_auth_headers_async
    )
    assert admin_async_client.encode_path_segment is honua_http.encode_path_segment
    assert admin_async_client.encode_request_path is honua_http.encode_request_path
    assert admin_async_client.join_base_path is honua_http.join_base_path
    assert admin_async_client.merge_request_headers is honua_http.merge_request_headers
    assert admin_async_client.to_http_error is honua_http.to_http_error
