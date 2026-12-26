"""Shared OAuth2 primitives, endpoint validation, PKCE, and form-POST helpers."""

from __future__ import annotations

import base64
import hashlib
import math
import secrets
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import httpx

from ._auth_core import BearerToken
from ._default_transport import AsyncDefaultTransport, DefaultTransport
from ._http import (
    HTTP_LIBRARY_ERRORS,
    _has_control_character,
    _insecure_http_opted_in_by_env,
    _is_loopback_host,
)
from ._json_parse_errors import JSON_PARSE_ERRORS
from ._masked_printing import print_without_credentials
from ._redaction import redact_text
from .errors import HonuaError

MAX_OAUTH_RESPONSE_BYTES = 1024 * 1024
MAX_REFRESH_WINDOW_SECONDS = 3600.0
DEFAULT_OAUTH_TIMEOUT_SECONDS = 30.0
DEFAULT_REFRESH_WINDOW_SECONDS = 60.0
MIN_PKCE_VERIFIER_LENGTH = 43
MAX_PKCE_VERIFIER_LENGTH = 128
HTTP_OK_MIN = 200
HTTP_OK_MAX = 299

InsecureHttpPolicy = Literal["forbid", "allow"]


class OAuthError(HonuaError):
    """Structured OAuth2 / OIDC protocol or token-endpoint error.

    Never embeds client secrets, bearer tokens, refresh tokens, or device codes
    in its message or representation.
    """

    def __init__(
        self,
        error_code: str,
        description: str | None = None,
        *,
        status_code: int | None = None,
    ) -> None:
        self.error_code = error_code
        self.description = description
        self.status_code = status_code
        detail = f": {description}" if description else ""
        status = f" (HTTP {status_code})" if status_code is not None else ""
        super().__init__(f"OAuth2 error '{error_code}'{status}{detail}")


@dataclass(frozen=True)
class OAuthTokenResponse:
    """Parsed RFC 6749 token endpoint response with secret fields redacted from repr."""

    access_token: str = field(repr=False)
    token_type: str = "Bearer"  # noqa: S105 -- OAuth2 token_type label, not a secret
    expires_at: datetime | None = None
    refresh_token: str | None = field(default=None, repr=False)
    scopes: tuple[str, ...] = ()
    id_token: str | None = field(default=None, repr=False)

    def to_bearer_token(self) -> BearerToken:
        return BearerToken(
            access_token=self.access_token,
            expires_at=self.expires_at,
            token_type=self.token_type,
            refresh_token=self.refresh_token,
        )


@dataclass(frozen=True)
class PkceChallenge:
    """RFC 7636 S256 PKCE code verifier and challenge pair."""

    code_verifier: str = field(repr=False)
    code_challenge: str
    code_challenge_method: str = "S256"


@print_without_credentials
@dataclass(frozen=True)
class OAuthEndpointRequest:
    """Internal bundle describing a form POST to an OAuth2 endpoint."""

    endpoint: str
    form_fields: Mapping[str, str] = field(repr=False)
    timeout_seconds: float = DEFAULT_OAUTH_TIMEOUT_SECONDS
    insecure_http_policy: InsecureHttpPolicy = "forbid"


def create_pkce_challenge(verifier_length: int = 64) -> PkceChallenge:
    """Generate a cryptographically random RFC 7636 S256 PKCE verifier/challenge pair."""
    if isinstance(verifier_length, bool) or not (
        MIN_PKCE_VERIFIER_LENGTH <= verifier_length <= MAX_PKCE_VERIFIER_LENGTH
    ):
        raise ValueError(
            f"verifier_length must be between {MIN_PKCE_VERIFIER_LENGTH} and {MAX_PKCE_VERIFIER_LENGTH}."
        )
    verifier = secrets.token_urlsafe(verifier_length)[:verifier_length]
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return PkceChallenge(code_verifier=verifier, code_challenge=challenge)


def validate_refresh_window(seconds: float) -> timedelta:
    if isinstance(seconds, bool) or not isinstance(seconds, int | float) or not math.isfinite(seconds):
        raise ValueError("refresh_window_seconds must be a finite number.")
    parsed = float(seconds)
    if parsed < 0 or parsed > MAX_REFRESH_WINDOW_SECONDS:
        raise ValueError(f"refresh_window_seconds must be between 0 and {int(MAX_REFRESH_WINDOW_SECONDS)}.")
    return timedelta(seconds=parsed)


def validate_positive_finite(value: float, field_name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value) or value <= 0:
        raise ValueError(f"{field_name} must be a positive finite number.")
    return float(value)


def normalize_scopes(scopes: tuple[str, ...] | list[str]) -> tuple[str, ...]:
    seen: list[str] = []
    for raw in scopes:
        for part in raw.split():
            if part and part not in seen:
                seen.append(part)
    return tuple(seen)


def ensure_secure_oauth_endpoint(
    url: str,
    *,
    field_name: str = "endpoint",
    insecure_http_policy: InsecureHttpPolicy = "forbid",
) -> httpx.URL:
    """Validate an OAuth/OIDC endpoint URL and enforce HTTPS (loopback HTTP exempt)."""
    candidate = url.strip()
    if not candidate or _has_control_character(candidate):
        raise ValueError(f"OAuth {field_name} must be a non-empty URL without control characters.")
    parsed = httpx.URL(candidate)
    if not parsed.scheme or not parsed.host:
        raise ValueError(f"OAuth {field_name} must be an absolute URL.")
    if parsed.username or parsed.password:
        raise ValueError(f"OAuth {field_name} must not embed userinfo credentials.")
    scheme = parsed.scheme.lower()
    if scheme == "https":
        return parsed
    if scheme != "http":
        raise ValueError(f"OAuth {field_name} must use https:// (got {scheme!r}).")
    if _is_loopback_host(parsed.host) or insecure_http_policy == "allow" or _insecure_http_opted_in_by_env():
        return parsed
    raise ValueError(
        f"Refusing to use plain HTTP OAuth {field_name} on non-loopback host {parsed.host!r}. "
        "Use https:// (plain HTTP is allowed without opt-in only for localhost/loopback)."
    )


def read_optional_str(payload: Mapping[str, Any], key: str) -> str | None:
    value = payload.get(key)
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def decode_json_response(response: httpx.Response, context_label: str) -> Mapping[str, Any]:
    if len(response.content) > MAX_OAUTH_RESPONSE_BYTES:
        raise OAuthError("response_too_large", f"OAuth {context_label} response exceeded size limit.")
    try:
        parsed = response.json()
    except JSON_PARSE_ERRORS as exc:
        raise OAuthError(
            "invalid_response",
            f"OAuth {context_label} returned invalid JSON.",
            status_code=response.status_code,
        ) from exc
    if not isinstance(parsed, Mapping):
        raise OAuthError(
            "invalid_response",
            f"OAuth {context_label} response must be a JSON object.",
            status_code=response.status_code,
        )
    return parsed


def _try_parse_json(response: httpx.Response) -> Mapping[str, Any]:
    if len(response.content) > MAX_OAUTH_RESPONSE_BYTES:
        return {}
    try:
        data = response.json()
    except JSON_PARSE_ERRORS:
        return {}
    return data if isinstance(data, Mapping) else {}


def raise_for_oauth_error(response: httpx.Response, payload: Mapping[str, Any] | None = None) -> None:
    """Raise :class:`OAuthError` when *response* is non-2xx."""
    if HTTP_OK_MIN <= response.status_code <= HTTP_OK_MAX:
        return
    body = payload if payload is not None else _try_parse_json(response)
    error_code = read_optional_str(body, "error") or "token_request_failed"
    error_code = redact_text(error_code)
    description = read_optional_str(body, "error_description")
    if description:
        description = redact_text(description)
    raise OAuthError(error_code, description, status_code=response.status_code)


def parse_token_response(payload: Mapping[str, Any], *, now: datetime | None = None) -> OAuthTokenResponse:
    """Parse an RFC 6749 token endpoint JSON payload into :class:`OAuthTokenResponse`."""
    access_token = read_optional_str(payload, "access_token")
    if not access_token:
        raise OAuthError("invalid_response", "OAuth token endpoint response did not include an access_token.")
    token_type = read_optional_str(payload, "token_type") or "Bearer"
    expires_at = _parse_expires_in(payload.get("expires_in"), now=now)
    scope_raw = read_optional_str(payload, "scope")
    scopes = tuple(scope_raw.split()) if scope_raw else ()
    return OAuthTokenResponse(
        access_token=access_token,
        token_type=token_type,
        expires_at=expires_at,
        refresh_token=read_optional_str(payload, "refresh_token"),
        scopes=scopes,
        id_token=read_optional_str(payload, "id_token"),
    )


def _parse_expires_in(value: Any, *, now: datetime | None = None) -> datetime | None:
    if value is None or isinstance(value, bool):
        return None
    parsed: float | None = None
    if isinstance(value, int | float):
        parsed = float(value)
    elif isinstance(value, str):
        try:
            parsed = float(value.strip())
        except ValueError:
            parsed = None
    if parsed is None or not math.isfinite(parsed) or parsed < 0:
        return None
    reference = now or datetime.now(UTC)
    try:
        return reference + timedelta(seconds=parsed)
    except OverflowError:
        return None


def post_oauth_form(
    request: OAuthEndpointRequest,
    *,
    client: httpx.Client | None = None,
) -> Mapping[str, Any]:
    """POST ``application/x-www-form-urlencoded`` fields to an OAuth2 endpoint (sync)."""
    ensure_secure_oauth_endpoint(
        request.endpoint,
        field_name="token_endpoint",
        insecure_http_policy=request.insecure_http_policy,
    )
    headers = {"Accept": "application/json"}
    try:
        if client is not None:
            response = client.post(request.endpoint, data=request.form_fields, headers=headers, follow_redirects=False)
        else:
            with httpx.Client(
                transport=DefaultTransport(), timeout=request.timeout_seconds, follow_redirects=False
            ) as owned:
                response = owned.post(request.endpoint, data=request.form_fields, headers=headers)
    except HTTP_LIBRARY_ERRORS as exc:
        raise OAuthError("transport_error", redact_text(str(exc))) from exc
    payload = _try_parse_json(response)
    raise_for_oauth_error(response, payload)
    return payload or decode_json_response(response, "token endpoint")


async def post_oauth_form_async(
    request: OAuthEndpointRequest,
    *,
    client: httpx.AsyncClient | None = None,
) -> Mapping[str, Any]:
    """POST ``application/x-www-form-urlencoded`` fields to an OAuth2 endpoint (async)."""
    ensure_secure_oauth_endpoint(
        request.endpoint,
        field_name="token_endpoint",
        insecure_http_policy=request.insecure_http_policy,
    )
    headers = {"Accept": "application/json"}
    try:
        if client is not None:
            response = await client.post(
                request.endpoint, data=request.form_fields, headers=headers, follow_redirects=False
            )
        else:
            async with httpx.AsyncClient(
                transport=AsyncDefaultTransport(), timeout=request.timeout_seconds, follow_redirects=False
            ) as owned:
                response = await owned.post(request.endpoint, data=request.form_fields, headers=headers)
    except HTTP_LIBRARY_ERRORS as exc:
        raise OAuthError("transport_error", redact_text(str(exc))) from exc
    payload = _try_parse_json(response)
    raise_for_oauth_error(response, payload)
    return payload or decode_json_response(response, "token endpoint")


def post_revocation_form(
    request: OAuthEndpointRequest,
    *,
    client: httpx.Client | None = None,
) -> None:
    """POST an RFC 7009 token revocation request (sync)."""
    ensure_secure_oauth_endpoint(
        request.endpoint,
        field_name="revocation_endpoint",
        insecure_http_policy=request.insecure_http_policy,
    )
    try:
        if client is not None:
            response = client.post(request.endpoint, data=request.form_fields, follow_redirects=False)
        else:
            with httpx.Client(
                transport=DefaultTransport(), timeout=request.timeout_seconds, follow_redirects=False
            ) as owned:
                response = owned.post(request.endpoint, data=request.form_fields)
    except HTTP_LIBRARY_ERRORS as exc:
        raise OAuthError("transport_error", redact_text(str(exc))) from exc
    raise_for_oauth_error(response)


async def post_revocation_form_async(
    request: OAuthEndpointRequest,
    *,
    client: httpx.AsyncClient | None = None,
) -> None:
    """POST an RFC 7009 token revocation request (async)."""
    ensure_secure_oauth_endpoint(
        request.endpoint,
        field_name="revocation_endpoint",
        insecure_http_policy=request.insecure_http_policy,
    )
    try:
        if client is not None:
            response = await client.post(request.endpoint, data=request.form_fields, follow_redirects=False)
        else:
            async with httpx.AsyncClient(
                transport=AsyncDefaultTransport(), timeout=request.timeout_seconds, follow_redirects=False
            ) as owned:
                response = await owned.post(request.endpoint, data=request.form_fields)
    except HTTP_LIBRARY_ERRORS as exc:
        raise OAuthError("transport_error", redact_text(str(exc))) from exc
    raise_for_oauth_error(response)

