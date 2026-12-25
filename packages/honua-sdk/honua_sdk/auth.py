"""Authentication helpers and OAuth2 / OIDC providers for Honua SDK credentials."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from datetime import timedelta
from typing import Any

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
from ._custom_credential_headers import (
    mark_credential_header,
    marked_credential_headers,
    unmark_credential_header,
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
    StateCheck,
)
from ._token_cache import AsyncTokenCache, TokenCache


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


class RefreshableBearerTokenProvider(TokenCache):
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
        super().__init__(token_store, timedelta(seconds=window_seconds))
        if initial_token is not None:
            self._store.set(_coerce_token(initial_token))
        self._refresh = refresh
        self._revoke = revoke

    def revoke(self) -> None:
        """Clear the cached token, also when the optional revocation hook raises."""
        with self._lock:
            try:
                token = self._store.get()
                if token is not None and self._revoke is not None:
                    self._revoke(token)
            finally:
                self._store.clear()

    def _refresh_locked(self) -> BearerToken:
        token = _coerce_token(self._refresh())
        self._store.set(token)
        return token


class AsyncRefreshableBearerTokenProvider(AsyncTokenCache):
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
        super().__init__(token_store, timedelta(seconds=window_seconds))
        if initial_token is not None:
            self._store.set(_coerce_token(initial_token))
        self._refresh = refresh
        self._revoke = revoke

    async def revoke(self) -> None:
        """Clear the cached token, also when the optional revocation hook raises."""
        async with self._lock:
            try:
                token = self._store.get()
                if token is not None and self._revoke is not None:
                    await self._revoke(token)
            finally:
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
    "StateCheck",
    "StaticAuthProvider",
    "TokenStore",
    "_coerce_token",
    "_parse_expires_at",
    "create_pkce_challenge",
    "mark_credential_header",
    "marked_credential_headers",
    "normalize_auth_headers",
    "unmark_credential_header",
]
