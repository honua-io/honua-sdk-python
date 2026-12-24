"""Unit tests for sync and async OAuth2 Authorization Code + S256 PKCE providers."""

from __future__ import annotations

from urllib.parse import parse_qs, urlsplit

import anyio
import httpx
import pytest

from honua_sdk.auth import (
    AsyncOAuth2PkceAuthProvider,
    OAuth2PkceAuthProvider,
    OAuth2PkceConfig,
    OAuthError,
)


def _form_params(request: httpx.Request) -> dict[str, str]:
    parsed = parse_qs(request.content.decode("utf-8"), keep_blank_values=True)
    return {key: values[0] for key, values in parsed.items()}


def _pkce_config() -> OAuth2PkceConfig:
    return OAuth2PkceConfig(
        authorization_endpoint="https://idp.example.com/authorize?prompt=consent",
        token_endpoint="https://idp.example.com/token",
        revocation_endpoint="https://idp.example.com/revoke",
        client_id="desktop-app",
        client_secret="pkce-sec",
        redirect_uri="http://127.0.0.1:8765/callback",
        scopes=("openid", "offline_access"),
        audience="https://api.honua.example",
        additional_parameters={"acr_values": "urn:mfa"},
        refresh_window_seconds=60.0,
    )


def test_pkce_authorization_url_and_callback_validation() -> None:
    provider = OAuth2PkceAuthProvider(_pkce_config())
    assert "pkce-sec" not in repr(provider)
    with pytest.raises(OAuthError, match="interaction_required"):
        provider.get_token()

    auth_req = provider.build_authorization_request(extra_params={"login_hint": "user@example.com"})
    assert auth_req.code_verifier not in repr(auth_req)
    assert auth_req.state not in repr(auth_req)

    query = parse_qs(urlsplit(auth_req.authorization_url).query)
    assert query["response_type"] == ["code"]
    assert query["code_challenge_method"] == ["S256"]
    assert query["code_challenge"] == [auth_req.code_challenge]
    assert query["prompt"] == ["consent"]
    assert query["login_hint"] == ["user@example.com"]

    with pytest.raises(OAuthError, match="state_mismatch"):
        provider.exchange_callback_url("http://127.0.0.1:8765/callback?code=abc&state=wrong", auth_req)
    with pytest.raises(OAuthError, match="state_mismatch"):
        provider.exchange_code("abc", auth_req, received_state="wrong")
    with pytest.raises(ValueError, match="non-empty"):
        provider.exchange_code("   ", auth_req, received_state=auth_req.state)
    with pytest.raises(OAuthError, match="access_denied"):
        provider.exchange_callback_url("http://127.0.0.1:8765/callback?error=access_denied&error_description=No", auth_req)
    with pytest.raises(OAuthError, match="missing_code"):
        provider.exchange_callback_url(f"http://127.0.0.1:8765/callback?state={auth_req.state}", auth_req)


def test_pkce_sync_exchange_refresh_rotation_and_revocation() -> None:
    token_requests: list[dict[str, str]] = []
    revoked_tokens: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        form = _form_params(request)
        if str(request.url).endswith("/revoke"):
            revoked_tokens.append(form["token"])
            return httpx.Response(200)
        token_requests.append(form)
        if form["grant_type"] == "authorization_code":
            return httpx.Response(200, json={"access_token": "pkce-1", "refresh_token": "ref-1", "expires_in": 10})
        if len(token_requests) == 2:
            return httpx.Response(200, json={"access_token": "pkce-2", "refresh_token": "ref-2", "expires_in": 3600})
        return httpx.Response(200, json={"access_token": "pkce-3", "expires_in": 3600})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        provider = OAuth2PkceAuthProvider(_pkce_config(), client=client)
        req = provider.build_authorization_request()
        first = provider.exchange_callback_url(f"http://127.0.0.1:8765/callback?code=c123&state={req.state}", req)
        assert first.access_token == "pkce-1"
        assert token_requests[0]["code_verifier"] == req.code_verifier

        # Proactive refresh (expires_in=10 <= refresh_window=60) + rotation
        assert provider.auth_headers() == {"Authorization": "Bearer pkce-2"}
        assert token_requests[1]["refresh_token"] == "ref-1"
        assert provider.refresh().access_token == "pkce-3"
        assert token_requests[2]["refresh_token"] == "ref-2"

        provider.revoke()
        assert revoked_tokens == ["ref-2"]
        with pytest.raises(OAuthError, match="interaction_required"):
            provider.get_token()


def test_pkce_async_flow_and_revocation() -> None:
    revoked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        form = _form_params(request)
        if str(request.url).endswith("/revoke"):
            revoked.append(form["token"])
            return httpx.Response(200)
        if form["grant_type"] == "authorization_code":
            return httpx.Response(200, json={"access_token": "a-1", "refresh_token": "ar-1", "expires_in": 3600})
        return httpx.Response(200, json={"access_token": "a-2", "expires_in": 3600})

    async def _run() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as aclient:
            provider = AsyncOAuth2PkceAuthProvider(_pkce_config(), client=aclient)
            assert "pkce-sec" not in repr(provider)
            with pytest.raises(OAuthError, match="interaction_required"):
                await provider.get_token()
            req = provider.build_authorization_request()
            with pytest.raises(OAuthError, match="state_mismatch"):
                await provider.exchange_code("c1", req, received_state="bad")
            tok = await provider.exchange_callback_url(f"http://127.0.0.1:8765/callback?code=c1&state={req.state}", req)
            assert tok.access_token == "a-1"
            assert await provider.auth_headers_async() == {"Authorization": "Bearer a-1"}
            assert (await provider.refresh()).access_token == "a-2"
            await provider.revoke()

    anyio.run(_run)
    assert revoked == ["ar-1"]


def test_pkce_config_validation() -> None:
    with pytest.raises(ValueError, match="plain HTTP"):
        OAuth2PkceConfig(
            authorization_endpoint="http://idp.example.com/auth",
            token_endpoint="https://idp.example.com/token",
            client_id="app",
            redirect_uri="http://127.0.0.1/cb",
        )
    with pytest.raises(ValueError, match="client_id"):
        OAuth2PkceConfig(
            authorization_endpoint="https://idp.example.com/auth",
            token_endpoint="https://idp.example.com/token",
            client_id=" ",
            redirect_uri="http://127.0.0.1/cb",
        )
    with pytest.raises(ValueError, match="redirect_uri"):
        OAuth2PkceConfig(
            authorization_endpoint="https://idp.example.com/auth",
            token_endpoint="https://idp.example.com/token",
            client_id="app",
            redirect_uri=" ",
        )
