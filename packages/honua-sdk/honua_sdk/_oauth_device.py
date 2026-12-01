"""OAuth2 Device Authorization Grant (RFC 8628) auth providers."""

from __future__ import annotations

import math
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from threading import RLock
from typing import Any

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
    ensure_secure_oauth_endpoint,
    normalize_scopes,
    post_oauth_form,
    post_oauth_form_async,
    post_revocation_form,
    post_revocation_form_async,
    read_optional_str,
    validate_positive_finite,
    validate_refresh_window,
)

DEVICE_CODE_GRANT_TYPE = "urn:ietf:params:oauth:grant-type:device_code"
DEFAULT_DEVICE_POLL_INTERVAL_SECONDS = 5.0
RFC8628_SLOW_DOWN_INCREMENT_SECONDS = 5.0


@dataclass(frozen=True)
class DeviceAuthorization:
    """RFC 8628 §3.2 device authorization response with secret ``device_code`` redacted."""

    device_code: str = field(repr=False)
    user_code: str
    verification_uri: str
    expires_in: float
    interval: float
    expires_at: datetime
    verification_uri_complete: str | None = None


@dataclass(frozen=True)
class DeviceCodeConfig:
    """Configuration for RFC 8628 OAuth2 Device Authorization Grant providers."""

    device_authorization_endpoint: str
    token_endpoint: str
    client_id: str
    scopes: tuple[str, ...] = ()
    audience: str | None = None
    client_secret: str | None = field(default=None, repr=False)
    revocation_endpoint: str | None = None
    initial_refresh_token: str | None = field(default=None, repr=False)
    additional_parameters: Mapping[str, str] = field(default_factory=dict)
    refresh_window_seconds: float = DEFAULT_REFRESH_WINDOW_SECONDS
    timeout_seconds: float = DEFAULT_OAUTH_TIMEOUT_SECONDS
    min_poll_interval_seconds: float = DEFAULT_DEVICE_POLL_INTERVAL_SECONDS
    slow_down_increment_seconds: float = RFC8628_SLOW_DOWN_INCREMENT_SECONDS
    allow_insecure_http: bool = False

    def __post_init__(self) -> None:
        if not self.client_id or not self.client_id.strip():
            raise ValueError("client_id must be a non-empty string.")
        policy = self.insecure_http_policy
        ensure_secure_oauth_endpoint(
            self.device_authorization_endpoint,
            field_name="device_authorization_endpoint",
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
        validate_positive_finite(self.min_poll_interval_seconds, "min_poll_interval_seconds")
        validate_positive_finite(self.slow_down_increment_seconds, "slow_down_increment_seconds")
        object.__setattr__(self, "scopes", normalize_scopes(self.scopes))

    @property
    def insecure_http_policy(self) -> InsecureHttpPolicy:
        return "allow" if self.allow_insecure_http else "forbid"

    def build_device_authorization_request(self) -> OAuthEndpointRequest:
        form: dict[str, str] = {"client_id": self.client_id}
        if self.scopes:
            form["scope"] = " ".join(self.scopes)
        if self.audience:
            form["audience"] = self.audience
        for key, value in self.additional_parameters.items():
            if key and value:
                form[key] = value
        return self._make_request(self.device_authorization_endpoint, form)

    def build_device_token_request(self, device_code: str) -> OAuthEndpointRequest:
        form: dict[str, str] = {
            "grant_type": DEVICE_CODE_GRANT_TYPE,
            "device_code": device_code,
            "client_id": self.client_id,
        }
        if self.client_secret:
            form["client_secret"] = self.client_secret
        return self._make_request(self.token_endpoint, form)

    def build_refresh_request(self, refresh_token: str) -> OAuthEndpointRequest:
        form: dict[str, str] = {
            "grant_type": "refresh_token",
            "client_id": self.client_id,
            "refresh_token": refresh_token,
        }
        if self.client_secret:
            form["client_secret"] = self.client_secret
        if self.scopes:
            form["scope"] = " ".join(self.scopes)
        if self.audience:
            form["audience"] = self.audience
        return self._make_request(self.token_endpoint, form)

    def build_revocation_request(self, token: str) -> OAuthEndpointRequest | None:
        if not self.revocation_endpoint:
            return None
        form: dict[str, str] = {"token": token, "client_id": self.client_id}
        if self.client_secret:
            form["client_secret"] = self.client_secret
        return self._make_request(self.revocation_endpoint, form)

    def _make_request(self, endpoint: str, form: dict[str, str]) -> OAuthEndpointRequest:
        return OAuthEndpointRequest(
            endpoint=endpoint,
            form_fields=form,
            timeout_seconds=self.timeout_seconds,
            insecure_http_policy=self.insecure_http_policy,
        )


def _read_positive_number(payload: Mapping[str, Any], key: str, default: float | None = None) -> float | None:
    raw = payload.get(key)
    if raw is None or isinstance(raw, bool):
        return default
    if isinstance(raw, int | float):
        value = float(raw)
        return value if math.isfinite(value) and value > 0 else default
    return default


def parse_device_authorization(
    payload: Mapping[str, Any],
    *,
    min_interval: float = DEFAULT_DEVICE_POLL_INTERVAL_SECONDS,
    now: datetime | None = None,
) -> DeviceAuthorization:
    """Parse an RFC 8628 §3.2 device authorization response."""
    device_code = read_optional_str(payload, "device_code")
    user_code = read_optional_str(payload, "user_code")
    verification_uri = read_optional_str(payload, "verification_uri") or read_optional_str(
        payload, "verification_url"
    )
    expires_in = _read_positive_number(payload, "expires_in")
    if not device_code or not user_code or not verification_uri or expires_in is None:
        raise OAuthError(
            "invalid_response",
            "Device authorization response must include device_code, user_code, verification_uri, and expires_in.",
        )
    interval = max(min_interval, _read_positive_number(payload, "interval", min_interval) or min_interval)
    reference = now or datetime.now(UTC)
    return DeviceAuthorization(
        device_code=device_code,
        user_code=user_code,
        verification_uri=verification_uri,
        verification_uri_complete=read_optional_str(payload, "verification_uri_complete"),
        expires_in=expires_in,
        interval=interval,
        expires_at=reference + timedelta(seconds=expires_in),
    )


def _resolve_retry_wait(
    exc: OAuthError,
    current_interval: float,
    slow_down_increment: float,
) -> float:
    if exc.error_code == "authorization_pending":
        return current_interval
    if exc.error_code == "slow_down":
        return current_interval + slow_down_increment
    raise exc


def _remaining_or_expired(expires_at: datetime, now: datetime, cause: OAuthError | None = None) -> float:
    remaining = (expires_at - now).total_seconds()
    if remaining <= 0:
        err = OAuthError("expired_token", "Device authorization code expired before approval.")
        if cause is not None:
            raise err from cause
        raise err
    return remaining


class DeviceCodeAuthProvider(OAuthTokenCacheMixin):
    """Thread-safe OAuth2 Device Authorization Grant (RFC 8628) provider (sync)."""

    def __init__(
        self,
        config: DeviceCodeConfig,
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
            f"DeviceCodeAuthProvider(token_endpoint={self._config.token_endpoint!r}, "
            f"client_id={self._config.client_id!r})"
        )

    def start_device_authorization(self) -> DeviceAuthorization:
        """Request a device code and user verification URI (RFC 8628 §3.1)."""
        payload = post_oauth_form(self._config.build_device_authorization_request(), client=self._client)
        return parse_device_authorization(payload, min_interval=self._config.min_poll_interval_seconds)

    def poll_for_token(
        self,
        authorization: DeviceAuthorization,
        *,
        sleep: Callable[[float], None] | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> BearerToken:
        """Poll the token endpoint per RFC 8628 §3.4-3.5 until authorized or expired."""
        sleeper = sleep or time.sleep
        now_fn = clock or (lambda: datetime.now(UTC))
        interval = max(self._config.min_poll_interval_seconds, authorization.interval)
        request = self._config.build_device_token_request(authorization.device_code)
        while True:
            _remaining_or_expired(authorization.expires_at, now_fn())
            try:
                payload = post_oauth_form(request, client=self._client)
            except OAuthError as exc:
                interval = _resolve_retry_wait(exc, interval, self._config.slow_down_increment_seconds)
                remaining = _remaining_or_expired(authorization.expires_at, now_fn(), exc)
                sleeper(min(interval, remaining))
                continue
            with self._lock:
                return self._store_token_payload(payload)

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
            token = self._token_for_revocation()
            if token is not None:
                revocation = self._config.build_revocation_request(token)
                if revocation is not None:
                    post_revocation_form(revocation, client=self._client)
            self._refresh_token = None
            self._store.clear()

    def _refresh_locked(self) -> BearerToken:
        if not self._refresh_token:
            raise OAuthError(
                "interaction_required",
                "No refresh token available; run device authorization to obtain a token.",
            )
        request = self._config.build_refresh_request(self._refresh_token)
        return self._store_token_payload(post_oauth_form(request, client=self._client))


class AsyncDeviceCodeAuthProvider(OAuthTokenCacheMixin):
    """Async OAuth2 Device Authorization Grant (RFC 8628) provider with ``anyio.Lock``."""

    def __init__(
        self,
        config: DeviceCodeConfig,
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
            f"AsyncDeviceCodeAuthProvider(token_endpoint={self._config.token_endpoint!r}, "
            f"client_id={self._config.client_id!r})"
        )

    async def start_device_authorization(self) -> DeviceAuthorization:
        """Request a device code and user verification URI (RFC 8628 §3.1)."""
        payload = await post_oauth_form_async(
            self._config.build_device_authorization_request(),
            client=self._client,
        )
        return parse_device_authorization(payload, min_interval=self._config.min_poll_interval_seconds)

    async def poll_for_token(
        self,
        authorization: DeviceAuthorization,
        *,
        sleep: Callable[[float], Awaitable[None]] | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> BearerToken:
        """Poll the token endpoint per RFC 8628 §3.4-3.5 until authorized or expired."""
        sleeper = sleep or anyio.sleep
        now_fn = clock or (lambda: datetime.now(UTC))
        interval = max(self._config.min_poll_interval_seconds, authorization.interval)
        request = self._config.build_device_token_request(authorization.device_code)
        while True:
            _remaining_or_expired(authorization.expires_at, now_fn())
            try:
                payload = await post_oauth_form_async(request, client=self._client)
            except OAuthError as exc:
                interval = _resolve_retry_wait(exc, interval, self._config.slow_down_increment_seconds)
                remaining = _remaining_or_expired(authorization.expires_at, now_fn(), exc)
                await sleeper(min(interval, remaining))
                continue
            async with self._lock:
                return self._store_token_payload(payload)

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
            token = self._token_for_revocation()
            if token is not None:
                revocation = self._config.build_revocation_request(token)
                if revocation is not None:
                    await post_revocation_form_async(revocation, client=self._client)
            self._refresh_token = None
            self._store.clear()

    async def _refresh_locked(self) -> BearerToken:
        if not self._refresh_token:
            raise OAuthError(
                "interaction_required",
                "No refresh token available; run device authorization to obtain a token.",
            )
        request = self._config.build_refresh_request(self._refresh_token)
        payload = await post_oauth_form_async(request, client=self._client)
        return self._store_token_payload(payload)
