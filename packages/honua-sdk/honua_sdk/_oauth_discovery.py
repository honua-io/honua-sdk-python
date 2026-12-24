"""OpenID Connect Discovery 1.0 metadata client."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import httpx

from ._default_transport import AsyncDefaultTransport, DefaultTransport
from ._http import HTTP_LIBRARY_ERRORS
from ._oauth_common import (
    DEFAULT_OAUTH_TIMEOUT_SECONDS,
    InsecureHttpPolicy,
    OAuthError,
    decode_json_response,
    ensure_secure_oauth_endpoint,
    raise_for_oauth_error,
    read_optional_str,
    validate_positive_finite,
)
from ._redaction import redact_text


@dataclass(frozen=True)
class OidcDiscoveryOptions:
    """Transport options for OpenID Connect discovery requests."""

    timeout_seconds: float = DEFAULT_OAUTH_TIMEOUT_SECONDS
    allow_insecure_http: bool = False

    def __post_init__(self) -> None:
        validate_positive_finite(self.timeout_seconds, "timeout_seconds")

    @property
    def insecure_http_policy(self) -> InsecureHttpPolicy:
        return "allow" if self.allow_insecure_http else "forbid"


@dataclass(frozen=True)
class OidcDiscoveryDocument:
    """Parsed OpenID Connect Discovery 1.0 provider metadata document."""

    issuer: str
    authorization_endpoint: str | None = None
    token_endpoint: str | None = None
    device_authorization_endpoint: str | None = None
    revocation_endpoint: str | None = None
    jwks_uri: str | None = None
    userinfo_endpoint: str | None = None
    end_session_endpoint: str | None = None
    scopes_supported: tuple[str, ...] = ()
    grant_types_supported: tuple[str, ...] = ()
    code_challenge_methods_supported: tuple[str, ...] = ()
    raw: Mapping[str, Any] = field(default_factory=dict, repr=False)

    def require_token_endpoint(self) -> str:
        if not self.token_endpoint:
            raise OAuthError("missing_endpoint", "OIDC discovery document omits token_endpoint.")
        return self.token_endpoint

    def require_authorization_endpoint(self) -> str:
        if not self.authorization_endpoint:
            raise OAuthError("missing_endpoint", "OIDC discovery document omits authorization_endpoint.")
        return self.authorization_endpoint

    def require_device_authorization_endpoint(self) -> str:
        if not self.device_authorization_endpoint:
            raise OAuthError("missing_endpoint", "OIDC discovery document omits device_authorization_endpoint.")
        return self.device_authorization_endpoint


def build_discovery_url(issuer_url: str, *, insecure_http_policy: InsecureHttpPolicy = "forbid") -> str:
    parsed = ensure_secure_oauth_endpoint(
        issuer_url,
        field_name="issuer_url",
        insecure_http_policy=insecure_http_policy,
    )
    base = str(parsed).rstrip("/")
    if base.endswith("/.well-known/openid-configuration"):
        return base
    return f"{base}/.well-known/openid-configuration"


def _read_str_tuple(payload: Mapping[str, Any], key: str) -> tuple[str, ...]:
    value = payload.get(key)
    if not isinstance(value, list):
        return ()
    return tuple(item.strip() for item in value if isinstance(item, str) and item.strip())


def _validate_discovered_url(
    payload: Mapping[str, Any],
    key: str,
    insecure_http_policy: InsecureHttpPolicy,
) -> str | None:
    value = read_optional_str(payload, key)
    if value is None:
        return None
    ensure_secure_oauth_endpoint(value, field_name=key, insecure_http_policy=insecure_http_policy)
    return value


def parse_discovery_document(
    payload: Any,
    expected_issuer: str,
    *,
    insecure_http_policy: InsecureHttpPolicy = "forbid",
) -> OidcDiscoveryDocument:
    """Parse and validate an OIDC Discovery metadata JSON document."""
    if not isinstance(payload, Mapping):
        raise OAuthError("invalid_discovery", "OIDC discovery response must be a JSON object.")
    issuer = read_optional_str(payload, "issuer")
    if not issuer:
        raise OAuthError("invalid_discovery", "OIDC discovery document is missing 'issuer'.")
    ensure_secure_oauth_endpoint(issuer, field_name="issuer", insecure_http_policy=insecure_http_policy)
    expected_norm = expected_issuer.strip().rstrip("/").removesuffix("/.well-known/openid-configuration")
    if issuer.rstrip("/") != expected_norm:
        raise OAuthError("issuer_mismatch", "OIDC discovery document issuer does not match requested issuer.")
    return OidcDiscoveryDocument(
        issuer=issuer,
        authorization_endpoint=_validate_discovered_url(payload, "authorization_endpoint", insecure_http_policy),
        token_endpoint=_validate_discovered_url(payload, "token_endpoint", insecure_http_policy),
        device_authorization_endpoint=_validate_discovered_url(
            payload, "device_authorization_endpoint", insecure_http_policy
        ),
        revocation_endpoint=_validate_discovered_url(payload, "revocation_endpoint", insecure_http_policy),
        jwks_uri=_validate_discovered_url(payload, "jwks_uri", insecure_http_policy),
        userinfo_endpoint=_validate_discovered_url(payload, "userinfo_endpoint", insecure_http_policy),
        end_session_endpoint=_validate_discovered_url(payload, "end_session_endpoint", insecure_http_policy),
        scopes_supported=_read_str_tuple(payload, "scopes_supported"),
        grant_types_supported=_read_str_tuple(payload, "grant_types_supported"),
        code_challenge_methods_supported=_read_str_tuple(payload, "code_challenge_methods_supported"),
        raw=dict(payload),
    )


class OidcDiscovery:
    """Fetch and validate ``/.well-known/openid-configuration`` metadata."""

    @staticmethod
    def discover(
        issuer_url: str,
        *,
        options: OidcDiscoveryOptions | None = None,
        client: httpx.Client | None = None,
    ) -> OidcDiscoveryDocument:
        """Synchronously fetch and validate an OIDC discovery document."""
        resolved = options or OidcDiscoveryOptions()
        policy = resolved.insecure_http_policy
        url = build_discovery_url(issuer_url, insecure_http_policy=policy)
        headers = {"Accept": "application/json"}
        try:
            if client is not None:
                response = client.get(url, headers=headers, follow_redirects=False)
            else:
                with httpx.Client(
                    transport=DefaultTransport(), timeout=resolved.timeout_seconds, follow_redirects=False
                ) as owned:
                    response = owned.get(url, headers=headers)
        except HTTP_LIBRARY_ERRORS as exc:
            raise OAuthError("discovery_failed", redact_text(str(exc))) from exc
        raise_for_oauth_error(response)
        payload = decode_json_response(response, "discovery")
        return parse_discovery_document(payload, issuer_url, insecure_http_policy=policy)

    @staticmethod
    async def discover_async(
        issuer_url: str,
        *,
        options: OidcDiscoveryOptions | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> OidcDiscoveryDocument:
        """Asynchronously fetch and validate an OIDC discovery document."""
        resolved = options or OidcDiscoveryOptions()
        policy = resolved.insecure_http_policy
        url = build_discovery_url(issuer_url, insecure_http_policy=policy)
        headers = {"Accept": "application/json"}
        try:
            if client is not None:
                response = await client.get(url, headers=headers, follow_redirects=False)
            else:
                async with httpx.AsyncClient(
                    transport=AsyncDefaultTransport(), timeout=resolved.timeout_seconds, follow_redirects=False
                ) as owned:
                    response = await owned.get(url, headers=headers)
        except HTTP_LIBRARY_ERRORS as exc:
            raise OAuthError("discovery_failed", redact_text(str(exc))) from exc
        raise_for_oauth_error(response)
        payload = decode_json_response(response, "discovery")
        return parse_discovery_document(payload, issuer_url, insecure_http_policy=policy)
