"""OAuth2 Device Authorization Grant (RFC 8628) auth providers."""

from __future__ import annotations

import math
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from typing import Any

import anyio
import httpx

from ._auth_core import BearerToken, TokenStore
from ._masked_printing import print_without_credentials
from ._oauth_common import (
    DEFAULT_OAUTH_TIMEOUT_SECONDS,
    DEFAULT_REFRESH_WINDOW_SECONDS,
    InsecureHttpPolicy,
    OAuthEndpointRequest,
    OAuthError,
    ensure_secure_oauth_endpoint,
    normalize_scopes,
    post_oauth_form,
    post_oauth_form_async,
    read_optional_str,
    validate_positive_finite,
    validate_refresh_window,
)
from ._oauth_refresh_base import (
    AsyncRefreshTokenProviderBase,
    RefreshTokenProviderBase,
    build_refresh_token_request,
    build_revocation_request,
)

DEVICE_CODE_GRANT_TYPE = "urn:ietf:params:oauth:grant-type:device_code"
DEFAULT_DEVICE_POLL_INTERVAL_SECONDS = 5.0
RFC8628_SLOW_DOWN_INCREMENT_SECONDS = 5.0

_SERVER_ERROR_MIN = 500


@print_without_credentials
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


@print_without_credentials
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
        return OAuthEndpointRequest(
            endpoint=self.device_authorization_endpoint,
            form_fields=form,
            timeout_seconds=self.timeout_seconds,
            insecure_http_policy=self.insecure_http_policy,
        )

    def build_device_token_request(self, device_code: str) -> OAuthEndpointRequest:
        form: dict[str, str] = {
            "grant_type": DEVICE_CODE_GRANT_TYPE,
            "device_code": device_code,
            "client_id": self.client_id,
        }
        if self.client_secret:
            form["client_secret"] = self.client_secret
        return OAuthEndpointRequest(
            endpoint=self.token_endpoint,
            form_fields=form,
            timeout_seconds=self.timeout_seconds,
            insecure_http_policy=self.insecure_http_policy,
        )

    def build_refresh_request(self, refresh_token: str) -> OAuthEndpointRequest:
        return build_refresh_token_request(self, refresh_token)

    def build_revocation_request(self, token: str) -> OAuthEndpointRequest | None:
        return build_revocation_request(self, token)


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
    try:
        expires_at = reference + timedelta(seconds=expires_in)
    except OverflowError as exc:
        raise OAuthError("invalid_response", "Device authorization expires_in is out of range.") from exc
    return DeviceAuthorization(
        device_code=device_code,
        user_code=user_code,
        verification_uri=verification_uri,
        verification_uri_complete=read_optional_str(payload, "verification_uri_complete"),
        expires_in=expires_in,
        interval=interval,
        expires_at=expires_at,
    )


def _resolve_retry_wait(
    exc: OAuthError,
    current_interval: float,
    slow_down_increment: float,
) -> float:
    if exc.error_code == "authorization_pending":
        return current_interval
    if exc.error_code == "slow_down" or _is_temporary(exc):
        return current_interval + slow_down_increment
    raise exc


def _is_temporary(exc: OAuthError) -> bool:
    status = exc.status_code or 0
    return exc.error_code == "transport_error" or status == HTTPStatus.TOO_MANY_REQUESTS or status >= _SERVER_ERROR_MIN


def _remaining_or_expired(expires_at: datetime, now: datetime, cause: OAuthError | None = None) -> float:
    remaining = (expires_at - now).total_seconds()
    if remaining <= 0:
        err = OAuthError("expired_token", "Device authorization code expired before approval.")
        if cause is not None:
            raise err from cause
        raise err
    return remaining


class DeviceCodeAuthProvider(RefreshTokenProviderBase):
    """Thread-safe OAuth2 Device Authorization Grant (RFC 8628) provider (sync)."""

    _interaction_hint = "No refresh token available; run device authorization to obtain a token."

    def __init__(
        self,
        config: DeviceCodeConfig,
        *,
        token_store: TokenStore | None = None,
        client: httpx.Client | None = None,
    ) -> None:
        super().__init__(config, token_store=token_store, client=client)
        self._config = config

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


class AsyncDeviceCodeAuthProvider(AsyncRefreshTokenProviderBase):
    """Async OAuth2 Device Authorization Grant (RFC 8628) provider with ``anyio.Lock``."""

    _interaction_hint = "No refresh token available; run device authorization to obtain a token."

    def __init__(
        self,
        config: DeviceCodeConfig,
        *,
        token_store: TokenStore | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        super().__init__(config, token_store=token_store, client=client)
        self._config = config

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
