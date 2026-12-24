"""Proxy settings of a native gRPC channel."""

from __future__ import annotations

from urllib.request import getproxies, proxy_bypass

from honua_sdk._grpc_address import grpc_addresses
from honua_sdk._http import _is_loopback_host

_DIRECT = (("grpc.enable_http_proxy", 0),)


def proxy_channel_options(target: str, *, plaintext: bool) -> tuple[tuple[str, str | int], ...]:
    """Return the options that give a channel for *target* the proxy of the HTTP clients.

    gRPC itself reads only the lower-case variables and also uses the proxy for loopback
    addresses. The variable ``grpc_proxy``, which only gRPC knows, stays in force.
    """
    try:
        addresses = grpc_addresses(target)
    except ValueError:
        return ()
    if all(_is_loopback_host(address.host) for address in addresses):
        return _DIRECT
    proxies = getproxies()
    if "grpc" in proxies:
        return ()
    if all(proxy_bypass(address.authority) for address in addresses):
        return _DIRECT
    proxy = proxies.get("http" if plaintext else "https") or proxies.get("all")
    if not proxy:
        return ()
    return (("grpc.http_proxy", proxy if "://" in proxy else f"http://{proxy}"),)
