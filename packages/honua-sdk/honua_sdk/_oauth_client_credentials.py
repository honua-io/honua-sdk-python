"""OAuth2 / OIDC client-credentials auth providers (sync and async)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

import httpx

from ._auth_core import BearerToken, TokenStore
from ._masked_printing import print_without_credentials
from ._oauth_common import (
    DEFAULT_OAUTH_TIMEOUT_SECONDS,
    DEFAULT_REFRESH_WINDOW_SECONDS,
    InsecureHttpPolicy,
    OAuthEndpointRequest,
    ensure_secure_oauth_endpoint,
    normalize_scopes,
    parse_token_response,
    post_oauth_form,
    post_oauth_form_async,
    post_revocation_form,
    post_revocation_form_async,
    validate_positive_finite,
    validate_refresh_window,
)
from ._oauth_refresh_base import build_revocation_request
from ._token_cache import AsyncTokenCache, TokenCache


@print_without_credentials
@dataclass(frozen=True)
class ClientCredentialsConfig:
    """Configuration for OAuth2 ``client_credentials`` token acquisition."""

    token_endpoint: str
    client_id: str
    client_secret: str | None = field(default=None, repr=False)
    scopes: tuple[str, ...] = ()
    audience: str | None = None
    revocation_endpoint: str | None = None
    additional_parameters: Mapping[str, str] = field(default_factory=dict)
    refresh_window_seconds: float = DEFAULT_REFRESH_WINDOW_SECONDS
    timeout_seconds: float = DEFAULT_OAUTH_TIMEOUT_SECONDS
    allow_insecure_http: bool = False

    def __post_init__(self) -> None:
        if not self.client_id or not self.client_id.strip():
            raise ValueError("client_id must be a non-empty string.")
        policy = self.insecure_http_policy
        ensure_secure_oauth_endpoint(
            self.token_endpoint,
            field_name="token_endpoint",
            insecure_http_policy=policy,
        )
        if self.revocation_endpoint is not None:
            ensure_secure_oauth_endpoint(
                self.revocation_endpoint,
                field_name="revocation_endpoint",
                insecure_http_policy=policy,
            )
        validate_refresh_window(self.refresh_window_seconds)
        validate_positive_finite(self.timeout_seconds, "timeout_seconds")
        object.__setattr__(self, "scopes", normalize_scopes(self.scopes))

    @property
    def insecure_http_policy(self) -> InsecureHttpPolicy:
        return "allow" if self.allow_insecure_http else "forbid"

    def build_token_request(self) -> OAuthEndpointRequest:
        form: dict[str, str] = {
            "grant_type": "client_credentials",
            "client_id": self.client_id,
        }
        if self.client_secret:
            form["client_secret"] = self.client_secret
        if self.scopes:
            form["scope"] = " ".join(self.scopes)
        if self.audience:
            form["audience"] = self.audience
        for key, value in self.additional_parameters.items():
            if key and value:
                form[key] = value
        return OAuthEndpointRequest(
            endpoint=self.token_endpoint,
            form_fields=form,
            timeout_seconds=self.timeout_seconds,
            insecure_http_policy=self.insecure_http_policy,
        )

    def build_revocation_request(self, token: str) -> OAuthEndpointRequest | None:
        return build_revocation_request(self, token)


class ClientCredentialsAuthProvider(TokenCache):
    """Thread-safe OAuth2 client-credentials auth provider (sync)."""

    def __init__(
        self,
        config: ClientCredentialsConfig,
        *,
        token_store: TokenStore | None = None,
        client: httpx.Client | None = None,
    ) -> None:
        super().__init__(token_store, validate_refresh_window(config.refresh_window_seconds))
        self._config = config
        self._client = client

    def __repr__(self) -> str:
        return (
            f"ClientCredentialsAuthProvider(token_endpoint={self._config.token_endpoint!r}, "
            f"client_id={self._config.client_id!r})"
        )

    def revoke(self) -> None:
        """Clear the cached token, also when the revocation endpoint, if configured, reports a failure."""
        with self._lock:
            try:
                token = self._store.get()
                if token is not None:
                    revocation = self._config.build_revocation_request(token.access_token)
                    if revocation is not None:
                        post_revocation_form(revocation, client=self._client)
            finally:
                self._store.clear()

    def _refresh_locked(self) -> BearerToken:
        payload = post_oauth_form(self._config.build_token_request(), client=self._client)
        token = parse_token_response(payload).to_bearer_token()
        self._store.set(token)
        return token


class AsyncClientCredentialsAuthProvider(AsyncTokenCache):
    """Async OAuth2 client-credentials auth provider with single-flight ``anyio.Lock``."""

    def __init__(
        self,
        config: ClientCredentialsConfig,
        *,
        token_store: TokenStore | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        super().__init__(token_store, validate_refresh_window(config.refresh_window_seconds))
        self._config = config
        self._client = client

    def __repr__(self) -> str:
        return (
            f"AsyncClientCredentialsAuthProvider(token_endpoint={self._config.token_endpoint!r}, "
            f"client_id={self._config.client_id!r})"
        )

    async def revoke(self) -> None:
        """Clear the cached token, also when the revocation endpoint, if configured, reports a failure."""
        async with self._lock:
            try:
                token = self._store.get()
                if token is not None:
                    revocation = self._config.build_revocation_request(token.access_token)
                    if revocation is not None:
                        await post_revocation_form_async(revocation, client=self._client)
            finally:
                self._store.clear()

    async def _refresh_locked(self) -> BearerToken:
        payload = await post_oauth_form_async(self._config.build_token_request(), client=self._client)
        token = parse_token_response(payload).to_bearer_token()
        self._store.set(token)
        return token
