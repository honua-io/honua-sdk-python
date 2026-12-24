"""Cached bearer tokens that are renewed once for all the requests that need it."""

from __future__ import annotations

import logging
import time
from collections.abc import Mapping
from datetime import timedelta
from threading import RLock

import anyio

from ._auth_core import BearerToken, InMemoryTokenStore, TokenStore

_LOGGER = logging.getLogger("honua_sdk.auth")
_EARLY_RENEWAL_PAUSE_SECONDS = 5.0


class _TokenCache:
    """The stored token, and whether a request may use it."""

    def __init__(self, token_store: TokenStore | None, refresh_window: timedelta) -> None:
        self._store = token_store or InMemoryTokenStore()
        self._refresh_window = refresh_window
        self._next_early_renewal = 0.0

    def _fresh_token(self) -> BearerToken | None:
        """Return the stored token unless it is due for renewal."""
        token = self._store.get()
        if token is None or not token.expires_within(self._refresh_window):
            return token
        renewal_can_wait = self._still_valid(token) and time.monotonic() < self._next_early_renewal
        return token if renewal_can_wait else None

    def _token_to_replace(self, rejected: str | None) -> BearerToken | None:
        """Return the stored token if it is another one than the server *rejected*."""
        token = self._store.get()
        if rejected is None or token is None or token.authorization_value == rejected:
            return None
        return token if self._still_valid(token) else None

    def _token_after_failed_renewal(self) -> BearerToken | None:
        """Return the stored token while it is valid, and put off the next early renewal."""
        token = self._store.get()
        if token is None or not self._still_valid(token):
            return None
        self._next_early_renewal = time.monotonic() + _EARLY_RENEWAL_PAUSE_SECONDS
        _LOGGER.warning("Early token renewal failed; the current token stays in use.")
        _LOGGER.debug("Early token renewal failed.", exc_info=True)
        return token

    @staticmethod
    def _still_valid(token: BearerToken) -> bool:
        return not token.expires_within(timedelta(0))


class TokenCache(_TokenCache):
    """Thread-safe token cache. A subclass says how to renew the token."""

    def __init__(self, token_store: TokenStore | None, refresh_window: timedelta) -> None:
        super().__init__(token_store, refresh_window)
        self._lock = RLock()

    def auth_headers(self) -> Mapping[str, str]:
        return {"Authorization": self.get_token().authorization_value}

    def get_token(self) -> BearerToken:
        """Return the cached token, renewed if it is missing or about to expire.

        A token that is still valid stays in use while an early renewal fails.
        """
        with self._lock:
            token = self._fresh_token()
            if token is not None:
                return token
            try:
                return self._refresh_locked()
            except Exception:
                token = self._token_after_failed_renewal()
                if token is None:
                    raise
                return token

    def refresh(self) -> BearerToken:
        """Renew the token now and store the result."""
        with self._lock:
            return self._refresh_locked()

    def replace_rejected(self, authorization: str | None) -> BearerToken:
        """Renew the token that the server rejected, unless another request has done so already."""
        with self._lock:
            return self._token_to_replace(authorization) or self._refresh_locked()

    def _refresh_locked(self) -> BearerToken:
        raise NotImplementedError


class AsyncTokenCache(_TokenCache):
    """Token cache for the async clients. A subclass says how to renew the token."""

    def __init__(self, token_store: TokenStore | None, refresh_window: timedelta) -> None:
        super().__init__(token_store, refresh_window)
        self._lock = anyio.Lock()

    async def auth_headers_async(self) -> Mapping[str, str]:
        token = await self.get_token()
        return {"Authorization": token.authorization_value}

    async def get_token(self) -> BearerToken:
        """Return the cached token, renewed if it is missing or about to expire.

        A token that is still valid stays in use while an early renewal fails.
        """
        async with self._lock:
            token = self._fresh_token()
            if token is not None:
                return token
            try:
                return await self._refresh_locked()
            except Exception:
                token = self._token_after_failed_renewal()
                if token is None:
                    raise
                return token

    async def refresh(self) -> BearerToken:
        """Renew the token now and store the result."""
        async with self._lock:
            return await self._refresh_locked()

    async def replace_rejected(self, authorization: str | None) -> BearerToken:
        """Renew the token that the server rejected, unless another request has done so already."""
        async with self._lock:
            return self._token_to_replace(authorization) or await self._refresh_locked()

    async def _refresh_locked(self) -> BearerToken:
        raise NotImplementedError


__all__ = ["AsyncTokenCache", "TokenCache"]
