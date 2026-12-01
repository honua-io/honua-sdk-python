"""Unit tests for OIDC discovery, PKCE S256 generation, and shared OAuth2 helpers."""

from __future__ import annotations

import base64
import hashlib
from urllib.parse import parse_qs

import anyio
import httpx
import pytest

from honua_sdk._oauth_common import (
    MAX_OAUTH_RESPONSE_BYTES,
    OAuthEndpointRequest,
    ensure_secure_oauth_endpoint,
    parse_token_response,
    post_oauth_form,
    post_oauth_form_async,
    post_revocation_form,
    post_revocation_form_async,
    validate_positive_finite,
    validate_refresh_window,
)
from honua_sdk.auth import (
    OAuthError,
    OidcDiscovery,
    OidcDiscoveryOptions,
    create_pkce_challenge,
)


def _form_params(request: httpx.Request) -> dict[str, str]:
    parsed = parse_qs(request.content.decode("utf-8"), keep_blank_values=True)
    return {key: values[0] for key, values in parsed.items()}


def _discovery_payload(issuer: str) -> dict[str, object]:
    return {
        "issuer": issuer,
        "authorization_endpoint": f"{issuer}/protocol/openid-connect/auth",
        "token_endpoint": f"{issuer}/protocol/openid-connect/token",
        "device_authorization_endpoint": f"{issuer}/protocol/openid-connect/auth/device",
        "revocation_endpoint": f"{issuer}/protocol/openid-connect/revoke",
        "jwks_uri": f"{issuer}/protocol/openid-connect/certs",
        "userinfo_endpoint": f"{issuer}/protocol/openid-connect/userinfo",
        "scopes_supported": ["openid", "profile", "geodata:read"],
        "grant_types_supported": ["client_credentials", "authorization_code"],
        "code_challenge_methods_supported": ["S256"],
    }


def test_pkce_challenge_s256_and_verifier_validation() -> None:
    challenge = create_pkce_challenge(64)
    expected = (
        base64.urlsafe_b64encode(hashlib.sha256(challenge.code_verifier.encode("ascii")).digest())
        .rstrip(b"=")
        .decode("ascii")
    )
    assert len(challenge.code_verifier) == 64
    assert challenge.code_challenge_method == "S256"
    assert challenge.code_challenge == expected
    assert challenge.code_verifier not in repr(challenge)

    for bad_len in (42, 129, True):
        with pytest.raises(ValueError, match="verifier_length"):
            create_pkce_challenge(bad_len)  # type: ignore[arg-type]


def test_oidc_discovery_sync_and_async() -> None:
    seen_urls: list[str] = []
    issuer = "https://idp.example.com/realms/honua"

    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        return httpx.Response(200, json=_discovery_payload(issuer))

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        doc = OidcDiscovery.discover(f"{issuer}/", client=client)

    assert seen_urls == [f"{issuer}/.well-known/openid-configuration"]
    assert doc.issuer == issuer
    assert doc.require_token_endpoint() == f"{issuer}/protocol/openid-connect/token"
    assert doc.require_authorization_endpoint() == f"{issuer}/protocol/openid-connect/auth"
    assert doc.require_device_authorization_endpoint() == f"{issuer}/protocol/openid-connect/auth/device"
    assert doc.scopes_supported == ("openid", "profile", "geodata:read")

    async def _run_async() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as aclient:
            adoc = await OidcDiscovery.discover_async(f"{issuer}/.well-known/openid-configuration", client=aclient)
            assert adoc.token_endpoint == doc.token_endpoint

    anyio.run(_run_async)


def test_oidc_discovery_rejects_insecure_and_mismatched_issuers() -> None:
    with pytest.raises(ValueError, match="plain HTTP"):
        OidcDiscovery.discover("http://idp.example.com")
    with pytest.raises(ValueError, match="userinfo"):
        OidcDiscovery.discover("https://user:pass@idp.example.com")

    mismatch = httpx.MockTransport(lambda _r: httpx.Response(200, json={"issuer": "https://evil.example.com"}))
    with httpx.Client(transport=mismatch) as c, pytest.raises(OAuthError, match="issuer_mismatch"):
        OidcDiscovery.discover("https://idp.example.com", client=c)

    insecure_tok = httpx.MockTransport(
        lambda _r: httpx.Response(200, json={"issuer": "https://idp.example.com", "token_endpoint": "http://idp.example.com/t"})
    )
    with httpx.Client(transport=insecure_tok) as c, pytest.raises(ValueError, match="plain HTTP"):
        OidcDiscovery.discover("https://idp.example.com", client=c)

    with httpx.Client(transport=insecure_tok) as c:
        allowed = OidcDiscovery.discover(
            "https://idp.example.com",
            options=OidcDiscoveryOptions(allow_insecure_http=True),
            client=c,
        )
        assert allowed.token_endpoint == "http://idp.example.com/t"


def test_oidc_discovery_loopback_and_missing_required_endpoints() -> None:
    loopback = httpx.MockTransport(lambda _r: httpx.Response(200, json={"issuer": "http://127.0.0.1:8080"}))
    with httpx.Client(transport=loopback) as client:
        doc = OidcDiscovery.discover("http://127.0.0.1:8080", client=client)
        with pytest.raises(OAuthError, match="missing_endpoint"):
            doc.require_token_endpoint()
        with pytest.raises(OAuthError, match="missing_endpoint"):
            doc.require_authorization_endpoint()
        with pytest.raises(OAuthError, match="missing_endpoint"):
            doc.require_device_authorization_endpoint()


def test_oauth_common_validation_and_token_parsing() -> None:
    with pytest.raises(ValueError, match="finite number"):
        validate_refresh_window(float("nan"))
    with pytest.raises(ValueError, match="positive finite"):
        validate_positive_finite(0, "timeout_seconds")
    with pytest.raises(ValueError, match="non-empty"):
        ensure_secure_oauth_endpoint("  ")
    with pytest.raises(ValueError, match="absolute URL"):
        ensure_secure_oauth_endpoint("/relative/path")
    with pytest.raises(ValueError, match="https://"):
        ensure_secure_oauth_endpoint("ftp://idp.example.com/token")

    with pytest.raises(OAuthError, match="access_token"):
        parse_token_response({})
    str_exp = parse_token_response({"access_token": "t1", "expires_in": "120", "scope": "a b"})
    assert str_exp.expires_at is not None
    assert str_exp.scopes == ("a", "b")
    assert parse_token_response({"access_token": "t2", "expires_in": "bad"}).expires_at is None
    assert parse_token_response({"access_token": "t3", "expires_in": -5}).expires_at is None


def test_oauth_form_and_discovery_error_responses() -> None:
    def boom(_req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    req = OAuthEndpointRequest(endpoint="https://idp.example.com/token", form_fields={"a": "b"})
    cases = (
        (boom, "transport_error"),
        (lambda _r: httpx.Response(200, content=b"not-json"), "invalid_response"),
        (lambda _r: httpx.Response(200, json=[1, 2, 3]), "invalid_response"),
        (lambda _r: httpx.Response(200, content=b"x" * (MAX_OAUTH_RESPONSE_BYTES + 1)), "response_too_large"),
    )
    for fn, expected in cases:
        with httpx.Client(transport=httpx.MockTransport(fn)) as c, pytest.raises(OAuthError, match=expected):
            post_oauth_form(req, client=c)

    rev_req = OAuthEndpointRequest(endpoint="https://idp.example.com/revoke", form_fields={"token": "x"})
    with httpx.Client(transport=httpx.MockTransport(boom)) as c, pytest.raises(OAuthError, match="transport_error"):
        post_revocation_form(rev_req, client=c)

    for fn, expected in (
        (lambda _r: httpx.Response(200, json=[1]), "invalid_response"),
        (lambda _r: httpx.Response(200, json={}), "invalid_discovery"),
        (boom, "discovery_failed"),
    ):
        with httpx.Client(transport=httpx.MockTransport(fn)) as c, pytest.raises(OAuthError, match=expected):
            OidcDiscovery.discover("https://idp.example.com", client=c)


def test_oauth_async_transport_errors_and_revocation() -> None:
    def boom(_req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    req = OAuthEndpointRequest(endpoint="https://idp.example.com/token", form_fields={"a": "b"})
    rev_req = OAuthEndpointRequest(endpoint="https://idp.example.com/revoke", form_fields={"token": "x"})
    revoked: list[dict[str, str]] = []

    async def _run() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(boom)) as ac:
            with pytest.raises(OAuthError, match="transport_error"):
                await post_oauth_form_async(req, client=ac)
            with pytest.raises(OAuthError, match="transport_error"):
                await post_revocation_form_async(rev_req, client=ac)
            with pytest.raises(OAuthError, match="discovery_failed"):
                await OidcDiscovery.discover_async("https://idp.example.com", client=ac)

        def ok_revoke(r: httpx.Request) -> httpx.Response:
            revoked.append(_form_params(r))
            return httpx.Response(200)

        async with httpx.AsyncClient(transport=httpx.MockTransport(ok_revoke)) as ac:
            await post_revocation_form_async(rev_req, client=ac)

    anyio.run(_run)
    assert len(revoked) == 1
