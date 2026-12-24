"""The transport of an HTTP client whose caller supplied neither ``client=`` nor ``transport=``."""

from __future__ import annotations

import httpx

from ._http import _is_loopback_host

__all__ = ["AsyncDefaultTransport", "DefaultTransport"]


class DefaultTransport(httpx.BaseTransport):
    """Sends each request directly or through a proxy, as the environment says.

    ``httpx`` reads ``HTTP_PROXY``, ``HTTPS_PROXY``, ``ALL_PROXY`` and ``NO_PROXY``
    only for a client that has no transport of its own, so this transport asks
    such a client for the route of each request. The variables are read once,
    when the transport is created.

    A request to ``localhost`` or a loopback address never uses a proxy.
    Credentials are allowed over plain HTTP to those hosts because the request
    does not leave the machine.
    """

    def __init__(self) -> None:
        self._routes = httpx.Client()

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        if _is_loopback_host(request.url.host):
            return self._routes._transport.handle_request(request)
        return self._routes._transport_for_url(request.url).handle_request(request)

    def close(self) -> None:
        self._routes.close()


class AsyncDefaultTransport(httpx.AsyncBaseTransport):
    """Asynchronous form of :class:`DefaultTransport`."""

    def __init__(self) -> None:
        self._routes = httpx.AsyncClient()

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if _is_loopback_host(request.url.host):
            return await self._routes._transport.handle_async_request(request)
        return await self._routes._transport_for_url(request.url).handle_async_request(request)

    async def aclose(self) -> None:
        await self._routes.aclose()
