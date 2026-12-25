"""Synchronous HTTP client for Honua Portal ``/sharing/rest`` facade APIs."""
# AUTO-GENERATED from packages/honua-sdk/honua_sdk/async_portal.py by scripts/gen_sync.py — do not edit by hand.
# Edit the async source-of-truth and run `python scripts/gen_sync.py`.

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

import httpx

from . import _portal_models as _pm
from . import _portal_urls as _pu
from ._auth_refresh import build_auth_refresh_hook
from ._call_options import copy_call_options
from ._default_transport import ClientRoutes, DefaultTransport
from ._http import (
    HTTP_LIBRARY_ERRORS,
    apply_sensitive_auth_headers,
    build_sensitive_auth_headers,
    extract_trusted_authority,
    normalize_base_url,
    to_http_error,
    to_transport_error,
)
from ._masked_printing import print_without_credentials
from ._page_walk import PagePosition, PageReading, PageWindow
from ._page_walker import walk_pages
from ._responses import parse_json_response_body, with_rows
from ._retry import NonClosingTransport, RetryTransport
from ._retry_core import with_whole_body
from .client import HonuaClient
from .models import ServiceAddress

if TYPE_CHECKING:
    from .protocols import GeoServicesFeatureServerClient
    from .source import Source


@print_without_credentials
@dataclass(frozen=True)
class PortalFeatureService:
    """Authenticated GeoServices FeatureServer handle resolved from a Portal item."""

    item: _pm.PortalItem
    base_url: str
    service_id: str
    service_url: str
    service_address: ServiceAddress
    layer_id: "int | None"
    client: "HonuaClient"
    feature_server: "GeoServicesFeatureServerClient"

    def __enter__(self) -> "PortalFeatureService":
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

    def layer(self, layer_id: int | None = None) -> "Source":
        """Return a :class:`Source` for a layer carrying this service's Portal Bearer token."""
        resolved = layer_id if layer_id is not None else (self.layer_id if self.layer_id is not None else 0)
        return self.client.layer(self.service_address, resolved)

    def close(self) -> None:
        """Close the underlying data-plane client."""
        self.client.close()


class HonuaPortalClient(_pu._PortalClientBase):
    """Synchronous client for repointing workflows to a Honua ``/sharing/rest`` facade."""

    def __init__(
        self,
        portal_url: str,
        *,
        token: str | None = None,
        config: _pm.PortalClientConfig | None = None,
    ) -> None:
        cfg = self._init_portal_state(portal_url, token=token, config=config)
        self._parent_client: HonuaClient | None = None
        self._transport: httpx.BaseTransport | None = self._extract_transport(cfg.transport)
        if cfg.client is not None:
            if not isinstance(cfg.client, httpx.Client):
                raise TypeError("HonuaPortalClient requires an httpx.Client instance.")
            self._client = cfg.client
            return
        self._client = self._build_owned_client()

    @classmethod
    def _from_honua_client(cls, parent: HonuaClient, *, token: str | None = None) -> "HonuaPortalClient":
        instance = cls(str(parent._base_url), token=token, config=cls._parent_client_config(parent))
        instance._parent_client = parent
        copy_call_options(parent, instance)
        instance._transport = parent._init_transport
        return instance

    @staticmethod
    def _extract_transport(transport: object) -> httpx.BaseTransport | None:
        if transport is None:
            return None
        if not isinstance(transport, httpx.BaseTransport):
            raise TypeError("HonuaPortalClient requires an httpx.BaseTransport.")
        return transport

    def _build_owned_client(self) -> httpx.Client:
        trusted_authority = extract_trusted_authority(self._sharing_rest_base)
        auth_headers = build_sensitive_auth_headers(api_key=self._config.api_key, bearer_token=None)
        auth_provider = self._config.auth_provider

        def _request_hook(request: httpx.Request) -> None:
            apply_sensitive_auth_headers(
                request,
                trusted_authority=trusted_authority,
                auth_headers=auth_headers,
                auth_provider=auth_provider,
            )

        retry_transport = RetryTransport(
            self._transport or DefaultTransport(),
            max_retries=self._config.max_retries,
        )
        retry_transport.set_auth_refresh(build_auth_refresh_hook(trusted_authority, auth_provider))
        return httpx.Client(
            base_url=self._sharing_rest_base,
            timeout=self._config.timeout,
            follow_redirects=self._config.follow_redirects,
            transport=retry_transport,
            event_hooks={"request": [_request_hook]},
        )

    def __enter__(self) -> "HonuaPortalClient":
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

    def close(self) -> None:
        """Close the underlying HTTP client if owned by this instance."""
        if self._owns_client:
            self._client.close()

    def generate_token(
        self,
        username: str,
        password: str,
        *,
        options: _pm.PortalTokenOptions | None = None,
    ) -> _pm.PortalTokenCredential:
        """Exchange credentials for a Portal token via ``POST /sharing/rest/generateToken``."""
        req = self._prepare_token_request(username, password, options)
        return self._store_credential(self._request_json(req))

    def info(self, *, request: _pm.PortalRequestOptions | None = None) -> _pm.PortalInfo:
        """Fetch discovery metadata from ``GET /sharing/rest/info``."""
        req = _pu._PortalHttpRequest("GET", "/info", params={"f": "json"}, request=request, attach_token=False)
        return _pm.PortalInfo.from_dict(self._request_json(req))

    def portal_self(self, *, request: _pm.PortalRequestOptions | None = None) -> _pm.PortalSelf:
        """Fetch portal identity and caller block from ``GET /sharing/rest/portals/self``."""
        req = _pu._PortalHttpRequest("GET", "/portals/self", params={"f": "json"}, request=request)
        return _pm.PortalSelf.from_dict(self._request_json(req))

    def search(
        self,
        query: str | _pm.PortalSearchOptions | None = None,
        *,
        start: int = 1,
        num: int = 25,
    ) -> _pm.PortalSearchResult:
        """Fetch one page from ``GET /sharing/rest/search``."""
        req = self._prepare_search_request(query, start=start, num=num)
        return _pm.PortalSearchResult.from_dict(with_rows(self._request_json(req), "results"))

    def search_pages(
        self,
        query: str | _pm.PortalSearchOptions | None = None,
        *,
        page_size: int = 25,
    ) -> Iterator[_pm.PortalSearchResult]:
        """Yield pages from ``/sharing/rest/search`` following ``nextStart`` to the last item."""
        base_opts = self._prepare_search_base(query, page_size=page_size)

        def fetch(position: PagePosition) -> PageReading[_pm.PortalSearchResult]:
            start = position.offset + 1 if position.continuation is None else position.continuation.target
            return _pm.search_page_reading(self.search(replace(base_opts, start=start)))

        window = PageWindow(base_opts.num, start_offset=base_opts.start - 1, start_key=base_opts.start)
        yield from walk_pages(fetch, window)

    def search_all(
        self,
        query: str | _pm.PortalSearchOptions | None = None,
        *,
        page_size: int = 25,
    ) -> Iterator[_pm.PortalItem]:
        """Iterate every item across paged ``/sharing/rest/search`` responses."""
        for page in self.search_pages(query, page_size=page_size):
            yield from page.results

    def item(self, item_id: str, *, request: _pm.PortalRequestOptions | None = None) -> _pm.PortalItem:
        """Fetch a single item by id from ``GET /sharing/rest/content/items/{id}``."""
        return _pm.PortalItem.from_dict(self._request_json(self._prepare_item_request(item_id, request)))

    def item_data(self, item_id: str, *, request: _pm.PortalRequestOptions | None = None) -> dict[str, Any]:
        """Fetch an item's data document from ``GET /sharing/rest/content/items/{id}/data``."""
        return self._request_json(self._prepare_item_data_request(item_id, request))

    def open_feature_service(
        self,
        item_or_id: str | _pm.PortalItem,
        *,
        layer_id: int | None = None,
        request: _pm.PortalRequestOptions | None = None,
    ) -> PortalFeatureService:
        """Resolve a Feature Service item URL to a GeoServices client carrying the Portal token."""
        resolved_item = self.item(item_or_id, request=request) if isinstance(item_or_id, str) else item_or_id
        service_ref, effective_token = self._resolve_item_target(resolved_item, request)
        client = self._build_service_client(service_ref.base_url, effective_token)
        return PortalFeatureService(
            item=resolved_item,
            base_url=service_ref.base_url,
            service_id=service_ref.service_id,
            service_url=service_ref.service_url,
            service_address=service_ref.service_address,
            layer_id=layer_id if layer_id is not None else service_ref.layer_id,
            client=client,
            feature_server=client.feature_server(service_ref.service_address),
        )

    def _build_service_client(self, base_url: str, effective_token: str | None) -> HonuaClient:
        if effective_token is None and self._parent_client is not None:
            override = None if base_url.rstrip("/") == str(self._parent_client._base_url).rstrip("/") else base_url
            return self._parent_client.with_options(base_url=override)
        if effective_token is None and not self._owns_client:
            client = HonuaClient(
                str(self._client.base_url) or base_url,
                client=self._client,
                allow_insecure_http=self._config.allow_insecure_http,
            )
            client._base_url = httpx.URL(normalize_base_url(base_url))
            return client

        api_key, auth_provider = self._service_client_auth(effective_token)
        client = HonuaClient(
            base_url,
            timeout=self._config.timeout,
            api_key=api_key,
            auth_provider=auth_provider,
            follow_redirects=self._config.follow_redirects,
            transport=self._service_transport(),
            max_retries=self._config.max_retries,
            allow_insecure_http=self._config.allow_insecure_http,
        )
        if self._config.client is not None and self._parent_client is None:
            _pu.copy_supplied_client_defaults(self._client, client._client)
        return client

    def _service_transport(self) -> httpx.BaseTransport | None:
        if self._transport is not None:
            return NonClosingTransport(self._transport)
        uses_supplied_client = not self._owns_client and (
            self._parent_client is None or self._parent_client._uses_supplied_client
        )
        return ClientRoutes(self._client) if uses_supplied_client else None

    def _request_json(self, spec: _pu._PortalHttpRequest) -> dict[str, Any]:
        kwargs = self._build_request_kwargs(spec)
        try:
            response = self._client.request(**with_whole_body(kwargs))
        except HTTP_LIBRARY_ERRORS as exc:
            raise to_transport_error(exc) from exc
        if not response.is_success:
            raise to_http_error(response)
        return parse_json_response_body(response)


__all__ = [
    "HonuaPortalClient",
    "PortalFeatureService",
]
