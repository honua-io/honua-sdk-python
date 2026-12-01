"""Shared OAuth2 revocation/refresh request builders and refresh-token provider bases."""

from __future__ import annotations

from collections.abc import Mapping
from threading import RLock
from typing import Protocol

import anyio
import httpx

from ._auth_core import BearerToken, InMemoryTokenStore, TokenStore
from ._oauth_common import (
    InsecureHttpPolicy,
    OAuthEndpointRequest,
    OAuthError,
    parse_token_response,
    post_oauth_form,
    post_oauth_form_async,
    post_revocation_form,
    post_revocation_form_async,
    validate_refresh_window,
)


class OAuthRevocationConfig(Protocol):
    """Minimal config fields needed to build an RFC 7009 token revocation request."""

    @property
    def client_id(self) -> str: ...
    @property
    def client_secret(self) -> str | None: ...
    @property
    def revocation_endpoint(self) -> str | None: ...
    @property
    def timeout_seconds(self) -> float: ...
    @property
    def insecure_http_policy(self) -> InsecureHttpPolicy: ...


class OAuthRefreshConfig(OAuthRevocationConfig, Protocol):
    """Minimal config fields needed for refresh-token grant providers."""

    @property
    def token_endpoint(self) -> str: ...
    @property
    def scopes(self) -> tuple[str, ...]: ...
    @property
    def audience(self) -> str | None: ...
    @property
    def additional_parameters(self) -> Mapping[str, str]: ...
    @property
    def initial_refresh_token(self) -> str | None: ...
    @property
    def refresh_window_seconds(self) -> float: ...
    def build_refresh_request(self, refresh_token: str) -> OAuthEndpointRequest: ...
    def build_revocation_request(self, token: str) -> OAuthEndpointRequest | None: ...


def build_revocation_request(config: OAuthRevocationConfig, token: str) -> OAuthEndpointRequest | None:
    """Build an RFC 7009 revocation request when ``revocation_endpoint`` is configured."""
    if not config.revocation_endpoint:
        return None
    form: dict[str, str] = {"token": token, "client_id": config.client_id}
    if config.client_secret:
        form["client_secret"] = config.client_secret
    return OAuthEndpointRequest(
        endpoint=config.revocation_endpoint,
        form_fields=form,
        timeout_seconds=config.timeout_seconds,
        insecure_http_policy=config.insecure_http_policy,
    )


def build_refresh_token_request(
    config: OAuthRefreshConfig,
    refresh_token: str,
) -> OAuthEndpointRequest:
    """Build a ``grant_type=refresh_token`` token request from *config*."""
    form: dict[str, str] = {
        "grant_type": "refresh_token",
        "client_id": config.client_id,
        "refresh_token": refresh_token,
    }
    if config.client_secret:
        form["client_secret"] = config.client_secret
    if config.scopes:
        form["scope"] = " ".join(config.scopes)
    if config.audience:
        form["audience"] = config.audience
    for key, value in config.additional_parameters.items():
        if key and value:
            form[key] = value
    return OAuthEndpointRequest(
        endpoint=config.token_endpoint,
        form_fields=form,
        timeout_seconds=config.timeout_seconds,
        insecure_http_policy=config.insecure_http_policy,
    )


class _TokenStorageMixin:
    _store: TokenStore
    _refresh_token: str | None

    def _store_token_payload(self, payload: Mapping[str, object]) -> BearerToken:
        parsed = parse_token_response(payload)
        if parsed.refresh_token:
            self._refresh_token = parsed.refresh_token
        bearer = parsed.to_bearer_token()
        self._store.set(bearer)
        return bearer

    def _token_for_revocation(self) -> str | None:
        cached = self._store.get()
        return self._refresh_token or (cached.access_token if cached is not None else None)


class RefreshTokenProviderBase(_TokenStorageMixin):
    """Shared sync cache, refresh, and revocation lifecycle for refresh-token OAuth providers."""

    _interaction_hint: str = "Complete OAuth2 authorization to obtain a token."

    def __init__(
        self,
        config: OAuthRefreshConfig,
        *,
        token_store: TokenStore | None = None,
        client: httpx.Client | None = None,
    ) -> None:
        self._base_config = config
        self._store = token_store or InMemoryTokenStore()
        self._client = client
        self._refresh_window = validate_refresh_window(config.refresh_window_seconds)
        self._refresh_token: str | None = config.initial_refresh_token
        self._lock = RLock()

    def __repr__(self) -> str:
        return (
            f"{type(self).__name__}(token_endpoint={self._base_config.token_endpoint!r}, "
            f"client_id={self._base_config.client_id!r})"
        )

    def auth_headers(self) -> Mapping[str, str]:
        return {"Authorization": self.get_token().authorization_value}

    def get_token(self) -> BearerToken:
        with self._lock:
            token = self._store.get()
            if token is not None and not token.expires_within(self._refresh_window):
                return token
            return self._refresh_locked()

    def refresh(self) -> BearerToken:
        """Refresh the access token using the stored refresh token."""
        with self._lock:
            return self._refresh_locked()

    def revoke(self) -> None:
        """Revoke stored tokens when a revocation endpoint is configured and clear cache."""
        with self._lock:
            token_to_revoke = self._token_for_revocation()
            if token_to_revoke is not None:
                revocation = self._base_config.build_revocation_request(token_to_revoke)
                if revocation is not None:
                    post_revocation_form(revocation, client=self._client)
            self._refresh_token = None
            self._store.clear()

    def _refresh_locked(self) -> BearerToken:
        if not self._refresh_token:
            raise OAuthError("interaction_required", self._interaction_hint)
        request = self._base_config.build_refresh_request(self._refresh_token)
        return self._store_token_payload(post_oauth_form(request, client=self._client))


class AsyncRefreshTokenProviderBase(_TokenStorageMixin):
    """Shared async cache, refresh, and revocation lifecycle with ``anyio.Lock``."""

    _interaction_hint: str = "Complete OAuth2 authorization to obtain a token."

    def __init__(
        self,
        config: OAuthRefreshConfig,
        *,
        token_store: TokenStore | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._base_config = config
        self._store = token_store or InMemoryTokenStore()
        self._client = client
        self._refresh_window = validate_refresh_window(config.refresh_window_seconds)
        self._refresh_token: str | None = config.initial_refresh_token
        self._lock = anyio.Lock()

    def __repr__(self) -> str:
        return (
            f"{type(self).__name__}(token_endpoint={self._base_config.token_endpoint!r}, "
            f"client_id={self._base_config.client_id!r})"
        )

    async def auth_headers_async(self) -> Mapping[str, str]:
        token = await self.get_token()
        return {"Authorization": token.authorization_value}

    async def get_token(self) -> BearerToken:
        async with self._lock:
            token = self._store.get()
            if token is not None and not token.expires_within(self._refresh_window):
                return token
            return await self._refresh_locked()

    async def refresh(self) -> BearerToken:
        """Refresh the access token using the stored refresh token."""
        async with self._lock:
            return await self._refresh_locked()

    async def revoke(self) -> None:
        """Revoke stored tokens when a revocation endpoint is configured and clear cache."""
        async with self._lock:
            token_to_revoke = self._token_for_revocation()
            if token_to_revoke is not None:
                revocation = self._base_config.build_revocation_request(token_to_revoke)
                if revocation is not None:
                    await post_revocation_form_async(revocation, client=self._client)
            self._refresh_token = None
            self._store.clear()

    async def _refresh_locked(self) -> BearerToken:
        if not self._refresh_token:
            raise OAuthError("interaction_required", self._interaction_hint)
        request = self._base_config.build_refresh_request(self._refresh_token)
        payload = await post_oauth_form_async(request, client=self._client)
        return self._store_token_payload(payload)
