"""Proxy settings of a native gRPC channel."""

from __future__ import annotations

import os
from operator import itemgetter
from urllib.parse import urlsplit

import httpx
from httpx._utils import URLPattern, get_environment_proxies

from honua_sdk._grpc_address import grpc_addresses
from honua_sdk._http import _is_loopback_host
from honua_sdk.errors import HonuaTransportError

_ChannelArguments = tuple[tuple[str, str | int], ...]
_DIRECT: _ChannelArguments = (("grpc.enable_http_proxy", 0),)


def proxy_channel_options(target: str, *, plaintext: bool) -> _ChannelArguments:
    """Return the options that give a channel for *target* the proxy of the HTTP clients.

    gRPC itself reads only the lower-case variables, uses the proxy of one scheme for the
    other, and does not exempt loopback addresses. The variable ``grpc_proxy``, which only
    gRPC knows, stays in force.
    """
    try:
        addresses = grpc_addresses(target)
    except ValueError:
        return ()
    if all(_is_loopback_host(address.host) for address in addresses):
        return _DIRECT
    if os.environ.get("grpc_proxy"):  # noqa: SIM112 -- gRPC reads the lower-case name only
        return ()
    scheme = "http" if plaintext else "https"
    proxy = _environment_proxy(httpx.URL(f"{scheme}://{addresses[0].authority}"))
    return _DIRECT if proxy is None else (("grpc.http_proxy", proxy),)


def _with_port(proxy: str) -> str:
    """Return *proxy* with the port that the HTTP clients use for it. gRPC takes 443 for every proxy without one."""
    parts = urlsplit(proxy)
    if parts.scheme != "http" or parts.port is not None:
        return proxy
    return parts._replace(netloc=f"{parts.netloc.removesuffix(':')}:80").geturl()


def _environment_proxy(url: httpx.URL) -> str | None:
    """Return the proxy that ``httpx`` uses for *url*, or None for a direct connection."""
    try:
        routes = [
            (URLPattern(pattern), proxy and _with_port(proxy)) for pattern, proxy in get_environment_proxies().items()
        ]
    except (ValueError, httpx.InvalidURL) as exc:
        raise HonuaTransportError(f"A proxy variable of the environment cannot be used: {exc}") from exc
    return next((proxy for pattern, proxy in sorted(routes, key=itemgetter(0)) if pattern.matches(url)), None)
