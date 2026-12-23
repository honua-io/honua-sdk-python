"""The network addresses that a gRPC target names."""

from __future__ import annotations

import ipaddress
import re
from typing import NamedTuple

_DEFAULT_PORT = 443
_HIGHEST_PORT = 65535
_IPV6_VERSION = 6
_ADDRESS = re.compile(r"(?P<host>\[[0-9A-Fa-f:.]+(?:%[\w.%-]+)?\]|[\w.-]+)(?::(?P<port>\d{1,5}))?", re.ASCII)
#: Names that a gRPC channel reads as the scheme of a target, not as a host.
_SCHEMES = frozenset({"dns", "google-c2p", "ipv4", "ipv6", "unix", "unix-abstract", "vsock", "xds", "http", "https"})


class GrpcAddress(NamedTuple):
    """One host and port. ``resolver`` is the DNS server that a ``dns://server/host`` target names."""

    host: str
    port: int
    resolver: str = ""

    @property
    def authority(self) -> str:
        """The address as it stands in a URL."""
        return f"[{self.host}]:{self.port}" if ":" in self.host else f"{self.host}:{self.port}"


def grpc_addresses(target: str) -> tuple[GrpcAddress, ...]:
    """Return every address that a channel for *target* can connect to.

    Raises:
        ValueError: The target is not ``host``, ``host:port``, one of these after ``dns:`` or
            ``dns:///``, or a list of addresses after ``ipv4:`` or ``ipv6:``.
    """
    candidate = target.strip()
    if candidate.startswith("dns://"):
        resolver, _, name = candidate[len("dns://") :].partition("/")
        return (_address(name, target)._replace(resolver=resolver),)
    if candidate.startswith("dns:"):
        return (_address(candidate[len("dns:") :], target),)
    if candidate.startswith(("ipv4:", "ipv6:")):
        version = int(candidate[3])
        addresses = tuple(_address(part.strip(), target) for part in candidate[len("ipv4:") :].split(","))
        if any(_ip_version(address.host) != version for address in addresses):
            raise _not_an_address(target)
        return addresses
    if candidate.partition(":")[0].lower() in _SCHEMES:
        raise _not_an_address(target)
    return (_address(candidate, target),)


def grpc_target_for(host: str, port: int) -> str:
    """Return the target that opens *host*, also when a channel reads its name as a scheme."""
    if ":" in host:
        return f"[{host}]:{port}"
    return f"dns:///{host}:{port}" if host.lower() in _SCHEMES else f"{host}:{port}"


def _address(text: str, target: str) -> GrpcAddress:
    parts = _ADDRESS.fullmatch(text)
    port = int(parts["port"] or _DEFAULT_PORT) if parts else 0
    if parts is None or not 0 < port <= _HIGHEST_PORT or not parts["host"].strip("."):
        raise _not_an_address(target)
    return GrpcAddress(_canonical_host(parts["host"], target), port)


def _canonical_host(host: str, target: str) -> str:
    if host.startswith("["):
        if _ip_version(host[1:-1]) != _IPV6_VERSION:
            raise _not_an_address(target)
        return str(ipaddress.ip_address(host[1:-1]))
    return host.rstrip(".").lower()


def _ip_version(host: str) -> int | None:
    try:
        return ipaddress.ip_address(host).version
    except ValueError:
        return None


def _not_an_address(target: str) -> ValueError:
    return ValueError(f"gRPC target {target!r} is not a host with an optional port.")


__all__ = ["GrpcAddress", "grpc_addresses", "grpc_target_for"]
