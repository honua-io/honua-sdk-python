"""Unit tests for sync and async OAuth2 Device Authorization Grant (RFC 8628) providers."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs

import anyio
import httpx
import pytest

from honua_sdk import HonuaClient
from honua_sdk.auth import (
    AsyncDeviceCodeAuthProvider,
    DeviceAuthorization,
    DeviceCodeAuthProvider,
    DeviceCodeConfig,
    OAuthError,
)


def _form_params(request: httpx.Request) -> dict[str, str]:
    parsed = parse_qs(request.content.decode("utf-8"), keep_blank_values=True)
    return {key: values[0] for key, values in parsed.items()}


def _device_config() -> DeviceCodeConfig:
    return DeviceCodeConfig(
        device_authorization_endpoint="https://idp.example.com/device",
        token_endpoint="https://idp.example.com/token",
        revocation_endpoint="https://idp.example.com/revoke",
        client_id="honua-cli",
        client_secret="cli-secret",
        scopes=("openid", "geodata:read"),
        audience="https://api.honua.example",
        additional_parameters={"x": "1"},
    )


def _anchor(auth: DeviceAuthorization, now: datetime, expires_in: float) -> DeviceAuthorization:
    return DeviceAuthorization(
        device_code=auth.device_code,
        user_code=auth.user_code,
        verification_uri=auth.verification_uri,
        verification_uri_complete=auth.verification_uri_complete,
        expires_in=expires_in,
        interval=auth.interval,
        expires_at=now + timedelta(seconds=expires_in),
    )


def test_device_code_sync_polling_pending_slow_down_and_client_integration() -> None:
    poll_count = 0
    slept: list[float] = []
    now = datetime(2026, 6, 1, 12, 0, 0, tzinfo=UTC)

    def fake_sleep(seconds: float) -> None:
        nonlocal now
        slept.append(seconds)
        now = now + timedelta(seconds=seconds)

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal poll_count
        if str(request.url).endswith("/device"):
            return httpx.Response(200, json={"device_code": "secret-dc", "user_code": "ABCD-1234", "verification_uri": "https://idp.example.com/activate", "expires_in": 600, "interval": 5})
        if str(request.url).endswith("/revoke"):
            return httpx.Response(200)
        form = _form_params(request)
        if form.get("grant_type") == "refresh_token":
            return httpx.Response(200, json={"access_token": "dev-refreshed", "expires_in": 3600})
        poll_count += 1
        if poll_count == 1:
            return httpx.Response(400, json={"error": "authorization_pending"})
        if poll_count == 2:
            return httpx.Response(400, json={"error": "slow_down"})
        return httpx.Response(200, json={"access_token": "dev-1", "refresh_token": "dev-r1", "expires_in": 3600})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        provider = DeviceCodeAuthProvider(_device_config(), client=client)
        assert "cli-secret" not in repr(provider)
        with pytest.raises(OAuthError, match="interaction_required"):
            provider.get_token()
        auth = provider.start_device_authorization()
        assert "secret-dc" not in repr(auth)
        token = provider.poll_for_token(_anchor(auth, now, 600), sleep=fake_sleep, clock=lambda: now)
        assert token.access_token == "dev-1"
        assert slept == [5.0, 10.0]
        assert provider.refresh().access_token == "dev-refreshed"
        with HonuaClient(
            "https://honua.example.com",
            auth_provider=provider,
            transport=httpx.MockTransport(lambda req: httpx.Response(200, json={"auth": req.headers["Authorization"]})),
        ) as sdk:
            assert sdk._request_json("GET", "/health")["auth"] == "Bearer dev-refreshed"
        provider.revoke()


def test_device_code_async_slow_down_expiry_and_access_denied() -> None:
    slept: list[float] = []
    now = datetime(2026, 6, 1, 12, 0, 0, tzinfo=UTC)
    step = 0

    async def fake_sleep(seconds: float) -> None:
        nonlocal now
        slept.append(seconds)
        now = now + timedelta(seconds=seconds)

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal step
        if str(request.url).endswith("/device"):
            return httpx.Response(200, json={"device_code": "dc-a", "user_code": "WXYZ", "verification_uri": "https://idp.example.com/v", "expires_in": 12, "interval": 5})
        step += 1
        if step == 1:
            return httpx.Response(400, json={"error": "slow_down"})
        if step == 2:
            return httpx.Response(400, json={"error": "authorization_pending"})
        return httpx.Response(400, json={"error": "access_denied", "error_description": "Denied"})

    async def _run() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as aclient:
            provider = AsyncDeviceCodeAuthProvider(_device_config(), client=aclient)
            auth = await provider.start_device_authorization()
            with pytest.raises(OAuthError, match="expired_token"):
                await provider.poll_for_token(_anchor(auth, now, 12), sleep=fake_sleep, clock=lambda: now)
            assert slept == [10.0, 2.0]
            slept.clear()
            with pytest.raises(OAuthError, match="access_denied"):
                await provider.poll_for_token(_anchor(auth, now, 60), sleep=fake_sleep, clock=lambda: now)
            assert slept == []

    anyio.run(_run)


def test_device_code_async_success_refresh_and_revocation() -> None:
    revoked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        form = _form_params(request)
        if str(request.url).endswith("/device"):
            return httpx.Response(200, json={"device_code": "dc-ok", "user_code": "OK", "verification_uri": "https://idp.example.com/v", "expires_in": 60})
        if str(request.url).endswith("/revoke"):
            revoked.append(form["token"])
            return httpx.Response(200)
        return httpx.Response(200, json={"access_token": "tok-ok", "refresh_token": "ref-ok", "expires_in": 3600})

    async def _run() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as ac:
            provider = AsyncDeviceCodeAuthProvider(_device_config(), client=ac)
            assert "cli-secret" not in repr(provider)
            with pytest.raises(OAuthError, match="interaction_required"):
                await provider.get_token()
            auth = await provider.start_device_authorization()
            await provider.poll_for_token(auth)
            assert await provider.auth_headers_async() == {"Authorization": "Bearer tok-ok"}
            assert (await provider.refresh()).access_token == "tok-ok"
            await provider.revoke()

    anyio.run(_run)
    assert revoked == ["ref-ok"]


def test_device_code_validation_and_malformed_response() -> None:
    with pytest.raises(ValueError, match="plain HTTP"):
        DeviceCodeConfig(device_authorization_endpoint="http://idp.example.com/device", token_endpoint="https://idp.example.com/token", client_id="cli")
    with pytest.raises(ValueError, match="plain HTTP"):
        DeviceCodeConfig(device_authorization_endpoint="https://idp.example.com/device", token_endpoint="http://idp.example.com/token", client_id="cli")
    with pytest.raises(ValueError, match="client_id"):
        DeviceCodeConfig(device_authorization_endpoint="https://idp.example.com/device", token_endpoint="https://idp.example.com/token", client_id="")

    bad = httpx.MockTransport(lambda _r: httpx.Response(200, json={"user_code": "missing-fields"}))
    with httpx.Client(transport=bad) as c, pytest.raises(OAuthError, match="invalid_response"):
        DeviceCodeAuthProvider(_device_config(), client=c).start_device_authorization()
