"""Unit tests for OAuth2 / OIDC discovery, ClientCredentials, PKCE, and DeviceCode auth."""

from __future__ import annotations

import base64
import hashlib
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

import anyio
import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk.auth import (
    AsyncClientCredentialsAuthProvider,
    AsyncDeviceCodeAuthProvider,
    AsyncOAuth2PkceAuthProvider,
    ClientCredentialsAuthProvider,
    ClientCredentialsConfig,
    DeviceCodeAuthProvider,
    DeviceCodeConfig,
    OAuth2PkceAuthProvider,
    OAuth2PkceConfig,
    OAuthError,
    OidcDiscovery,
    OidcDiscoveryOptions,
    create_pkce_challenge,
)


def _form_params(request: httpx.Request) -> dict[str, str]:
    parsed = parse_qs(request.content.decode("utf-8"), keep_blank_values=True)
    return {key: values[0] for key, values in parsed.items()}


def test_pkce_challenge_s256_matches_rfc7636_and_redacts_verifier() -> None:
    challenge = create_pkce_challenge(64)
    assert len(challenge.code_verifier) == 64
    assert challenge.code_challenge_method == "S256"
    expected = (
        base64.urlsafe_b64encode(hashlib.sha256(challenge.code_verifier.encode("ascii")).digest())
        .rstrip(b"=")
        .decode("ascii")
    )
    assert challenge.code_challenge == expected
    assert challenge.code_verifier not in repr(challenge)

    with pytest.raises(ValueError, match="verifier_length"):
        create_pkce_challenge(42)
    with pytest.raises(ValueError, match="verifier_length"):
        create_pkce_challenge(129)
    with pytest.raises(ValueError, match="verifier_length"):
        create_pkce_challenge(True)  # type: ignore[arg-type]


def test_oidc_discovery_sync_and_async_success_and_validation() -> None:
    seen_urls: list[str] = []
    issuer = "https://idp.example.com/realms/honua"

    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        return httpx.Response(
            200,
            json={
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
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        doc = OidcDiscovery.discover(f"{issuer}/", client=client)

    assert seen_urls == [f"{issuer}/.well-known/openid-configuration"]
    assert doc.issuer == issuer
    assert doc.require_token_endpoint() == f"{issuer}/protocol/openid-connect/token"
    assert doc.require_authorization_endpoint() == f"{issuer}/protocol/openid-connect/auth"
    assert doc.require_device_authorization_endpoint() == f"{issuer}/protocol/openid-connect/auth/device"
    assert doc.scopes_supported == ("openid", "profile", "geodata:read")
    assert doc.code_challenge_methods_supported == ("S256",)

    async def _run_async() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as aclient:
            adoc = await OidcDiscovery.discover_async(
                f"{issuer}/.well-known/openid-configuration",
                client=aclient,
            )
            assert adoc.token_endpoint == doc.token_endpoint

    anyio.run(_run_async)


def test_oidc_discovery_enforces_https_issuer_match_and_required_endpoints() -> None:
    with pytest.raises(ValueError, match="plain HTTP"):
        OidcDiscovery.discover("http://idp.example.com")

    with pytest.raises(ValueError, match="userinfo"):
        OidcDiscovery.discover("https://user:pass@idp.example.com")

    def mismatch_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"issuer": "https://evil.example.com"})

    with (
        httpx.Client(transport=httpx.MockTransport(mismatch_handler)) as client,
        pytest.raises(OAuthError, match="issuer_mismatch"),
    ):
        OidcDiscovery.discover("https://idp.example.com", client=client)

    def insecure_token_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "issuer": "https://idp.example.com",
                "token_endpoint": "http://idp.example.com/token",
            },
        )

    with (
        httpx.Client(transport=httpx.MockTransport(insecure_token_handler)) as client,
        pytest.raises(ValueError, match="plain HTTP"),
    ):
        OidcDiscovery.discover("https://idp.example.com", client=client)

    def loopback_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"issuer": "http://127.0.0.1:8080"})

    with httpx.Client(transport=httpx.MockTransport(loopback_handler)) as client:
        doc = OidcDiscovery.discover("http://127.0.0.1:8080", client=client)
        with pytest.raises(OAuthError, match="missing_endpoint"):
            doc.require_token_endpoint()
        with pytest.raises(OAuthError, match="missing_endpoint"):
            doc.require_authorization_endpoint()
        with pytest.raises(OAuthError, match="missing_endpoint"):
            doc.require_device_authorization_endpoint()

    with httpx.Client(transport=httpx.MockTransport(insecure_token_handler)) as client:
        allowed = OidcDiscovery.discover(
            "https://idp.example.com",
            options=OidcDiscoveryOptions(allow_insecure_http=True),
            client=client,
        )
        assert allowed.token_endpoint == "http://idp.example.com/token"


def test_client_credentials_sync_caches_refreshes_revokes_and_single_flight() -> None:
    calls: list[dict[str, str]] = []
    revoked: list[dict[str, str]] = []
    release = threading.Event()

    def handler(request: httpx.Request) -> httpx.Response:
        form = _form_params(request)
        if str(request.url).endswith("/revoke"):
            revoked.append(form)
            return httpx.Response(200)
        calls.append(form)
        if len(calls) == 1:
            release.wait(timeout=2.0)
        return httpx.Response(
            200,
            json={
                "access_token": f"cc-tok-{len(calls)}",
                "token_type": "Bearer",
                "expires_in": 3600,
                "scope": "geodata:read",
            },
        )

    config = ClientCredentialsConfig(
        token_endpoint="https://idp.example.com/oauth/token",
        revocation_endpoint="https://idp.example.com/oauth/revoke",
        client_id="svc-client",
        client_secret="super-secret-value",
        scopes=("geodata:read", "geodata:write", "geodata:read"),
        audience="https://api.honua.example",
        additional_parameters={"resource": "urn:honua"},
    )
    assert "super-secret-value" not in repr(config)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        provider = ClientCredentialsAuthProvider(config, client=client)
        assert "super-secret-value" not in repr(provider)

        def fetch_header() -> str:
            return provider.auth_headers()["Authorization"]

        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = [pool.submit(fetch_header) for _ in range(4)]
            release.set()
            results = [f.result() for f in futures]

        assert results == ["Bearer cc-tok-1"] * 4
        assert len(calls) == 1
        assert calls[0]["grant_type"] == "client_credentials"
        assert calls[0]["client_id"] == "svc-client"
        assert calls[0]["client_secret"] == "super-secret-value"
        assert calls[0]["scope"] == "geodata:read geodata:write"
        assert calls[0]["audience"] == "https://api.honua.example"
        assert calls[0]["resource"] == "urn:honua"

        refreshed = provider.refresh()
        assert refreshed.access_token == "cc-tok-2"
        assert "cc-tok-2" not in repr(refreshed)

        provider.revoke()
        assert len(revoked) == 1
        assert revoked[0]["token"] == "cc-tok-2"


def test_client_credentials_async_single_flight_and_honua_client_401_refresh() -> None:
    token_calls = 0

    def token_handler(request: httpx.Request) -> httpx.Response:
        nonlocal token_calls
        token_calls += 1
        return httpx.Response(
            200,
            json={"access_token": f"async-cc-{token_calls}", "expires_in": 3600},
        )

    api_auth_headers: list[str] = []

    def api_handler(request: httpx.Request) -> httpx.Response:
        api_auth_headers.append(request.headers["Authorization"])
        if len(api_auth_headers) == 1:
            return httpx.Response(401, json={"error": "expired"})
        return httpx.Response(200, json={"collections": []})

    async def _run() -> None:
        config = ClientCredentialsConfig(
            token_endpoint="https://idp.example.com/token",
            client_id="async-svc",
            client_secret="hidden-secret",
        )
        async with httpx.AsyncClient(transport=httpx.MockTransport(token_handler)) as token_http:
            provider = AsyncClientCredentialsAuthProvider(config, client=token_http)
            assert "hidden-secret" not in repr(provider)

            results: list[str] = []

            async def worker() -> None:
                headers = await provider.auth_headers_async()
                results.append(headers["Authorization"])

            async with anyio.create_task_group() as tg:
                for _ in range(5):
                    tg.start_soon(worker)

            assert results == ["Bearer async-cc-1"] * 5
            assert token_calls == 1

            async with AsyncHonuaClient(
                "https://honua.example.com",
                auth_provider=provider,
                transport=httpx.MockTransport(api_handler),
            ) as sdk_client:
                resp = await sdk_client._request_json("GET", "/ogc/features/collections")
                assert resp == {"collections": []}

            assert api_auth_headers == ["Bearer async-cc-1", "Bearer async-cc-2"]
            assert token_calls == 2

            await provider.revoke()
            tok = await provider.get_token()
            assert tok.access_token == "async-cc-3"

    anyio.run(_run)


def test_client_credentials_security_and_error_redaction() -> None:
    with pytest.raises(ValueError, match="plain HTTP"):
        ClientCredentialsConfig(token_endpoint="http://idp.example.com/token", client_id="cid")

    with pytest.raises(ValueError, match="client_id"):
        ClientCredentialsConfig(token_endpoint="https://idp.example.com/token", client_id="  ")

    with pytest.raises(ValueError, match="refresh_window_seconds"):
        ClientCredentialsConfig(
            token_endpoint="https://idp.example.com/token",
            client_id="cid",
            refresh_window_seconds=4000,
        )

    def error_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            401,
            json={"error": "invalid_client", "error_description": "Client authentication failed"},
        )

    config = ClientCredentialsConfig(
        token_endpoint="http://localhost:8080/token",
        client_id="cid",
        client_secret="secret-not-in-error",
    )
    with httpx.Client(transport=httpx.MockTransport(error_handler)) as client:
        provider = ClientCredentialsAuthProvider(config, client=client)
        with pytest.raises(OAuthError) as exc_info:
            provider.get_token()
        assert exc_info.value.error_code == "invalid_client"
        assert exc_info.value.status_code == 401
        assert "secret-not-in-error" not in str(exc_info.value)


def test_oauth2_pkce_sync_flow_refresh_rotation_and_state_validation() -> None:
    token_requests: list[dict[str, str]] = []
    revoked_tokens: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        form = _form_params(request)
        if str(request.url).endswith("/revoke"):
            revoked_tokens.append(form["token"])
            return httpx.Response(200)
        token_requests.append(form)
        if form["grant_type"] == "authorization_code":
            return httpx.Response(
                200,
                json={
                    "access_token": "pkce-access-1",
                    "refresh_token": "pkce-refresh-1",
                    "expires_in": 10,
                },
            )
        # Second refresh omits refresh_token to verify retention of existing refresh token
        if len(token_requests) == 2:
            return httpx.Response(
                200,
                json={
                    "access_token": "pkce-access-2",
                    "refresh_token": "pkce-refresh-2",
                    "expires_in": 3600,
                },
            )
        return httpx.Response(200, json={"access_token": "pkce-access-3", "expires_in": 3600})

    config = OAuth2PkceConfig(
        authorization_endpoint="https://idp.example.com/authorize?prompt=consent",
        token_endpoint="https://idp.example.com/token",
        revocation_endpoint="https://idp.example.com/revoke",
        client_id="desktop-app",
        redirect_uri="http://127.0.0.1:8765/callback",
        scopes=("openid", "offline_access"),
        audience="https://api.honua.example",
        refresh_window_seconds=60.0,
    )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        provider = OAuth2PkceAuthProvider(config, client=client)
        with pytest.raises(OAuthError, match="interaction_required"):
            provider.get_token()

        auth_req = provider.build_authorization_request(extra_params={"login_hint": "user@example.com"})
        assert auth_req.code_verifier not in repr(auth_req)
        assert auth_req.state not in repr(auth_req)

        parsed_url = urlsplit(auth_req.authorization_url)
        query = parse_qs(parsed_url.query)
        assert query["response_type"] == ["code"]
        assert query["code_challenge_method"] == ["S256"]
        assert query["code_challenge"] == [auth_req.code_challenge]
        assert query["state"] == [auth_req.state]
        assert query["prompt"] == ["consent"]
        assert query["login_hint"] == ["user@example.com"]

        with pytest.raises(OAuthError, match="state_mismatch"):
            provider.exchange_callback_url("http://127.0.0.1:8765/callback?code=abc&state=wrong", auth_req)

        with pytest.raises(OAuthError, match="access_denied"):
            provider.exchange_callback_url(
                "http://127.0.0.1:8765/callback?error=access_denied&error_description=User+cancelled",
                auth_req,
            )

        with pytest.raises(OAuthError, match="missing_code"):
            provider.exchange_callback_url(f"http://127.0.0.1:8765/callback?state={auth_req.state}", auth_req)

        first = provider.exchange_callback_url(
            f"http://127.0.0.1:8765/callback?code=auth-code-123&state={auth_req.state}",
            auth_req,
        )
        assert first.access_token == "pkce-access-1"
        assert token_requests[0]["code_verifier"] == auth_req.code_verifier
        assert token_requests[0]["code"] == "auth-code-123"

        # expires_in=10 <= refresh_window_seconds=60 triggers proactive refresh
        second_headers = provider.auth_headers()
        assert second_headers == {"Authorization": "Bearer pkce-access-2"}
        assert token_requests[1]["refresh_token"] == "pkce-refresh-1"

        # Force refresh uses rotated refresh token pkce-refresh-2
        third = provider.refresh()
        assert third.access_token == "pkce-access-3"
        assert token_requests[2]["refresh_token"] == "pkce-refresh-2"

        # Revoke revokes the retained refresh token
        provider.revoke()
        assert revoked_tokens == ["pkce-refresh-2"]
        with pytest.raises(OAuthError, match="interaction_required"):
            provider.get_token()


def test_oauth2_pkce_async_flow_and_https_enforcement() -> None:
    with pytest.raises(ValueError, match="plain HTTP"):
        OAuth2PkceConfig(
            authorization_endpoint="http://idp.example.com/auth",
            token_endpoint="https://idp.example.com/token",
            client_id="app",
            redirect_uri="http://127.0.0.1/cb",
        )

    def handler(request: httpx.Request) -> httpx.Response:
        form = _form_params(request)
        if form["grant_type"] == "authorization_code":
            return httpx.Response(200, json={"access_token": "a-pkce-1", "refresh_token": "a-ref-1", "expires_in": 3600})
        return httpx.Response(200, json={"access_token": "a-pkce-2", "expires_in": 3600})

    async def _run() -> None:
        config = OAuth2PkceConfig(
            authorization_endpoint="https://idp.example.com/auth",
            token_endpoint="https://idp.example.com/token",
            client_id="async-app",
            redirect_uri="http://localhost:9000/cb",
        )
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as aclient:
            provider = AsyncOAuth2PkceAuthProvider(config, client=aclient)
            req = provider.build_authorization_request()
            tok = await provider.exchange_callback_url(f"http://localhost:9000/cb?code=c1&state={req.state}", req)
            assert tok.access_token == "a-pkce-1"
            assert await provider.auth_headers_async() == {"Authorization": "Bearer a-pkce-1"}
            refreshed = await provider.refresh()
            assert refreshed.access_token == "a-pkce-2"
            await provider.revoke()

    anyio.run(_run)


def test_device_code_sync_polling_handles_pending_slow_down_and_success() -> None:
    poll_count = 0
    slept: list[float] = []
    now = datetime(2026, 6, 1, 12, 0, 0, tzinfo=UTC)

    def fake_clock() -> datetime:
        return now

    def fake_sleep(seconds: float) -> None:
        nonlocal now
        slept.append(seconds)
        now = now + timedelta(seconds=seconds)

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal poll_count
        if str(request.url).endswith("/device"):
            return httpx.Response(
                200,
                json={
                    "device_code": "secret-device-code-xyz",
                    "user_code": "ABCD-1234",
                    "verification_uri": "https://idp.example.com/activate",
                    "verification_uri_complete": "https://idp.example.com/activate?user_code=ABCD-1234",
                    "expires_in": 600,
                    "interval": 5,
                },
            )
        poll_count += 1
        form = _form_params(request)
        if form.get("grant_type") == "refresh_token":
            return httpx.Response(200, json={"access_token": "dev-refreshed", "expires_in": 3600})
        assert form["grant_type"] == "urn:ietf:params:oauth:grant-type:device_code"
        if poll_count == 1:
            return httpx.Response(400, json={"error": "authorization_pending"})
        if poll_count == 2:
            return httpx.Response(400, json={"error": "slow_down"})
        return httpx.Response(
            200,
            json={"access_token": "dev-access-1", "refresh_token": "dev-refresh-1", "expires_in": 3600},
        )

    config = DeviceCodeConfig(
        device_authorization_endpoint="https://idp.example.com/device",
        token_endpoint="https://idp.example.com/token",
        client_id="honua-cli",
        scopes=("openid", "geodata:read"),
    )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        provider = DeviceCodeAuthProvider(config, client=client)
        auth = provider.start_device_authorization()
        assert auth.user_code == "ABCD-1234"
        assert auth.verification_uri == "https://idp.example.com/activate"
        assert "secret-device-code-xyz" not in repr(auth)

        # Ensure deterministic deadline anchored to fake_clock
        anchored = auth.__class__(
            device_code=auth.device_code,
            user_code=auth.user_code,
            verification_uri=auth.verification_uri,
            verification_uri_complete=auth.verification_uri_complete,
            expires_in=auth.expires_in,
            interval=auth.interval,
            expires_at=now + timedelta(seconds=600),
        )
        token = provider.poll_for_token(anchored, sleep=fake_sleep, clock=fake_clock)
        assert token.access_token == "dev-access-1"
        assert slept == [5.0, 10.0]
        assert provider.auth_headers() == {"Authorization": "Bearer dev-access-1"}
        assert provider.refresh().access_token == "dev-refreshed"

        with HonuaClient(
            "https://honua.example.com",
            auth_provider=provider,
            transport=httpx.MockTransport(
                lambda req: httpx.Response(200, json={"auth": req.headers["Authorization"]})
            ),
        ) as sdk:
            assert sdk._request_json("GET", "/health")["auth"] == "Bearer dev-refreshed"


def test_device_code_async_polling_slow_down_access_denied_and_expiry() -> None:
    async def _run() -> None:
        slept: list[float] = []
        now = datetime(2026, 6, 1, 12, 0, 0, tzinfo=UTC)

        async def fake_sleep(seconds: float) -> None:
            nonlocal now
            slept.append(seconds)
            now = now + timedelta(seconds=seconds)

        state = {"step": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            if str(request.url).endswith("/device"):
                return httpx.Response(
                    200,
                    json={
                        "device_code": "dc-async-1",
                        "user_code": "WXYZ-9999",
                        "verification_uri": "https://idp.example.com/device",
                        "expires_in": 12,
                        "interval": 5,
                    },
                )
            state["step"] += 1
            if state["step"] == 1:
                return httpx.Response(400, json={"error": "slow_down"})
            if state["step"] == 2:
                return httpx.Response(400, json={"error": "authorization_pending"})
            return httpx.Response(400, json={"error": "access_denied", "error_description": "Denied by user"})

        config = DeviceCodeConfig(
            device_authorization_endpoint="https://idp.example.com/device",
            token_endpoint="https://idp.example.com/token",
            client_id="honua-cli",
        )
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as aclient:
            provider = AsyncDeviceCodeAuthProvider(config, client=aclient)
            auth = await provider.start_device_authorization()
            short = auth.__class__(
                device_code=auth.device_code,
                user_code=auth.user_code,
                verification_uri=auth.verification_uri,
                expires_in=12,
                interval=5,
                expires_at=now + timedelta(seconds=12),
            )
            with pytest.raises(OAuthError) as exc_info:
                await provider.poll_for_token(short, sleep=fake_sleep, clock=lambda: now)
            assert exc_info.value.error_code == "expired_token"
            # First slow_down sleeps 10s, second authorization_pending clamps remaining to 2s, then expired
            assert slept == [10.0, 2.0]

            # Now test immediate access_denied without sleeping
            slept.clear()
            fresh = auth.__class__(
                device_code=auth.device_code,
                user_code=auth.user_code,
                verification_uri=auth.verification_uri,
                expires_in=60,
                interval=5,
                expires_at=now + timedelta(seconds=60),
            )
            with pytest.raises(OAuthError) as denied_exc:
                await provider.poll_for_token(fresh, sleep=fake_sleep, clock=lambda: now)
            assert denied_exc.value.error_code == "access_denied"
            assert slept == []

    anyio.run(_run)


def test_device_code_config_enforces_https() -> None:
    with pytest.raises(ValueError, match="plain HTTP"):
        DeviceCodeConfig(
            device_authorization_endpoint="http://idp.example.com/device",
            token_endpoint="https://idp.example.com/token",
            client_id="cli",
        )
    with pytest.raises(ValueError, match="plain HTTP"):
        DeviceCodeConfig(
            device_authorization_endpoint="https://idp.example.com/device",
            token_endpoint="http://idp.example.com/token",
            client_id="cli",
        )


def test_oauth_common_edge_cases_and_transport_errors() -> None:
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
    bad_exp = parse_token_response({"access_token": "t2", "expires_in": "not-a-number"})
    assert bad_exp.expires_at is None
    neg_exp = parse_token_response({"access_token": "t3", "expires_in": -5})
    assert neg_exp.expires_at is None

    def transport_boom(_req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    def bad_json(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"not-json")

    def list_json(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[1, 2, 3])

    def huge_body(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"x" * (MAX_OAUTH_RESPONSE_BYTES + 1))

    req = OAuthEndpointRequest(endpoint="https://idp.example.com/token", form_fields={"a": "b"})
    rev_req = OAuthEndpointRequest(endpoint="https://idp.example.com/revoke", form_fields={"token": "x"})

    for fn, expected in (
        (transport_boom, "transport_error"),
        (bad_json, "invalid_response"),
        (list_json, "invalid_response"),
        (huge_body, "response_too_large"),
    ):
        with httpx.Client(transport=httpx.MockTransport(fn)) as c, pytest.raises(OAuthError, match=expected):
            post_oauth_form(req, client=c)

    with httpx.Client(transport=httpx.MockTransport(transport_boom)) as c, pytest.raises(
        OAuthError, match="transport_error"
    ):
        post_revocation_form(rev_req, client=c)

    with httpx.Client(transport=httpx.MockTransport(list_json)) as c, pytest.raises(
        OAuthError, match="invalid_response"
    ):
        OidcDiscovery.discover("https://idp.example.com", client=c)

    with httpx.Client(
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={}))
    ) as c, pytest.raises(OAuthError, match="invalid_discovery"):
        OidcDiscovery.discover("https://idp.example.com", client=c)

    with httpx.Client(transport=httpx.MockTransport(transport_boom)) as c, pytest.raises(
        OAuthError, match="discovery_failed"
    ):
        OidcDiscovery.discover("https://idp.example.com", client=c)

    async def _run_async() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(transport_boom)) as ac:
            with pytest.raises(OAuthError, match="transport_error"):
                await post_oauth_form_async(req, client=ac)
            with pytest.raises(OAuthError, match="transport_error"):
                await post_revocation_form_async(rev_req, client=ac)
            with pytest.raises(OAuthError, match="discovery_failed"):
                await OidcDiscovery.discover_async("https://idp.example.com", client=ac)

        revoked: list[dict[str, str]] = []
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda r: (revoked.append(_form_params(r)), httpx.Response(200))[1])
        ) as ac:
            await post_revocation_form_async(rev_req, client=ac)
        assert len(revoked) == 1

    anyio.run(_run_async)


def test_async_providers_revocation_refresh_and_validation_edges() -> None:
    with pytest.raises(ValueError, match="client_id"):
        OAuth2PkceConfig(
            authorization_endpoint="https://idp.example.com/auth",
            token_endpoint="https://idp.example.com/token",
            client_id=" ",
            redirect_uri="http://localhost/cb",
        )
    with pytest.raises(ValueError, match="redirect_uri"):
        OAuth2PkceConfig(
            authorization_endpoint="https://idp.example.com/auth",
            token_endpoint="https://idp.example.com/token",
            client_id="app",
            redirect_uri=" ",
        )
    with pytest.raises(ValueError, match="client_id"):
        DeviceCodeConfig(
            device_authorization_endpoint="https://idp.example.com/device",
            token_endpoint="https://idp.example.com/token",
            client_id="",
        )

    revoked: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        form = _form_params(request)
        if str(request.url).endswith("/revoke"):
            revoked.append(form)
            return httpx.Response(200)
        if str(request.url).endswith("/device"):
            return httpx.Response(200, json={"device_code": "dc", "user_code": "UC", "verification_uri": "https://idp.example.com/v", "expires_in": 60})
        return httpx.Response(200, json={"access_token": "tok-x", "refresh_token": "ref-x", "expires_in": 3600})

    # Sync PKCE + DeviceCode edges
    pkce_cfg = OAuth2PkceConfig(
        authorization_endpoint="https://idp.example.com/auth",
        token_endpoint="https://idp.example.com/token",
        revocation_endpoint="https://idp.example.com/revoke",
        client_id="app",
        client_secret="sec",
        redirect_uri="http://localhost/cb",
        additional_parameters={"acr_values": "urn:mfa"},
    )
    with httpx.Client(transport=httpx.MockTransport(handler)) as c:
        pkce = OAuth2PkceAuthProvider(pkce_cfg, client=c)
        assert "sec" not in repr(pkce)
        req = pkce.build_authorization_request()
        with pytest.raises(OAuthError, match="state_mismatch"):
            pkce.exchange_code("c1", req, received_state="wrong")
        with pytest.raises(ValueError, match="non-empty"):
            pkce.exchange_code("  ", req)

        dev_cfg = DeviceCodeConfig(
            device_authorization_endpoint="https://idp.example.com/device",
            token_endpoint="https://idp.example.com/token",
            revocation_endpoint="https://idp.example.com/revoke",
            client_id="cli",
            client_secret="dsec",
            scopes=("openid",),
            audience="https://api.honua.example",
            additional_parameters={"x": "1"},
        )
        dev = DeviceCodeAuthProvider(dev_cfg, client=c)
        assert "dsec" not in repr(dev)
        with pytest.raises(OAuthError, match="interaction_required"):
            dev.get_token()
        auth = dev.start_device_authorization()
        dev.poll_for_token(auth)
        dev.revoke()

    # Invalid device auth payload
    with httpx.Client(
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={"user_code": "only"}))
    ) as c:
        dev_bad = DeviceCodeAuthProvider(
            DeviceCodeConfig(
                device_authorization_endpoint="https://idp.example.com/device",
                token_endpoint="https://idp.example.com/token",
                client_id="cli",
            ),
            client=c,
        )
        with pytest.raises(OAuthError, match="invalid_response"):
            dev_bad.start_device_authorization()

    async def _run_async() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as ac:
            cc_cfg = ClientCredentialsConfig(
                token_endpoint="https://idp.example.com/token",
                revocation_endpoint="https://idp.example.com/revoke",
                client_id="svc",
                client_secret="csec",
            )
            cc = AsyncClientCredentialsAuthProvider(cc_cfg, client=ac)
            await cc.refresh()
            await cc.revoke()

            apkce = AsyncOAuth2PkceAuthProvider(pkce_cfg, client=ac)
            assert "sec" not in repr(apkce)
            with pytest.raises(OAuthError, match="interaction_required"):
                await apkce.get_token()
            req = apkce.build_authorization_request()
            with pytest.raises(OAuthError, match="state_mismatch"):
                await apkce.exchange_code("c1", req, received_state="bad")
            await apkce.exchange_code("c1", req, received_state=req.state)
            await apkce.revoke()

            adev = AsyncDeviceCodeAuthProvider(dev_cfg, client=ac)
            assert "dsec" not in repr(adev)
            with pytest.raises(OAuthError, match="interaction_required"):
                await adev.get_token()
            d_auth = await adev.start_device_authorization()
            await adev.poll_for_token(d_auth)
            assert await adev.auth_headers_async() == {"Authorization": "Bearer tok-x"}
            await adev.refresh()
            await adev.revoke()

    anyio.run(_run_async)
    assert len(revoked) >= 4
