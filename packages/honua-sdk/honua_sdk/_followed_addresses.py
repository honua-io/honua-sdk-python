"""Rules for the addresses of a request that follows its redirects itself."""

from __future__ import annotations

from dataclasses import dataclass, field

import httpx

from ._foreign_redirects import noted_credentials, refuse_repeated_credential
from ._http import ensure_secure_credential_transport, extract_trusted_authority


@dataclass
class FollowedAddresses:
    """The addresses that one request goes to, each with the credentials that it brings along."""

    allow_insecure_http: bool = False
    _credentials: dict[tuple[str, str, int | None], frozenset[str]] = field(default_factory=dict, repr=False)

    def check(self, address: str) -> None:
        """Check the next *address* before the request goes there.

        Raises:
            ValueError: The address holds a credential and is plain HTTP on a host that is not
                loopback, and the caller has not opted in.
            HonuaError: The address repeats a credential that belongs to another origin.
        """
        url = httpx.URL(address)
        origin = extract_trusted_authority(url)
        own = noted_credentials(url.params.multi_items())
        ensure_secure_credential_transport(
            url, has_credentials=bool(own), allow_insecure_http=self.allow_insecure_http
        )
        for other, credentials in self._credentials.items():
            if other != origin:
                refuse_repeated_credential(url, credentials)
        self.remember(url, own)

    def remember(self, address: httpx.URL | str, credentials: frozenset[str]) -> None:
        """Keep *credentials* at the origin of *address*."""
        origin = extract_trusted_authority(httpx.URL(address))
        self._credentials[origin] = self._credentials.get(origin, frozenset()) | credentials


__all__ = ["FollowedAddresses"]
