"""Async Admin API client for Honua Server."""

from __future__ import annotations

import copy
import warnings
from collections.abc import Mapping
from types import EllipsisType
from typing import TYPE_CHECKING, Any, BinaryIO

import httpx
from honua_sdk.http import (
    AsyncNonClosingTransport,
    AsyncRetryTransport,
    AuthProvider,
    apply_sensitive_auth_headers_async,
    build_auth_refresh_hook_async,
    build_idempotency_headers,
    build_sensitive_auth_headers,
    encode_path_segment,  # noqa: F401
    encode_request_path,
    ensure_secure_credential_transport,
    extract_trusted_authority,
    join_base_path,
    merge_request_headers,
    normalize_base_url,
    to_http_error,
    to_transport_error,
    validate_auth_configuration,
    validate_external_client_auth_configuration,
    warn_deprecated_bearer_token,
)

from . import _endpoints
from ._catalog import LayerListQuery, PublishedLayerPage, ServiceListPage, ServiceListQuery
from ._models import (
    DEFAULT_STYLE_ENCODING as _DEFAULT_STYLE_ENCODING,
)
from ._models import (
    AdminCapabilitiesResponse,
    AdminCompatibilityBaseline,
    AdminCompatibilityCheckResult,
    AdminCompatibilityFeatureFlags,
    AdminVersionResponse,
    BackgroundImportResponse,
    ConnectionTestResult,
    CreateSecureConnectionRequest,
    EncryptionValidationResult,
    Folder,
    ImportResult,
    KeyRotationResult,
    LayerStyleResponse,
    LayerStyleUpdateRequest,
    MigrationInventoryScanRequest,
    MigrationSourceInventoryArtifact,
    OgcStyleMetadata,
    OgcStylesheet,
    OgcStylesList,
    OperationProposalDetail,
    OperationProposalSummary,
    PublishedLayerSummary,
    PublishLayerRequest,
    SecureConnectionDetail,
    SecureConnectionSummary,
    ServiceSettingsResponse,
    ServiceSummary,
    StyleEncoding,
    TableDiscoveryResponse,
    ToolboxTranslationManifest,
    ToolboxTranslationReport,
    UpdateSecureConnectionRequest,
    evaluate_admin_compatibility,
)
from ._subclients_ops_async import AsyncAdminSubclientsMixin
from ._transfer_async import AsyncAdminTransferMixin

if TYPE_CHECKING:
    from ._job_diagnostics import AsyncAdminJobDiagnostics
    from .raw._async_client import AsyncRawAdminClient


class AsyncHonuaAdminClient(AsyncAdminSubclientsMixin, AsyncAdminTransferMixin):
    """Asynchronous client for the Honua Admin (control-plane) API.

    Async counterpart to :class:`HonuaAdminClient`: methods map 1:1 to
    admin REST endpoints (services, connections, layers, styles, config)
    and return typed model objects. Use :attr:`raw` for generated access
    to every operation in ``admin-api.json``.

    Authentication is configured at construction with at most one of
    ``api_key``, ``bearer_token``, or ``auth_provider`` (mutually
    exclusive). ``bearer_token=`` is a supported shorthand for static bearer
    authentication; use ``auth_provider=`` for rotating or custom credentials.
    When ``client`` is supplied as a pre-built :class:`httpx.AsyncClient`, no
    auth kwargs may be passed — configure them on the client instead.

    Retries: only idempotent methods (GET/HEAD/PUT/DELETE/OPTIONS) on
    transient statuses (429/502/503/504) are retried by default. Opt
    POST in by configuring ``retry_methods`` on the underlying retry
    transport; mutating helpers (``create_connection``, ``publish_layer``)
    then auto-generate ``Idempotency-Key`` headers.

    Use as an async context manager so the underlying transport closes
    deterministically::

        async with AsyncHonuaAdminClient("https://example.com", api_key="...") as admin:
            services = await admin.list_services()

    Per-call overrides (``timeout``, ``extra_headers``,
    ``idempotency_key``) are exposed on every method; use
    :meth:`with_options` for sticky per-clone overrides (shared
    transport unless ``base_url`` is supplied).

    All HTTP failures surface as :class:`HonuaHttpError` (or one of its
    status-specific subclasses such as :class:`HonuaAuthError` /
    :class:`HonuaRateLimitError`); transport-level failures surface as
    :class:`HonuaTransportError` (and its subclass
    :class:`HonuaTimeoutError`).

    See also: :class:`honua_sdk.AsyncHonuaClient` and
    ``docs/core-client.md``.
    """

    MINIMUM_SUPPORTED_SERVER_BASELINE = AdminCompatibilityBaseline()

    def __init__(
        self,
        base_url: str,
        *,
        timeout: float = 30.0,
        api_key: str | None = None,
        bearer_token: str | None = None,
        auth_provider: AuthProvider | None = None,
        follow_redirects: bool = False,
        client: httpx.AsyncClient | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        max_retries: int = 3,
        allow_insecure_http: bool = False,
    ) -> None:
        """Construct an async admin client bound to a single Honua deployment.

        Args:
            base_url: Server base URL (scheme + host + optional path
                prefix). Trailing slashes are normalized.
            timeout: Request timeout in seconds applied to every call.
            api_key: Optional ``X-API-Key`` header value. Mutually
                exclusive with passing a pre-built ``client``.
            bearer_token: Optional ``Authorization: Bearer …`` value.
                Mutually exclusive with ``auth_provider`` and with a
                pre-built ``client``.
            auth_provider: Pluggable provider that yields request-time
                auth headers. Mutually exclusive with ``bearer_token``
                and with a pre-built ``client``.
            follow_redirects: Whether the underlying
                :class:`httpx.AsyncClient` follows 3xx redirects.
                Sensitive auth headers are still stripped when redirected
                to a different authority.
            client: A caller-supplied :class:`httpx.AsyncClient`. When
                set, the SDK will not own or close the client and the
                auth kwargs above must not be passed (configure them on
                the client instead).
            transport: A caller-supplied
                :class:`httpx.AsyncBaseTransport`. Mutually exclusive with
                ``client``. Use this to inject a
                :class:`httpx.MockTransport` in tests.
            max_retries: Maximum number of retry attempts on transient
                HTTP statuses (429/502/503/504). ``0`` disables retries.
                Only safe methods (GET/HEAD/PUT/DELETE/OPTIONS) and
                transient statuses (429/502/503/504) are retried by
                default.
            allow_insecure_http: Allow credentials over a plain ``http://``
                base URL whose host is not ``localhost`` or a loopback
                address. Off by default; ``HONUA_ALLOW_INSECURE_HTTP=1``
                opts in from the environment.

        Raises:
            ValueError: ``client`` and ``transport`` are both supplied,
                auth kwargs are supplied alongside a pre-built ``client``,
                or credentials are configured for a non-loopback
                ``http://`` base URL without opting in.
        """
        if client is not None and transport is not None:
            raise ValueError("Provide either `client` or `transport`, not both.")
        validate_auth_configuration(bearer_token=bearer_token, auth_provider=auth_provider)
        warn_deprecated_bearer_token(bearer_token)
        validate_external_client_auth_configuration(
            client=client,
            api_key=api_key,
            bearer_token=bearer_token,
            auth_provider=auth_provider,
        )
        ensure_secure_credential_transport(
            base_url,
            has_credentials=bool(api_key) or bool(bearer_token) or auth_provider is not None,
            allow_insecure_http=allow_insecure_http,
        )

        # Stash constructor inputs so ``with_options`` can build an
        # independent clone without re-deriving these from ``self``.
        self._init_base_url = base_url
        self._init_timeout = timeout
        self._init_api_key = api_key
        self._init_bearer_token = bearer_token
        self._init_auth_provider = auth_provider
        self._init_follow_redirects = follow_redirects
        self._init_transport = transport
        self._init_max_retries = max_retries
        self._init_allow_insecure_http = allow_insecure_http

        self._owns_client = client is None
        # Per-request overrides set by ``with_options``; ``None`` means the
        # underlying client's defaults apply.
        self._options_timeout: float | None = None
        self._options_max_retries: int | None = None
        # Track retry-eligible methods so mutating helpers can auto-generate
        # idempotency keys when callers opted ``POST`` into ``retry_methods``.
        self._retry_methods: frozenset[str] = frozenset()
        if client is not None:
            self._client = client
            # Capture the public ``base_url`` from the supplied client so we
            # never reach into the private ``_base_url`` attribute of
            # :class:`httpx.AsyncClient` from request-time code paths.
            self._base_url: httpx.URL = httpx.URL(client.base_url)
            return

        normalized_base_url = normalize_base_url(base_url)
        self._base_url = httpx.URL(normalized_base_url)
        trusted_authority = extract_trusted_authority(self._base_url)
        auth_headers = build_sensitive_auth_headers(api_key=api_key, bearer_token=bearer_token)

        async def _request_hook(request: httpx.Request) -> None:
            await apply_sensitive_auth_headers_async(
                request,
                trusted_authority=trusted_authority,
                auth_headers=auth_headers,
                auth_provider=auth_provider,
            )

        effective_transport = transport
        inner = effective_transport or httpx.AsyncHTTPTransport()
        retry_transport = AsyncRetryTransport(inner, max_retries=max_retries)
        retry_transport.set_auth_refresh(build_auth_refresh_hook_async(trusted_authority, auth_provider))
        effective_transport = retry_transport
        self._retry_methods = retry_transport.retry_methods

        self._client = httpx.AsyncClient(
            base_url=self._base_url,
            timeout=timeout,
            follow_redirects=follow_redirects,
            transport=effective_transport,
            event_hooks={"request": [_request_hook]},
        )

    # -- context manager ----------------------------------------------------

    async def __aenter__(self) -> AsyncHonuaAdminClient:
        return self

    async def __aexit__(self, exc_type: object, exc: object, tb: object) -> None:
        await self.close()

    async def close(self) -> None:
        """Release underlying HTTP resources if this instance owns the client.

        When constructed with an externally supplied
        :class:`httpx.AsyncClient`, ownership stays with the caller and
        this coroutine is a no-op.
        """
        if self._owns_client:
            await self._client.aclose()

    def with_options(
        self,
        *,
        timeout: float | None = None,
        max_retries: int | None = None,
        base_url: str | None = None,
    ) -> AsyncHonuaAdminClient:
        """Return a clone with overridden options.

        When only ``timeout`` and/or ``max_retries`` are supplied, the
        returned client **reuses the original's** :class:`httpx.AsyncClient`
        and its connection pool — only the per-request ``timeout`` and
        (optionally) the per-request retry budget are overridden. In this
        transport-sharing mode the clone does **not** own the underlying
        client; awaiting :meth:`close` on the clone is a no-op. Only the
        original is responsible for closing the transport.

        **Passing ``base_url`` creates an independent client; the
        transport is NOT shared.** Because the underlying
        :class:`httpx.AsyncClient` binds its ``base_url`` (and
        authority-bound timeouts, event hooks, and connection-pool keys)
        at construction time, swapping the base URL on a shared client
        would silently target the wrong host for any code path that
        relies on those bindings. To avoid that footgun, supplying
        ``base_url`` builds a fresh :class:`httpx.AsyncClient` for the
        clone and the clone owns it — you must ``await
        clone.close()`` (or use ``async with``) independently of the
        original.

        The auth provider, if any, is reused (not duplicated) so token
        state is shared across the original and the clone.

        Args:
            timeout: When set, overrides the per-request timeout. Smaller
                ``timeout`` values automatically build an independent
                client (with the smaller transport timeout); larger
                values reuse the parent's transport with a per-request
                ``httpx.Timeout(...)`` override.
            max_retries: When set, overrides the retry budget. ``0``
                disables retries on the clone via a per-request extension
                read by the retry transport.
            base_url: When set, the returned clone is fully independent
                (owns its own :class:`httpx.AsyncClient` and connection
                pool) and must be closed separately. The transport is
                NOT shared with the original.

        Returns:
            An :class:`AsyncHonuaAdminClient` — transport-sharing when
            the override timeout is greater than or equal to the
            parent's configured timeout, independently-owned when
            ``base_url`` is supplied or when ``timeout`` is smaller than
            the parent's configured timeout.
        """
        if self._init_base_url is None and base_url is None and self._base_url is None:
            raise ValueError(
                "with_options() requires base_url when the original client was "
                "constructed with a pre-built httpx.AsyncClient."
            )
        needs_independent_clone = base_url is not None or (
            timeout is not None and timeout < self._init_timeout
        )
        if needs_independent_clone:
            # Independent clone: build a fresh httpx.AsyncClient so the new
            # base_url is honored end-to-end (URL resolution, authority-bound
            # timeouts, event hooks, connection pool keys), or so a smaller
            # transport timeout is actually applied (the parent's bound
            # timeout floors per-request overrides on the shared client).
            # The clone owns the new client and must be closed independently
            # of the original.
            effective_timeout = (
                timeout
                if (timeout is not None and timeout < self._init_timeout)
                else self._init_timeout
            )
            # A caller-supplied transport is owned by the original client. Wrap
            # it so the independently-owned clone reuses the transport (custom
            # transport / smaller transport-level timeout) without closing the
            # shared connection pool the original still depends on. When no
            # transport was supplied, pass ``None`` so the clone builds its own.
            clone_transport = (
                AsyncNonClosingTransport(self._init_transport)
                if self._init_transport is not None
                else None
            )
            # Suppress the re-fired bearer_token deprecation on the internal
            # clone path; the caller acknowledged it at original construction.
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", DeprecationWarning)
                clone = self.__class__(
                    base_url if base_url is not None else self._init_base_url,
                    timeout=effective_timeout,
                    api_key=self._init_api_key,
                    bearer_token=self._init_bearer_token,
                    auth_provider=self._init_auth_provider,
                    follow_redirects=self._init_follow_redirects,
                    transport=clone_transport,
                    max_retries=self._init_max_retries,
                    allow_insecure_http=self._init_allow_insecure_http,
                )
            clone._options_timeout = (
                timeout if timeout is not None else self._options_timeout
            )
            clone._options_max_retries = (
                max_retries if max_retries is not None else self._options_max_retries
            )
            return clone

        # Shallow-copy ``self`` so future ``_init_*`` slots ride along
        # automatically; see :meth:`honua_sdk.HonuaClient.with_options`
        # for the full rationale.
        clone = copy.copy(self)
        clone._owns_client = False  # clone never closes the shared transport
        clone._options_timeout = (
            timeout if timeout is not None else self._options_timeout
        )
        clone._options_max_retries = (
            max_retries if max_retries is not None else self._options_max_retries
        )
        return clone

    def copy(
        self,
        *,
        timeout: float | None = None,
        max_retries: int | None = None,
        base_url: str | None = None,
    ) -> "AsyncHonuaAdminClient":
        """Alias for :meth:`with_options`.

        Provided for parity with the stripe-python convention. The
        semantics are identical to :meth:`with_options`; see that method
        for the full contract.
        """
        return self.with_options(
            timeout=timeout, max_retries=max_retries, base_url=base_url
        )

    @property
    def raw(self) -> "AsyncRawAdminClient":
        """Return a raw OpenAPI client bound to this admin client's transport."""
        from .raw._async_client import AsyncRawAdminClient

        return AsyncRawAdminClient(self)

    def _idempotency_headers(
        self,
        idempotency_key: str | None,
        extra: Mapping[str, str] | None = None,
    ) -> dict[str, str] | None:
        """Build the ``Idempotency-Key`` header dict, auto-generating if needed."""
        return build_idempotency_headers(
            idempotency_key,
            retry_methods=self._retry_methods,
            extra=extra,
        )

    # -- internal helpers ---------------------------------------------------

    async def _dispatch_request(
        self,
        request_kwargs: dict[str, Any],
        timeout: float | httpx.Timeout | None = None,
    ) -> httpx.Response:
        _endpoints.apply_request_overrides(
            request_kwargs, timeout, (self._options_timeout, self._options_max_retries)
        )
        try:
            response = await self._client.request(**request_kwargs)
        except httpx.HTTPError as exc:
            raise to_transport_error(exc) from exc
        if not 200 <= response.status_code < 300:
            raise to_http_error(response)
        return response

    async def _send_raw_request(
        self,
        method: str,
        path: str,
        options: Mapping[str, Any],
    ) -> httpx.Response:
        url = self._base_url.copy_with(raw_path=encode_request_path(join_base_path(self._base_url, path)))
        request_kwargs, merged_headers = _endpoints.build_raw_request_kwargs(method, url, options)
        if "files" in request_kwargs or "data" in request_kwargs:
            _endpoints.assert_no_multipart_content_type(self._client.headers, merged_headers)
        return await self._dispatch_request(request_kwargs, timeout=options.get("timeout"))

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        json_body: Any | None = None,
        files: Mapping[str, tuple[str, bytes, str]] | None = None,
        data: Mapping[str, str] | None = None,
        headers: dict[str, str] | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> httpx.Response:
        """Issue a single async admin-API request, applying per-call overrides."""
        url = self._base_url.copy_with(raw_path=encode_request_path(join_base_path(self._base_url, path)))
        merged_headers = merge_request_headers(headers, extra_headers, idempotency_key)
        request_kwargs: dict[str, Any] = {
            "method": method,
            "url": url,
            "params": params,
            "json": json_body,
            "headers": merged_headers,
        }
        if files is not None:
            _endpoints.assert_no_multipart_content_type(self._client.headers, merged_headers)
            request_kwargs["files"] = files
            request_kwargs["data"] = data
        return await self._dispatch_request(request_kwargs, timeout=timeout)

    async def _request_json(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        json_body: Any | None = None,
        headers: dict[str, str] | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> Any:
        """Issue a request and unwrap the ApiResponse envelope.

        The Honua admin API wraps every successful response in::

            {"success": true, "data": <payload>, "message": "...", "timestamp": "..."}

        This method returns the inner ``data`` value. Per-request options
        ``timeout``, ``extra_headers``, ``idempotency_key`` are forwarded to
        :meth:`_request`.
        """
        response = await self._request(
            method,
            path,
            params=params,
            json_body=json_body,
            headers=headers,
            timeout=timeout,
            extra_headers=extra_headers,
            idempotency_key=idempotency_key,
        )
        return _endpoints.unwrap_envelope(response)

    # File imports

    async def upload_file(
        self,
        file: bytes | BinaryIO,
        *,
        filename: str,
        table_name: str,
        content_type: str = "application/octet-stream",
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> ImportResult | BackgroundImportResponse:
        """Upload a geospatial file using multipart ``file`` and ``TableName``.

        ``file`` is bytes or a caller-owned binary stream. Streams are read
        from their current position to EOF once, without seeking or closing;
        the remaining content is buffered in memory before sending. Empty or
        exhausted input raises ``ValueError`` before any HTTP request.

        POST is not retried by default. If the caller opts POST into a retry
        transport, the buffered bytes are replayable on every attempt. Supply
        ``idempotency_key`` when using an external client with POST retries.
        Do not supply a multipart Content-Type header: httpx generates it,
        including the boundary. ``content_type`` applies to the file part.

        Returns a completed :class:`ImportResult` for HTTP 200, or a
        :class:`BackgroundImportResponse` for HTTP 202 when the server queues
        a large file. A completed result can have ``success=False``; inspect
        its error and validation fields. HTTP/transport errors follow the
        same ``HonuaHttpError`` / ``HonuaTransportError`` policy as other calls.
        """
        if not filename.strip():
            raise ValueError("filename must not be empty.")
        if not table_name.strip():
            raise ValueError("table_name must not be empty.")
        content = file if isinstance(file, bytes) else file.read()
        if not isinstance(content, bytes):
            raise TypeError("file must contain binary bytes.")
        if not content:
            raise ValueError("file is empty or the stream is exhausted.")
        response = await self._request(
            "POST",
            _endpoints.IMPORT_UPLOAD_PATH,
            files={"file": (filename, content, content_type)},
            data={"TableName": table_name},
            headers=self._idempotency_headers(idempotency_key, extra=extra_headers),
            timeout=timeout,
        )
        payload = _endpoints.unwrap_envelope(response)
        if response.status_code == 202:
            return BackgroundImportResponse.from_dict(payload)
        return ImportResult.from_dict(payload)

    # Folders

    async def list_folders(
        self,
        *,
        namespace: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> tuple[list[Folder], str | None]:
        """List catalog Folders with the snapshot ETag used by mutations."""
        return await self.folders.list(namespace=namespace, timeout=timeout, extra_headers=extra_headers)

    async def create_folder(
        self,
        name: str,
        *,
        if_match: str,
        title: str | None = None,
        namespace: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> tuple[Folder, str | None]:
        """Create a Folder against the supplied catalog snapshot ETag."""
        return await self.folders.create(
            name, if_match=if_match, title=title, namespace=namespace, timeout=timeout, extra_headers=extra_headers
        )

    async def update_folder(
        self,
        folder_id: str,
        *,
        if_match: str,
        name: str | None = None,
        title: str | EllipsisType | None = Ellipsis,
        namespace: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> tuple[Folder, str | None]:
        """Rename a Folder or update its title; None clears a supplied title."""
        return await self.folders.update(
            folder_id,
            if_match=if_match,
            name=name,
            title=title,
            namespace=namespace,
            timeout=timeout,
            extra_headers=extra_headers,
        )

    async def delete_folder(
        self,
        folder_id: str,
        *,
        if_match: str,
        namespace: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> str | None:
        """Delete an empty Folder and return the resulting catalog ETag."""
        return await self.folders.delete(
            folder_id, if_match=if_match, namespace=namespace, timeout=timeout, extra_headers=extra_headers
        )

    async def move_service(
        self,
        service_name: str,
        folder_id: str | None,
        *,
        if_match: str,
        namespace: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> str | None:
        """Move a logical Service to a Folder or to Root when folder_id is None."""
        return await self.folders.move_service(
            service_name,
            folder_id,
            if_match=if_match,
            namespace=namespace,
            timeout=timeout,
            extra_headers=extra_headers,
        )

    # Services

    async def list_services(
        self,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> list[ServiceSummary]:
        """Read every page of the admin service list."""
        return await self.services.list(timeout=timeout, extra_headers=extra_headers)

    async def list_services_page(
        self,
        query: ServiceListQuery | None = None,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> ServiceListPage:
        """Return one page of admin services and the count of every match."""
        return await self.services.list_page(query, timeout=timeout, extra_headers=extra_headers)

    async def get_service_settings(
        self,
        name: str,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> ServiceSettingsResponse:
        """Fetch the resolved settings for a single service."""
        return await self.services.get_settings(name, timeout=timeout, extra_headers=extra_headers)

    async def update_protocols(
        self,
        name: str,
        protocols: list[str],
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> ServiceSettingsResponse:
        """Replace the enabled-protocol list for a service."""
        return await self.services.update_protocols(
            name, protocols, timeout=timeout, extra_headers=extra_headers, idempotency_key=idempotency_key
        )

    async def update_access_policy(
        self,
        name: str,
        *,
        allow_anonymous: bool | None = None,
        allow_anonymous_write: bool | None = None,
        allowed_roles: list[str] | None = None,
        allowed_write_roles: list[str] | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> ServiceSettingsResponse:
        """PUT service access policy and return refreshed service settings."""
        return await self.services.update_access_policy(
            name,
            allow_anonymous=allow_anonymous,
            allow_anonymous_write=allow_anonymous_write,
            allowed_roles=allowed_roles,
            allowed_write_roles=allowed_write_roles,
            timeout=timeout,
            extra_headers=extra_headers,
            idempotency_key=idempotency_key,
        )

    async def update_mapserver_settings(
        self,
        name: str,
        *,
        max_image_width: int | None = None,
        max_image_height: int | None = None,
        default_image_width: int | None = None,
        default_image_height: int | None = None,
        default_dpi: int | None = None,
        default_format: str | None = None,
        default_transparent: bool | None = None,
        max_features_per_layer: int | None = None,
        extra_settings: Mapping[str, Any] | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> ServiceSettingsResponse:
        """Patch the MapServer-specific settings for a service."""
        return await self.services.update_mapserver_settings(
            name,
            max_image_width=max_image_width,
            max_image_height=max_image_height,
            default_image_width=default_image_width,
            default_image_height=default_image_height,
            default_dpi=default_dpi,
            default_format=default_format,
            default_transparent=default_transparent,
            max_features_per_layer=max_features_per_layer,
            extra_settings=extra_settings,
            timeout=timeout,
            extra_headers=extra_headers,
            idempotency_key=idempotency_key,
        )

    # Version & Capabilities

    async def get_version(
        self,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> AdminVersionResponse:
        """Return the server's reported admin API version.

        Returns:
            An :class:`AdminVersionResponse`.

        Per-request options (``timeout`` / ``extra_headers``) are forwarded
        to :meth:`_request`.

        Raises:
            HonuaHttpError: The server responded with a non-success status.
            HonuaTransportError: The request failed at the transport layer.
        """
        data = await self._request_json(
            "GET",
            "/api/v1/admin/version",
            timeout=timeout,
            extra_headers=extra_headers,
        )
        return AdminVersionResponse.from_dict(data)

    async def get_capabilities(
        self,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> AdminCapabilitiesResponse:
        """Return the server's advertised admin capabilities and compat block.

        Returns:
            An :class:`AdminCapabilitiesResponse`.

        Per-request options (``timeout`` / ``extra_headers``) are forwarded
        to :meth:`_request`.

        Raises:
            HonuaHttpError: The server responded with a non-success status.
            HonuaTransportError: The request failed at the transport layer.
        """
        data = await self._request_json(
            "GET",
            "/api/v1/admin/capabilities",
            timeout=timeout,
            extra_headers=extra_headers,
        )
        return AdminCapabilitiesResponse.from_dict(data)

    async def get_capability_flags(
        self,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> AdminCompatibilityFeatureFlags:
        """Return coarse feature flags from the admin compatibility contract.

        When the server does not expose a compatibility block (older
        deployments), the returned flags are all ``False``.

        Returns:
            An :class:`AdminCompatibilityFeatureFlags` describing which
            optional admin surfaces the server supports.

        Raises:
            HonuaHttpError: The underlying capabilities fetch failed
                with a non-success status.
            HonuaTransportError: The capabilities fetch failed at the
                transport layer.

        Per-request options (``timeout`` / ``extra_headers``) are forwarded
        to :meth:`get_capabilities`.
        """
        compatibility = (
            await self.get_capabilities(timeout=timeout, extra_headers=extra_headers)
        ).compatibility
        if compatibility is None:
            return AdminCompatibilityFeatureFlags(
                metadata_resources=False,
                manifest_export=False,
                manifest_apply=False,
                manifest_dry_run=False,
                manifest_prune=False,
            )
        return compatibility.features

    async def check_compatibility(
        self,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> AdminCompatibilityCheckResult:
        """Evaluate whether the connected server satisfies the admin SDK baseline.

        Returns:
            An :class:`AdminCompatibilityCheckResult` summarising whether
            the server's compatibility block meets
            :attr:`MINIMUM_SUPPORTED_SERVER_BASELINE`, along with any
            specific gaps.

        Raises:
            HonuaHttpError: The underlying capabilities fetch failed
                with a non-success status.
            HonuaTransportError: The capabilities fetch failed at the
                transport layer.

        Per-request options (``timeout`` / ``extra_headers``) are forwarded
        to :meth:`get_capabilities`.
        """
        capabilities = await self.get_capabilities(timeout=timeout, extra_headers=extra_headers)
        return evaluate_admin_compatibility(
            capabilities.compatibility,
            self.MINIMUM_SUPPORTED_SERVER_BASELINE,
        )

    # Migration Toolkit

    async def scan_migration_source(
        self,
        request: MigrationInventoryScanRequest,
        *,
        export_json: bool = False,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> MigrationSourceInventoryArtifact:
        """POST /api/v1/admin/import/scan"""
        params = {"export": "json"} if export_json else None
        data = await self._request_json(
            "POST",
            "/api/v1/admin/import/scan",
            params=params,
            json_body=request.to_dict(),
            headers=self._idempotency_headers(idempotency_key),
            timeout=timeout,
            extra_headers=extra_headers,
        )
        return MigrationSourceInventoryArtifact.from_dict(data)

    async def validate_toolbox_translation(
        self,
        manifest: ToolboxTranslationManifest,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> ToolboxTranslationReport:
        """POST /api/v1/admin/import/toolbox/translation/validate

        Validate an SDK-translated source toolbox manifest against the server's
        canonical geoprocessing process catalog, and return the
        server-authoritative per-tool classification.

        The server owns the round-trip proof: it never parses toolbox sources
        and never emulates the scripting API. The SDK proposes a mapping; the catalog
        decides whether that mapping is ``translated``,
        ``partially-translated``, or ``unsupported``, and returns the specific
        reasons a tool cannot be fully translated.

        A verdict derived from this call may be presented as *server-attested*.

        Args:
            manifest: The translated toolbox manifest to validate.

        Returns:
            The server's :class:`ToolboxTranslationReport`.

        Per-request options (``timeout`` / ``extra_headers`` /
        ``idempotency_key``) are forwarded to :meth:`_request`.

        Raises:
            HonuaHttpError: The server rejected the manifest (for example an
                unsupported ``sourceFormat``) or refused the credentials.
            HonuaTransportError: The request failed at the transport layer.
        """
        data = await self._request_json(
            "POST",
            "/api/v1/admin/import/toolbox/translation/validate",
            json_body=manifest.to_dict(),
            headers=self._idempotency_headers(idempotency_key),
            timeout=timeout,
            extra_headers=extra_headers,
        )
        return ToolboxTranslationReport.from_dict(data)

    # Connections

    async def list_connections(
        self,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> list[SecureConnectionSummary]:
        """List every secure datasource connection registered on the server."""
        return await self.connections.list(timeout=timeout, extra_headers=extra_headers)

    async def get_connection(
        self,
        id: str,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> SecureConnectionDetail:
        """Fetch detailed information for a single secure connection."""
        return await self.connections.get(id, timeout=timeout, extra_headers=extra_headers)

    async def create_connection(
        self,
        request: CreateSecureConnectionRequest,
        *,
        idempotency_key: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> SecureConnectionSummary:
        """Create a new secure datasource connection."""
        return await self.connections.create(
            request, idempotency_key=idempotency_key, timeout=timeout, extra_headers=extra_headers
        )

    async def test_draft_connection(
        self,
        request: CreateSecureConnectionRequest,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> ConnectionTestResult:
        """Verify a draft connection definition without persisting it."""
        return await self.connections.test_draft(
            request, timeout=timeout, extra_headers=extra_headers, idempotency_key=idempotency_key
        )

    async def update_connection(
        self,
        id: str,
        request: UpdateSecureConnectionRequest,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> SecureConnectionSummary:
        """Replace mutable fields on an existing secure connection."""
        return await self.connections.update(
            id, request, timeout=timeout, extra_headers=extra_headers, idempotency_key=idempotency_key
        )

    async def test_connection(
        self,
        id: str,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> ConnectionTestResult:
        """Re-run the server-side connection probe for a stored connection."""
        return await self.connections.test(
            id, timeout=timeout, extra_headers=extra_headers, idempotency_key=idempotency_key
        )

    async def delete_connection(
        self,
        id: str,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> None:
        """Delete a stored secure connection."""
        await self.connections.delete(id, timeout=timeout, extra_headers=extra_headers, idempotency_key=idempotency_key)

    async def validate_encryption(
        self,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> EncryptionValidationResult:
        """Verify that the server can decrypt every stored credential."""
        return await self.connections.validate_encryption(
            timeout=timeout, extra_headers=extra_headers, idempotency_key=idempotency_key
        )

    async def rotate_encryption_key(
        self,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> KeyRotationResult:
        """Rotate the server's connection-encryption key."""
        return await self.connections.rotate_encryption_key(
            timeout=timeout, extra_headers=extra_headers, idempotency_key=idempotency_key
        )

    # Layers

    async def list_layers(
        self,
        conn_id: str,
        service_name: str | None = None,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> list[PublishedLayerSummary]:
        """Read every page of layers published on a connection."""
        return await self.layers.list(conn_id, service_name=service_name, timeout=timeout, extra_headers=extra_headers)

    async def list_layers_page(
        self,
        conn_id: str,
        query: LayerListQuery | None = None,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> PublishedLayerPage:
        """Return one page of layers published on a connection."""
        return await self.layers.list_page(conn_id, query, timeout=timeout, extra_headers=extra_headers)

    async def publish_layer(
        self,
        conn_id: str,
        request: PublishLayerRequest,
        *,
        idempotency_key: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> PublishedLayerSummary:
        """Publish a new layer derived from a stored connection."""
        return await self.layers.publish(
            conn_id, request, idempotency_key=idempotency_key, timeout=timeout, extra_headers=extra_headers
        )

    async def set_layer_enabled(
        self,
        conn_id: str,
        layer_id: int,
        enabled: bool,
        service_name: str | None = None,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> PublishedLayerSummary:
        """Toggle whether a single published layer is enabled."""
        if enabled:
            return await self.layers.enable(
                conn_id,
                layer_id,
                service_name=service_name,
                timeout=timeout,
                extra_headers=extra_headers,
                idempotency_key=idempotency_key,
            )
        return await self.layers.disable(
            conn_id,
            layer_id,
            service_name=service_name,
            timeout=timeout,
            extra_headers=extra_headers,
            idempotency_key=idempotency_key,
        )

    async def set_service_layers_enabled(
        self,
        conn_id: str,
        enabled: bool,
        service_name: str | None = None,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> list[PublishedLayerSummary]:
        """Toggle every layer on a connection (optionally per service) in bulk."""
        if enabled:
            return await self.layers.enable_service(
                conn_id,
                service_name=service_name,
                timeout=timeout,
                extra_headers=extra_headers,
                idempotency_key=idempotency_key,
            )
        return await self.layers.disable_service(
            conn_id,
            service_name=service_name,
            timeout=timeout,
            extra_headers=extra_headers,
            idempotency_key=idempotency_key,
        )

    # Discovery

    async def discover_tables(
        self,
        conn_id: str,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> TableDiscoveryResponse:
        """Ask the server which tables are visible through a connection."""
        return await self.layers.discover_tables(conn_id, timeout=timeout, extra_headers=extra_headers)

    # Styles

    async def list_styles(
        self,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> OgcStylesList:
        """List the styles published over OGC API - Styles (``GET /ogc/styles``)."""
        return await self.styles.list(timeout=timeout, extra_headers=extra_headers)

    async def get_stylesheet(
        self,
        style_id: str,
        *,
        encoding: StyleEncoding = _DEFAULT_STYLE_ENCODING,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> OgcStylesheet:
        """Fetch a stylesheet by ``style_id`` (``GET /ogc/styles/{styleId}``)."""
        return await self.styles.get_stylesheet(
            style_id, encoding=encoding, timeout=timeout, extra_headers=extra_headers
        )

    async def get_style_metadata(
        self,
        style_id: str,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> OgcStyleMetadata:
        """Fetch style metadata (``GET /ogc/styles/{styleId}/metadata``)."""
        return await self.styles.get_metadata(style_id, timeout=timeout, extra_headers=extra_headers)

    async def update_style(
        self,
        style_id: str,
        style: Mapping[str, Any],
        *,
        strict: bool = False,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> None:
        """Replace an existing style's MapLibre stylesheet (``PUT /ogc/styles/{styleId}``)."""
        await self.styles.update(
            style_id,
            style,
            strict=strict,
            timeout=timeout,
            extra_headers=extra_headers,
            idempotency_key=idempotency_key,
        )

    async def get_layer_style(
        self,
        layer_id: int,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> LayerStyleResponse:
        """Fetch the stored renderer / style document for a layer."""
        return await self.styles.get_layer_style(layer_id, timeout=timeout, extra_headers=extra_headers)

    async def update_layer_style(
        self,
        layer_id: int,
        request: LayerStyleUpdateRequest,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> LayerStyleResponse:
        """Replace the stored renderer / style document for a layer."""
        return await self.styles.update_layer_style(
            layer_id, request, timeout=timeout, extra_headers=extra_headers, idempotency_key=idempotency_key
        )

    # Operation proposals

    async def list_proposals(
        self,
        *,
        status: str | None = None,
        kind: str | None = None,
        requested_by: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> list[OperationProposalSummary]:
        """List guardrail-routed operation proposals."""
        return await self.proposals.list(
            status=status, kind=kind, requested_by=requested_by, timeout=timeout, extra_headers=extra_headers
        )

    async def get_proposal(
        self,
        id: str,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> OperationProposalDetail:
        """Fetch one operation proposal with its plan and resolution state."""
        return await self.proposals.get(id, timeout=timeout, extra_headers=extra_headers)

    async def approve_proposal(
        self,
        id: str,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> OperationProposalDetail:
        """Approve an operation proposal and apply it through the gateway."""
        return await self.proposals.approve(
            id, timeout=timeout, extra_headers=extra_headers, idempotency_key=idempotency_key
        )

    async def reject_proposal(
        self,
        id: str,
        reason: str,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> OperationProposalDetail:
        """Reject an operation proposal with a required reason."""
        return await self.proposals.reject(
            id, reason, timeout=timeout, extra_headers=extra_headers, idempotency_key=idempotency_key
        )

    # Config

    async def get_config(
        self,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        """Return the server's effective admin configuration block.

        Returns:
            The server-side admin config as a plain ``dict``; an empty
            ``dict`` when the server returns a non-mapping payload.

        Per-request options (``timeout`` / ``extra_headers``) are forwarded
        to :meth:`_request`.

        Raises:
            HonuaHttpError: The server responded with a non-success status.
            HonuaTransportError: The request failed at the transport layer.
        """
        data = await self._request_json(
            "GET",
            "/api/v1/admin/config",
            timeout=timeout,
            extra_headers=extra_headers,
        )
        if isinstance(data, dict):
            return data
        return {}

    def job_diagnostics(self) -> "AsyncAdminJobDiagnostics":
        """Return an async control-plane job diagnostics reader for ``/api/v1/admin/jobs/{jobId}/diagnostics``."""
        from ._job_diagnostics import AsyncAdminJobDiagnostics

        return AsyncAdminJobDiagnostics(self)
