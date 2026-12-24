"""The routes that requests take when the caller supplied no ``transport=``."""

from __future__ import annotations

import threading
from typing import Any, TypeVar

import httpx

from ._async_retry import AsyncNonClosingTransport, AsyncRetryTransport
from ._http import _is_loopback_host
from ._retry import NonClosingTransport, RetryTransport

__all__ = [
    "AsyncClientRoutes",
    "AsyncDefaultTransport",
    "AsyncRetryingClientRoutes",
    "ClientRoutes",
    "DefaultTransport",
    "RetryingClientRoutes",
    "anonymous_async_transport",
    "anonymous_transport",
]


_ClientT = TypeVar("_ClientT", httpx.Client, httpx.AsyncClient)


def _environment_client(client_type: type[_ClientT]) -> _ClientT:
    """Return a client that has read the proxy variables."""
    try:
        return client_type()
    except (ImportError, ValueError, httpx.InvalidURL) as exc:
        raise httpx.UnsupportedProtocol(f"A proxy variable of the environment cannot be used: {exc}") from exc


class DefaultTransport(httpx.BaseTransport):
    """Sends each request directly or through a proxy, as the environment says.

    ``httpx`` reads ``HTTP_PROXY``, ``HTTPS_PROXY``, ``ALL_PROXY`` and ``NO_PROXY``
    only for a client that has no transport of its own, so this transport asks
    such a client for the route of each request. The variables are read once,
    before the first request to a host that is not loopback.

    A request to ``localhost`` or a loopback address never uses a proxy.
    Credentials are allowed over plain HTTP to those hosts because the request
    does not leave the machine.
    """

    def __init__(self) -> None:
        self._direct = httpx.HTTPTransport()
        self._environment: httpx.Client | None = None
        self._lock = threading.Lock()

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        if _is_loopback_host(request.url.host):
            return self._direct.handle_request(request)
        return self._routes()._transport_for_url(request.url).handle_request(request)

    def close(self) -> None:
        self._direct.close()
        with self._lock:
            if self._environment is not None:
                self._environment.close()

    def _routes(self) -> httpx.Client:
        with self._lock:
            if self._environment is None:
                self._environment = _environment_client(httpx.Client)
            return self._environment


class AsyncDefaultTransport(httpx.AsyncBaseTransport):
    """Asynchronous form of :class:`DefaultTransport`."""

    def __init__(self) -> None:
        self._direct = httpx.AsyncHTTPTransport()
        self._environment: httpx.AsyncClient | None = None

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if _is_loopback_host(request.url.host):
            return await self._direct.handle_async_request(request)
        return await self._routes()._transport_for_url(request.url).handle_async_request(request)

    async def aclose(self) -> None:
        await self._direct.aclose()
        if self._environment is not None:
            await self._environment.aclose()

    def _routes(self) -> httpx.AsyncClient:
        if self._environment is None:
            self._environment = _environment_client(httpx.AsyncClient)
        return self._environment


class ClientRoutes(httpx.BaseTransport):
    """Sends requests over the connections of *client*, with its proxies and certificates.

    The headers, cookies, authentication, retries and event hooks of the client do not apply.
    Closing leaves the client open.
    """

    def __init__(self, client: httpx.Client) -> None:
        self._client = client

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        return self._route(request.url).handle_request(request)

    def _route(self, url: httpx.URL) -> httpx.BaseTransport:
        route = self._client._transport_for_url(url)
        return route._wrapped if isinstance(route, RetryTransport) else route


class RetryingClientRoutes(ClientRoutes):
    """:class:`ClientRoutes` with the retries of the client, but without its renewal of credentials."""

    def _route(self, url: httpx.URL) -> httpx.BaseTransport:
        route = self._client._transport_for_url(url)
        return route.without_auth_refresh() if isinstance(route, RetryTransport) else route


class AsyncClientRoutes(httpx.AsyncBaseTransport):
    """Asynchronous form of :class:`ClientRoutes`."""

    def __init__(self, client: httpx.AsyncClient) -> None:
        self._client = client

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        return await self._route(request.url).handle_async_request(request)

    def _route(self, url: httpx.URL) -> httpx.AsyncBaseTransport:
        route = self._client._transport_for_url(url)
        return route._wrapped if isinstance(route, AsyncRetryTransport) else route


class AsyncRetryingClientRoutes(AsyncClientRoutes):
    """Asynchronous form of :class:`RetryingClientRoutes`."""

    def _route(self, url: httpx.URL) -> httpx.AsyncBaseTransport:
        route = self._client._transport_for_url(url)
        return route.without_auth_refresh() if isinstance(route, AsyncRetryTransport) else route


def anonymous_transport(sdk_client: Any) -> httpx.BaseTransport:
    """Return the connections of *sdk_client* without its credentials and retries."""
    supplied = getattr(sdk_client, "_init_transport", None)
    if isinstance(supplied, httpx.BaseTransport):
        return NonClosingTransport(supplied)
    client = getattr(sdk_client, "_client", None)
    return ClientRoutes(client) if isinstance(client, httpx.Client) else DefaultTransport()


def anonymous_async_transport(sdk_client: Any) -> httpx.AsyncBaseTransport:
    """Asynchronous form of :func:`anonymous_transport`."""
    supplied = getattr(sdk_client, "_init_transport", None)
    if isinstance(supplied, httpx.AsyncBaseTransport):
        return AsyncNonClosingTransport(supplied)
    client = getattr(sdk_client, "_client", None)
    return AsyncClientRoutes(client) if isinstance(client, httpx.AsyncClient) else AsyncDefaultTransport()
