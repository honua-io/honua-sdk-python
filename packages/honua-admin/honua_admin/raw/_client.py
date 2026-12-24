"""Raw OpenAPI client covering every Honua Admin REST operation."""
# AUTO-GENERATED from packages/honua-admin/honua_admin/raw/_async_client.py
# by scripts/gen_sync.py — do not edit by hand.
# Edit the async source-of-truth and run `python scripts/gen_sync.py`.

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

import httpx
from honua_sdk._masked_printing import print_without_credentials
from honua_sdk.http import AuthProvider

from honua_admin._client import HonuaAdminClient

from ._codec import (
    RawRequest,
    RawResponse,
    build_operation_path,
    build_request_options,
    decode_response,
    lookup_operation,
    normalize_base_path,
)
from .generated import (
    ADMIN_API_BASE_PATH,
    ADMIN_OPERATIONS,
    AdminOperationDescriptor,
    AdminOperationId,
)


@print_without_credentials
@dataclass(frozen=True, slots=True)
class RawClientOptions:
    """Connection options when constructing :class:`RawAdminClient` from a URL."""

    timeout: float = 30.0
    api_key: str | None = None
    auth_provider: AuthProvider | None = None
    follow_redirects: bool = False
    transport: httpx.BaseTransport | None = None
    max_retries: int = 3
    allow_insecure_http: bool = False
    base_path: str = ADMIN_API_BASE_PATH


class RawAdminClient:
    """Synchronous raw client covering every operation in ``admin-api.json``."""

    def __init__(
        self,
        target: HonuaAdminClient | str,
        *,
        options: RawClientOptions | None = None,
        base_path: str | None = None,
    ) -> None:
        if isinstance(target, HonuaAdminClient):
            if options is not None:
                raise ValueError("Pass `options` only when constructing from a base URL string.")
            self._admin = target
            self._owns_admin = False
            self._base_path = normalize_base_path(base_path or ADMIN_API_BASE_PATH)
            return

        opts = options or RawClientOptions()
        self._admin = HonuaAdminClient(
            target,
            timeout=opts.timeout,
            api_key=opts.api_key,
            auth_provider=opts.auth_provider,
            follow_redirects=opts.follow_redirects,
            transport=opts.transport,
            max_retries=opts.max_retries,
            allow_insecure_http=opts.allow_insecure_http,
        )
        self._owns_admin = True
        self._base_path = normalize_base_path(base_path or opts.base_path)

    def __enter__(self) -> "RawAdminClient":
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

    def close(self) -> None:
        """Close the underlying admin client when owned by this raw client."""
        if self._owns_admin:
            self._admin.close()

    @property
    def operations(self) -> Mapping[AdminOperationId, AdminOperationDescriptor]:
        """Return the immutable catalog of every pinned Admin REST operation."""
        return ADMIN_OPERATIONS

    def operation(self, operation_id: AdminOperationId) -> AdminOperationDescriptor:
        """Return the OpenAPI descriptor for ``operation_id``."""
        return lookup_operation(operation_id)

    def call(
        self,
        operation_id: AdminOperationId,
        request: RawRequest | None = None,
    ) -> RawResponse:
        """Invoke any pinned Honua Admin REST operation by its OpenAPI ``operationId``."""
        descriptor = lookup_operation(operation_id)
        req = request or RawRequest()
        path = build_operation_path(self._base_path, descriptor.path, req.path)
        send_options = build_request_options(descriptor, req)
        if descriptor.method == "POST":
            send_options["headers"] = self._admin._idempotency_headers(
                req.idempotency_key,
                extra=send_options.get("headers"),
            )
            send_options["idempotency_key"] = None
        response = self._admin._send_raw_request(descriptor.method, path, send_options)
        return RawResponse(
            operation_id=operation_id,
            status_code=response.status_code,
            data=decode_response(response),
            headers=response.headers,
            response=response,
        )
