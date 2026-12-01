"""OAuth2 / OIDC Authorization Code + PKCE (S256) auth providers."""

from __future__ import annotations

import hmac
import secrets
from collections.abc import Mapping
from dataclasses import dataclass, field
from threading import RLock
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

import anyio
import httpx

from ._auth_core import BearerToken, InMemoryTokenStore, TokenStore
from ._oauth_common import (
    DEFAULT_OAUTH_TIMEOUT_SECONDS,
    DEFAULT_REFRESH_WINDOW_SECONDS,
    InsecureHttpPolicy,
    OAuthEndpointRequest,
    OAuthError,
    OAuthTokenCacheMixin,
    create_pkce_challenge,
    ensure_secure_oauth_endpoint,
    normalize_scopes,
    post_oauth_form,
    post_oauth_form_async,
    post_revocation_form,
    post_revocation_form_async,
    validate_positive_finite,
    validate_refresh_window,
)


@dataclass(frozen=True)
class PkceAuthorizationRequest:
    """Authorization URL plus CSRF state and PKCE verifier for a pending login."""

    authorization_url: str = field(repr=False)
    state: str = field(repr=False)
    code_verifier: str = field(repr=False)
    code_challenge: str
    redirect_uri: str
    code_challenge_method: str = "S256"


@dataclass(frozen=True)
class OAuth2PkceConfig:
    """Configuration for OAuth2 Authorization Code + S256 PKCE providers."""

    authorization_endpoint: str
    token_endpoint: str
    client_id: str
    redirect_uri: str
    scopes: tuple[str, ...] = ()
    audience: str | None = None
    client_secret: str | None = field(default=None, repr=False)
    revocation_endpoint: str | None = None
    initial_refresh_token: str | None = field(default=None, repr=False)
    additional_parameters: Mapping[str, str] = field(default_factory=dict)
    refresh_window_seconds: float = DEFAULT_REFRESH_WINDOW_SECONDS
    timeout_seconds: float = DEFAULT_OAUTH_TIMEOUT_SECONDS
    allow_insecure_http: bool = False

    def __post_init__(self) -> None:
        if not self.client_id or not self.client_id.strip():
            raise ValueError("client_id must be a non-empty string.")
        if not self.redirect_uri or not self.redirect_uri.strip():
            raise ValueError("redirect_uri must be a non-empty string.")
        policy = self.insecure_http_policy
        ensure_secure_oauth_endpoint(
            self.authorization_endpoint,
            field_name="authorization_endpoint",
            insecure_http_policy=policy,
        )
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

    def build_authorization_request(
        self,
        *,
        state: str | None = None,
        extra_params: Mapping[str, str] | None = None,
    ) -> PkceAuthorizationRequest:
        """Create a fresh S256 PKCE + CSRF state authorization URL."""
        pkce = create_pkce_challenge()
        resolved_state = state or secrets.token_urlsafe(32)
        params: dict[str, str] = {
            "response_type": "code",
            "client_id": self.client_id,
            "redirect_uri": self.redirect_uri,
            "code_challenge": pkce.code_challenge,
            "code_challenge_method": pkce.code_challenge_method,
            "state": resolved_state,
        }
        if self.scopes:
            params["scope"] = " ".join(self.scopes)
        if self.audience:
            params["audience"] = self.audience
        for source in (self.additional_parameters, extra_params or {}):
            for key, value in source.items():
                if key and value:
                    params[key] = value
        parts = urlsplit(self.authorization_endpoint)
        existing = parse_qs(parts.query, keep_blank_values=True)
        merged: list[tuple[str, str]] = [
            (key, val) for key, values in existing.items() for val in values if key not in params
        ]
        merged.extend(params.items())
        auth_url = urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(merged), parts.fragment))
        return PkceAuthorizationRequest(
            authorization_url=auth_url,
            state=resolved_state,
            code_verifier=pkce.code_verifier,
            code_challenge=pkce.code_challenge,
            redirect_uri=self.redirect_uri,
        )

    def build_code_exchange_request(self, code: str, auth_request: PkceAuthorizationRequest) -> OAuthEndpointRequest:
        if not code or not code.strip():
            raise ValueError("Authorization code must be non-empty.")
        form: dict[str, str] = {
            "grant_type": "authorization_code",
            "client_id": self.client_id,
            "code": code.strip(),
            "redirect_uri": auth_request.redirect_uri,
            "code_verifier": auth_request.code_verifier,
        }
        self._apply_optional_fields(form)
        return OAuthEndpointRequest(
            endpoint=self.token_endpoint,
            form_fields=form,
            timeout_seconds=self.timeout_seconds,
            insecure_http_policy=self.insecure_http_policy,
        )

    def build_refresh_request(self, refresh_token: str) -> OAuthEndpointRequest:
        form: dict[str, str] = {
            "grant_type": "refresh_token",
            "client_id": self.client_id,
            "refresh_token": refresh_token,
        }
        self._apply_optional_fields(form)
        return OAuthEndpointRequest(
            endpoint=self.token_endpoint,
            form_fields=form,
            timeout_seconds=self.timeout_seconds,
            insecure_http_policy=self.insecure_http_policy,
        )

    def build_revocation_request(self, token: str) -> OAuthEndpointRequest | None:
        if not self.revocation_endpoint:
            return None
        form: dict[str, str] = {"token": token, "client_id": self.client_id}
        if self.client_secret:
            form["client_secret"] = self.client_secret
        return OAuthEndpointRequest(
            endpoint=self.revocation_endpoint,
            form_fields=form,
            timeout_seconds=self.timeout_seconds,
            insecure_http_policy=self.insecure_http_policy,
        )

    def _apply_optional_fields(self, form: dict[str, str]) -> None:
        if self.client_secret:
            form["client_secret"] = self.client_secret
        if self.scopes:
            form["scope"] = " ".join(self.scopes)
        if self.audience:
            form["audience"] = self.audience
        for key, value in self.additional_parameters.items():
            if key and value:
                form[key] = value


def extract_callback_code(callback_url: str, auth_request: PkceAuthorizationRequest) -> str:
    """Validate callback ``state`` (constant-time) and return the authorization ``code``."""
    query = parse_qs(urlsplit(callback_url).query, keep_blank_values=False)
    error_values = query.get("error")
    if error_values:
        desc_values = query.get("error_description")
        raise OAuthError(error_values[0], desc_values[0] if desc_values else None)
    state_values = query.get("state")
    if not state_values or not hmac.compare_digest(state_values[0], auth_request.state):
        raise OAuthError("state_mismatch", "OAuth2 callback state did not match the pending authorization request.")
    code_values = query.get("code")
    if not code_values or not code_values[0].strip():
        raise OAuthError("missing_code", "OAuth2 callback URL did not include an authorization code.")
    return code_values[0].strip()


class OAuth2PkceAuthProvider(OAuthTokenCacheMixin):
    """Thread-safe OAuth2 Authorization Code + S256 PKCE provider (sync)."""

    def __init__(
        self,
        config: OAuth2PkceConfig,
        *,
        token_store: TokenStore | None = None,
        client: httpx.Client | None = None,
    ) -> None:
        self._config = config
        self._store = token_store or InMemoryTokenStore()
        self._client = client
        self._refresh_window = validate_refresh_window(config.refresh_window_seconds)
        self._refresh_token: str | None = config.initial_refresh_token
        self._lock = RLock()

    def __repr__(self) -> str:
        return (
            f"OAuth2PkceAuthProvider(token_endpoint={self._config.token_endpoint!r}, "
            f"client_id={self._config.client_id!r})"
        )

    def build_authorization_request(
        self,
        *,
        state: str | None = None,
        extra_params: Mapping[str, str] | None = None,
    ) -> PkceAuthorizationRequest:
        return self._config.build_authorization_request(state=state, extra_params=extra_params)

    def exchange_code(
        self,
        code: str,
        auth_request: PkceAuthorizationRequest,
        *,
        received_state: str | None = None,
    ) -> BearerToken:
        """Exchange an authorization code and PKCE verifier for a bearer token."""
        if received_state is not None and not hmac.compare_digest(received_state, auth_request.state):
            raise OAuthError("state_mismatch", "OAuth2 state did not match the pending authorization request.")
        request = self._config.build_code_exchange_request(code, auth_request)
        with self._lock:
            return self._store_token_payload(post_oauth_form(request, client=self._client))

    def exchange_callback_url(self, callback_url: str, auth_request: PkceAuthorizationRequest) -> BearerToken:
        """Validate a redirect callback URL and exchange its authorization code."""
        code = extract_callback_code(callback_url, auth_request)
        return self.exchange_code(code, auth_request)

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
                revocation = self._config.build_revocation_request(token_to_revoke)
                if revocation is not None:
                    post_revocation_form(revocation, client=self._client)
            self._refresh_token = None
            self._store.clear()

    def _refresh_locked(self) -> BearerToken:
        if not self._refresh_token:
            raise OAuthError(
                "interaction_required",
                "No refresh token available; complete PKCE authorization to obtain a token.",
            )
        request = self._config.build_refresh_request(self._refresh_token)
        return self._store_token_payload(post_oauth_form(request, client=self._client))


class AsyncOAuth2PkceAuthProvider(OAuthTokenCacheMixin):
    """Async OAuth2 Authorization Code + S256 PKCE provider with ``anyio.Lock``."""

    def __init__(
        self,
        config: OAuth2PkceConfig,
        *,
        token_store: TokenStore | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._config = config
        self._store = token_store or InMemoryTokenStore()
        self._client = client
        self._refresh_window = validate_refresh_window(config.refresh_window_seconds)
        self._refresh_token: str | None = config.initial_refresh_token
        self._lock = anyio.Lock()

    def __repr__(self) -> str:
        return (
            f"AsyncOAuth2PkceAuthProvider(token_endpoint={self._config.token_endpoint!r}, "
            f"client_id={self._config.client_id!r})"
        )

    def build_authorization_request(
        self,
        *,
        state: str | None = None,
        extra_params: Mapping[str, str] | None = None,
    ) -> PkceAuthorizationRequest:
        return self._config.build_authorization_request(state=state, extra_params=extra_params)

    async def exchange_code(
        self,
        code: str,
        auth_request: PkceAuthorizationRequest,
        *,
        received_state: str | None = None,
    ) -> BearerToken:
        """Exchange an authorization code and PKCE verifier for a bearer token."""
        if received_state is not None and not hmac.compare_digest(received_state, auth_request.state):
            raise OAuthError("state_mismatch", "OAuth2 state did not match the pending authorization request.")
        request = self._config.build_code_exchange_request(code, auth_request)
        async with self._lock:
            payload = await post_oauth_form_async(request, client=self._client)
            return self._store_token_payload(payload)

    async def exchange_callback_url(self, callback_url: str, auth_request: PkceAuthorizationRequest) -> BearerToken:
        """Validate a redirect callback URL and exchange its authorization code."""
        code = extract_callback_code(callback_url, auth_request)
        return await self.exchange_code(code, auth_request)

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
                revocation = self._config.build_revocation_request(token_to_revoke)
                if revocation is not None:
                    await post_revocation_form_async(revocation, client=self._client)
            self._refresh_token = None
            self._store.clear()

    async def _refresh_locked(self) -> BearerToken:
        if not self._refresh_token:
            raise OAuthError(
                "interaction_required",
                "No refresh token available; complete PKCE authorization to obtain a token.",
            )
        request = self._config.build_refresh_request(self._refresh_token)
        payload = await post_oauth_form_async(request, client=self._client)
        return self._store_token_payload(payload)
