"""Authentication helpers and OAuth2 / OIDC providers for Honua SDK credentials."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from datetime import timedelta
from threading import RLock
from typing import Any

import anyio

from ._auth_core import (
    SENSITIVE_AUTH_HEADER_NAMES,
    AsyncAuthProvider,
    AuthProvider,
    BearerToken,
    InMemoryTokenStore,
    TokenStore,
    _coerce_token,
    _parse_expires_at,
    _validate_finite_seconds,
    normalize_auth_headers,
)
from ._oauth_client_credentials import (
    AsyncClientCredentialsAuthProvider,
    ClientCredentialsAuthProvider,
    ClientCredentialsConfig,
)
from ._oauth_common import (
    OAuthError,
    OAuthTokenResponse,
    PkceChallenge,
    create_pkce_challenge,
)
from ._oauth_device import (
    AsyncDeviceCodeAuthProvider,
    DeviceAuthorization,
    DeviceCodeAuthProvider,
    DeviceCodeConfig,
)
from ._oauth_discovery import (
    OidcDiscovery,
    OidcDiscoveryDocument,
    OidcDiscoveryOptions,
)
from ._oauth_pkce import (
    AsyncOAuth2PkceAuthProvider,
    OAuth2PkceAuthProvider,
    OAuth2PkceConfig,
    PkceAuthorizationRequest,
)


class StaticAuthProvider:
    """Static auth header provider for API-key or bearer-token compatibility."""

    def __init__(self, headers: Mapping[str, str]) -> None:
        self._headers = normalize_auth_headers(headers)

    def auth_headers(self) -> Mapping[str, str]:
        return dict(self._headers)


class CallableAuthProvider:
    """Auth provider backed by a callback returning auth headers per request."""

    def __init__(self, callback: Callable[[], Mapping[str, str]]) -> None:
        self._callback = callback

    def auth_headers(self) -> Mapping[str, str]:
        return normalize_auth_headers(self._callback())


class RefreshableBearerTokenProvider:
    """Refresh bearer tokens before they expire and expose Authorization headers."""

    def __init__(
        self,
        refresh: Callable[[], BearerToken | Mapping[str, Any] | str],
        *,
        initial_token: BearerToken | Mapping[str, Any] | str | None = None,
        token_store: TokenStore | None = None,
        refresh_window_seconds: int | float = 60,
        revoke: Callable[[BearerToken], None] | None = None,
    ) -> None:
        window_seconds = _validate_finite_seconds(refresh_window_seconds, "refresh_window_seconds")
        if window_seconds < 0:
            raise ValueError("refresh_window_seconds must be non-negative.")
        self._refresh = refresh
        self._store = token_store or InMemoryTokenStore(initial_token)
        if token_store is not None and initial_token is not None:
            token_store.set(_coerce_token(initial_token))
        self._refresh_window = timedelta(seconds=window_seconds)
        self._revoke = revoke
        self._lock = RLock()

    def auth_headers(self) -> Mapping[str, str]:
        token = self.get_token()
        return {"Authorization": token.authorization_value}

    def get_token(self) -> BearerToken:
        with self._lock:
            token = self._store.get()
            if token is None or token.expires_within(self._refresh_window):
                token = self._refresh_locked()
            return token

    def refresh(self) -> BearerToken:
        """Force a token refresh and store the result."""
        with self._lock:
            return self._refresh_locked()

    def revoke(self) -> None:
        """Call the optional revocation hook and clear the cached token."""
        with self._lock:
            token = self._store.get()
            if token is not None and self._revoke is not None:
                self._revoke(token)
            self._store.clear()

    def _refresh_locked(self) -> BearerToken:
        token = _coerce_token(self._refresh())
        self._store.set(token)
        return token


class AsyncRefreshableBearerTokenProvider:
    """Async counterpart of :class:`RefreshableBearerTokenProvider`.

    Awaits an async ``refresh`` callback so the async client can renew an
    expiring bearer token without blocking the event loop. The token cache is
    guarded by an :class:`anyio.Lock`, so concurrent requests that arrive
    while a refresh is in flight wait for the single refresh rather than each
    firing their own.
    """

    def __init__(
        self,
        refresh: Callable[[], Awaitable[BearerToken | Mapping[str, Any] | str]],
        *,
        initial_token: BearerToken | Mapping[str, Any] | str | None = None,
        token_store: TokenStore | None = None,
        refresh_window_seconds: int | float = 60,
        revoke: Callable[[BearerToken], Awaitable[None]] | None = None,
    ) -> None:
        window_seconds = _validate_finite_seconds(refresh_window_seconds, "refresh_window_seconds")
        if window_seconds < 0:
            raise ValueError("refresh_window_seconds must be non-negative.")
        self._refresh = refresh
        self._store = token_store or InMemoryTokenStore(initial_token)
        if token_store is not None and initial_token is not None:
            token_store.set(_coerce_token(initial_token))
        self._refresh_window = timedelta(seconds=window_seconds)
        self._revoke = revoke
        self._lock = anyio.Lock()

    async def auth_headers_async(self) -> Mapping[str, str]:
        token = await self.get_token()
        return {"Authorization": token.authorization_value}

    async def get_token(self) -> BearerToken:
        async with self._lock:
            token = self._store.get()
            if token is None or token.expires_within(self._refresh_window):
                token = await self._refresh_locked()
            return token

    async def refresh(self) -> BearerToken:
        """Force a token refresh and store the result."""
        async with self._lock:
            return await self._refresh_locked()

    async def revoke(self) -> None:
        """Call the optional revocation hook and clear the cached token."""
        async with self._lock:
            token = self._store.get()
            if token is not None and self._revoke is not None:
                await self._revoke(token)
            self._store.clear()

    async def _refresh_locked(self) -> BearerToken:
        token = _coerce_token(await self._refresh())
        self._store.set(token)
        return token


__all__ = [
    "SENSITIVE_AUTH_HEADER_NAMES",
    "AsyncAuthProvider",
    "AsyncClientCredentialsAuthProvider",
    "AsyncDeviceCodeAuthProvider",
    "AsyncOAuth2PkceAuthProvider",
    "AsyncRefreshableBearerTokenProvider",
    "AuthProvider",
    "BearerToken",
    "CallableAuthProvider",
    "ClientCredentialsAuthProvider",
    "ClientCredentialsConfig",
    "DeviceAuthorization",
    "DeviceCodeAuthProvider",
    "DeviceCodeConfig",
    "InMemoryTokenStore",
    "OAuth2PkceAuthProvider",
    "OAuth2PkceConfig",
    "OAuthError",
    "OAuthTokenResponse",
    "OidcDiscovery",
    "OidcDiscoveryDocument",
    "OidcDiscoveryOptions",
    "PkceAuthorizationRequest",
    "PkceChallenge",
    "RefreshableBearerTokenProvider",
    "StaticAuthProvider",
    "TokenStore",
    "_coerce_token",
    "_parse_expires_at",
    "create_pkce_challenge",
    "normalize_auth_headers",
]
