"""Unit tests for sync and async OAuth2 ClientCredentials auth providers."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import parse_qs

import anyio
import httpx
import pytest

from honua_sdk import AsyncHonuaClient
from honua_sdk.auth import (
    AsyncClientCredentialsAuthProvider,
    ClientCredentialsAuthProvider,
    ClientCredentialsConfig,
    OAuthError,
)


def _form_params(request: httpx.Request) -> dict[str, str]:
    parsed = parse_qs(request.content.decode("utf-8"), keep_blank_values=True)
    return {key: values[0] for key, values in parsed.items()}


def test_client_credentials_sync_single_flight_and_revocation() -> None:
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
        return httpx.Response(200, json={"access_token": f"cc-tok-{len(calls)}", "expires_in": 3600})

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
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = [pool.submit(lambda: provider.auth_headers()["Authorization"]) for _ in range(4)]
            release.set()
            assert [f.result() for f in futures] == ["Bearer cc-tok-1"] * 4
        assert len(calls) == 1
        assert calls[0]["scope"] == "geodata:read geodata:write"
        assert calls[0]["audience"] == "https://api.honua.example"
        assert calls[0]["resource"] == "urn:honua"

        refreshed = provider.refresh()
        assert refreshed.access_token == "cc-tok-2"
        assert "cc-tok-2" not in repr(refreshed)
        provider.revoke()
        assert revoked == [{"token": "cc-tok-2", "client_id": "svc-client", "client_secret": "super-secret-value"}]


def test_client_credentials_async_single_flight_and_401_refresh() -> None:
    token_calls = 0
    api_headers: list[str] = []

    def token_handler(_request: httpx.Request) -> httpx.Response:
        nonlocal token_calls
        token_calls += 1
        return httpx.Response(200, json={"access_token": f"async-cc-{token_calls}", "expires_in": 3600})

    def api_handler(request: httpx.Request) -> httpx.Response:
        api_headers.append(request.headers["Authorization"])
        return httpx.Response(401, json={"error": "expired"}) if len(api_headers) == 1 else httpx.Response(200, json={"ok": True})

    async def _run() -> None:
        config = ClientCredentialsConfig(
            token_endpoint="https://idp.example.com/token",
            revocation_endpoint="https://idp.example.com/revoke",
            client_id="async-svc",
            client_secret="hidden-secret",
        )
        async with httpx.AsyncClient(transport=httpx.MockTransport(token_handler)) as token_http:
            provider = AsyncClientCredentialsAuthProvider(config, client=token_http)
            assert "hidden-secret" not in repr(provider)
            results: list[str] = []

            async def worker() -> None:
                results.append((await provider.auth_headers_async())["Authorization"])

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
                assert await sdk_client._request_json("GET", "/ogc/features/collections") == {"ok": True}

            await provider.revoke()
            assert (await provider.get_token()).access_token == "async-cc-4"

    anyio.run(_run)
    assert api_headers == ["Bearer async-cc-1", "Bearer async-cc-2"]


def test_client_credentials_validation_and_error_redaction() -> None:
    with pytest.raises(ValueError, match="plain HTTP"):
        ClientCredentialsConfig(token_endpoint="http://idp.example.com/token", client_id="cid")
    with pytest.raises(ValueError, match="client_id"):
        ClientCredentialsConfig(token_endpoint="https://idp.example.com/token", client_id="  ")
    with pytest.raises(ValueError, match="refresh_window_seconds"):
        ClientCredentialsConfig(token_endpoint="https://idp.example.com/token", client_id="cid", refresh_window_seconds=4000)

    err_transport = httpx.MockTransport(
        lambda _r: httpx.Response(401, json={"error": "invalid_client", "error_description": "Denied"})
    )
    config = ClientCredentialsConfig(
        token_endpoint="http://localhost:8080/token",
        client_id="cid",
        client_secret="secret-not-in-error",
    )
    with httpx.Client(transport=err_transport) as client:
        provider = ClientCredentialsAuthProvider(config, client=client)
        with pytest.raises(OAuthError) as exc_info:
            provider.get_token()
        assert exc_info.value.error_code == "invalid_client"
        assert exc_info.value.status_code == 401
        assert "secret-not-in-error" not in str(exc_info.value)
