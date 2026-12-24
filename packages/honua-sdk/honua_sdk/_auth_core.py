"""Core auth protocols, bearer token model, in-memory store, and header normalization."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from threading import RLock
from typing import Any, Protocol, runtime_checkable

SENSITIVE_AUTH_HEADER_NAMES = frozenset({"authorization", "x-api-key"})


@runtime_checkable
class AuthProvider(Protocol):
    """Provider interface used by SDK clients to resolve auth headers per request."""

    def auth_headers(self) -> Mapping[str, str]:
        """Return sensitive auth headers for the next request."""


@runtime_checkable
class AsyncAuthProvider(Protocol):
    """Awaitable provider interface for non-blocking auth on the async client.

    The async client prefers this over the synchronous :class:`AuthProvider`
    when a provider exposes :meth:`auth_headers_async`, so a token refresh that
    performs network I/O can be awaited rather than blocking the event loop.
    A plain synchronous :class:`AuthProvider` passed to the async client is
    still honoured — its :meth:`~AuthProvider.auth_headers` is invoked in a
    worker thread so a blocking refresh does not stall the loop.
    """

    async def auth_headers_async(self) -> Mapping[str, str]:
        """Return sensitive auth headers for the next request."""


class TokenStore(Protocol):
    """Storage interface for bearer tokens.

    The SDK ships only an in-memory implementation. Applications that need
    persistence should adapt an OS keychain, cloud secret manager, or workload
    identity cache to this protocol.
    """

    def get(self) -> BearerToken | None:
        """Return the currently cached token, if any."""

    def set(self, token: BearerToken) -> None:
        """Store a refreshed token."""

    def clear(self) -> None:
        """Forget any cached token."""


@dataclass(frozen=True)
class BearerToken:
    """Bearer token with its expiry, and the refresh token that renews it if there is one.

    An issuer may return a new ``refresh_token`` with each renewal and refuse
    the one before it, so a :class:`TokenStore` that persists tokens must save both.
    """

    access_token: str = field(repr=False)
    expires_at: datetime | None = None
    token_type: str = "Bearer"  # noqa: S105 -- OAuth2 token_type label, not a secret
    refresh_token: str | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        if not self.access_token:
            raise ValueError("access_token must be non-empty.")
        if not self.token_type:
            raise ValueError("token_type must be non-empty.")
        if self.expires_at is not None:
            object.__setattr__(self, "expires_at", _normalize_datetime(self.expires_at))

    @classmethod
    def from_expires_in(
        cls,
        access_token: str,
        expires_in_seconds: int | float,
        *,
        token_type: str = "Bearer",  # noqa: S107 -- OAuth2 token_type label, not a secret
        now: datetime | None = None,
    ) -> BearerToken:
        seconds = _validate_finite_seconds(expires_in_seconds, "expires_in_seconds")
        base = now or datetime.now(UTC)
        return cls(
            access_token=access_token,
            expires_at=base + timedelta(seconds=seconds),
            token_type=token_type,
        )

    @property
    def authorization_value(self) -> str:
        return f"{self.token_type} {self.access_token}"

    def expires_within(
        self,
        window: timedelta,
        *,
        now: datetime | None = None,
    ) -> bool:
        if self.expires_at is None:
            return False
        reference = now or datetime.now(UTC)
        return self.expires_at <= reference + window


class InMemoryTokenStore:
    """Thread-safe in-memory token cache."""

    def __init__(self, token: BearerToken | Mapping[str, Any] | str | None = None) -> None:
        self._lock = RLock()
        self._token = _coerce_token(token) if token is not None else None

    def get(self) -> BearerToken | None:
        with self._lock:
            return self._token

    def set(self, token: BearerToken) -> None:
        with self._lock:
            self._token = token

    def clear(self) -> None:
        with self._lock:
            self._token = None


def normalize_auth_headers(headers: Mapping[str, str]) -> dict[str, str]:
    normalized: dict[str, str] = {}
    for name, value in headers.items():
        lower_name = name.lower()
        if lower_name not in SENSITIVE_AUTH_HEADER_NAMES:
            raise ValueError(f"Unsupported auth header {name!r}.")
        if not isinstance(value, str) or not value:
            raise ValueError(f"Auth header {name!r} must be a non-empty string.")
        canonical_name = "Authorization" if lower_name == "authorization" else "X-API-Key"
        normalized[canonical_name] = value
    return normalized


def _first_present(value: Mapping[str, Any], *keys: str) -> Any:
    """Return the value for the first key that is present and not ``None``."""
    for key in keys:
        candidate = value.get(key)
        if candidate is not None:
            return candidate
    return None


def _validate_finite_seconds(value: Any, field_name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError(f"{field_name} must be a finite number.")
    parsed = float(value)
    if not math.isfinite(parsed):
        raise ValueError(f"{field_name} must be a finite number.")
    return parsed


def _coerce_token(value: BearerToken | Mapping[str, Any] | str) -> BearerToken:
    if isinstance(value, BearerToken):
        return value
    if isinstance(value, str):
        return BearerToken(value)
    if not isinstance(value, Mapping):
        raise TypeError("Token refresh callbacks must return BearerToken, mapping, or string.")

    access_token = _first_present(value, "access_token", "accessToken", "token")
    if not isinstance(access_token, str):
        raise ValueError("Token mapping must include an access_token string.")

    token_type = value.get("token_type") or value.get("tokenType") or "Bearer"
    if not isinstance(token_type, str):
        raise ValueError("Token mapping token_type must be a string.")

    refresh_token = _first_present(value, "refresh_token", "refreshToken")
    if refresh_token is not None and not isinstance(refresh_token, str):
        raise ValueError("Token mapping refresh_token must be a string.")

    expires_at = _first_present(value, "expires_at", "expiresAt")
    if expires_at is None and value.get("expires_in") is not None:
        expires_in = _validate_finite_seconds(value["expires_in"], "Token mapping expires_in")
        token = BearerToken.from_expires_in(access_token, expires_in, token_type=token_type)
        return replace(token, refresh_token=refresh_token)

    return BearerToken(
        access_token=access_token,
        expires_at=_parse_expires_at(expires_at),
        token_type=token_type,
        refresh_token=refresh_token,
    )


def _parse_expires_at(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return _normalize_datetime(value)
    if not isinstance(value, bool) and isinstance(value, int | float):
        ts = _validate_finite_seconds(value, "expires_at")
        return datetime.fromtimestamp(ts, tz=UTC)
    if isinstance(value, str):
        normalized = value.replace("Z", "+00:00")
        try:
            parsed = datetime.fromisoformat(normalized)
        except ValueError:
            return None
        return _normalize_datetime(parsed)
    raise ValueError("expires_at must be a datetime, timestamp, ISO datetime string, or None.")


def _normalize_datetime(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)
