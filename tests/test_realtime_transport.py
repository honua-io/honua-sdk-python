"""Unit tests for FeatureStream URL security, lazy websockets loader, and handshake errors."""

from __future__ import annotations

import importlib
from types import SimpleNamespace
from typing import Any

import anyio
import pytest

from honua_sdk.auth import StaticAuthProvider
from honua_sdk.realtime import (
    FeatureStreamConfig,
    FeatureStreamError,
    WebSocketClosedError,
    WebSocketConnectRequest,
    WebSocketHandshakeError,
    resolve_stream_endpoints,
)
from honua_sdk.realtime._transport import default_websocket_connect


def test_resolve_stream_endpoints_and_cleartext_credential_policy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HONUA_ALLOW_INSECURE_HTTP", raising=False)
    ep = resolve_stream_endpoints("https://maps.example.com/honua", credential_mode="authenticated")
    assert ep.websocket_base_url == "wss://maps.example.com/honua/api/v1/streaming/features"
    assert ep.capabilities_url == "https://maps.example.com/honua/api/v1/streaming/features/capabilities"

    already = resolve_stream_endpoints("wss://maps.example.com/api/v1/streaming/features")
    assert already.websocket_base_url == "wss://maps.example.com/api/v1/streaming/features"

    for host in ("http://localhost:8080", "ws://127.0.0.1:8080", "ws://[::1]:8080"):
        assert resolve_stream_endpoints(host, credential_mode="authenticated").websocket_base_url.startswith("ws://")
    assert resolve_stream_endpoints("http://maps.example.com", credential_mode="anonymous").websocket_base_url == (
        "ws://maps.example.com/api/v1/streaming/features"
    )

    for bad in ("http://maps.example.com", "ws://maps.example.com"):
        with pytest.raises(ValueError, match="cleartext"):
            FeatureStreamConfig(base_url=bad, api_key="secret-key")
        with pytest.raises(ValueError, match="cleartext"):
            FeatureStreamConfig(base_url=bad, auth_provider=StaticAuthProvider({"Authorization": "Bearer tok"}))

    opted = FeatureStreamConfig(base_url="ws://maps.example.com", api_key="secret-key", allow_insecure_http=True)
    assert "secret-key" not in repr(opted)
    monkeypatch.setenv("HONUA_ALLOW_INSECURE_HTTP", "1")
    assert resolve_stream_endpoints("ws://maps.example.com", credential_mode="authenticated").websocket_base_url.startswith("ws://")

    for invalid, msg in (("wss://u:p@maps.example.com", "userinfo"), ("ftp://maps.example.com", "http://"), ("   ", "non-empty")):
        with pytest.raises(ValueError, match=msg):
            resolve_stream_endpoints(invalid)


def test_default_websocket_connect_missing_dependency(monkeypatch: pytest.MonkeyPatch) -> None:
    real_import = importlib.import_module

    def missing_import(name: str, package: str | None = None) -> Any:
        if name.startswith("websockets"):
            raise ModuleNotFoundError("No module named 'websockets'")
        return real_import(name, package)

    monkeypatch.setattr(importlib, "import_module", missing_import)

    async def _run() -> None:
        with pytest.raises(FeatureStreamError, match=r"honua-sdk\[realtime\]"):
            await default_websocket_connect(WebSocketConnectRequest(url="wss://honua.example.com/api/v1/streaming/features"))

    anyio.run(_run)


class _FakeClosed(Exception):
    def __init__(self, code: int, reason: str) -> None:
        self.rcvd = SimpleNamespace(code=code, reason=reason)


class _FakeInvalidStatus(Exception):
    def __init__(self, status_code: int) -> None:
        self.response = SimpleNamespace(status_code=status_code)


class _FakeRawSocket:
    def __init__(self) -> None:
        self.sent: list[str] = []
        self.closed = False

    async def send(self, data: str) -> None:
        self.sent.append(data)

    async def recv(self) -> bytes:
        raise _FakeClosed(1012, "restart")

    async def close(self, code: int = 1000, reason: str = "") -> None:
        self.closed = True


def test_default_websocket_connect_modern_adapter_and_handshake_translation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_import = importlib.import_module
    mode = {"behavior": "ok"}
    raw_socket = _FakeRawSocket()
    seen: dict[str, Any] = {}

    async def fake_connect(url: str, **kwargs: Any) -> _FakeRawSocket:
        seen["kwargs"] = kwargs
        if mode["behavior"] == "503":
            raise _FakeInvalidStatus(503)
        if mode["behavior"] == "401":
            raise _FakeInvalidStatus(401)
        return raw_socket

    def stub_import(name: str, package: str | None = None) -> Any:
        if name == "websockets.exceptions":
            return SimpleNamespace(ConnectionClosed=_FakeClosed, InvalidStatus=_FakeInvalidStatus)
        if name == "websockets.asyncio.client":
            return SimpleNamespace(__name__="websockets.asyncio.client", connect=fake_connect)
        return real_import(name, package)

    monkeypatch.setattr(importlib, "import_module", stub_import)
    req = WebSocketConnectRequest(url="wss://honua.example.com/api/v1/streaming/features", headers={"Authorization": "Bearer abc"}, max_message_bytes=1024)

    async def _run() -> None:
        conn = await default_websocket_connect(req)
        assert seen["kwargs"]["additional_headers"] == {"Authorization": "Bearer abc"}
        await conn.send('{"type":"ping"}')
        with pytest.raises(WebSocketClosedError) as closed:
            await conn.recv()
        assert closed.value.code == 1012
        await conn.close()
        assert raw_socket.closed
        mode["behavior"] = "503"
        with pytest.raises(WebSocketHandshakeError) as e503:
            await default_websocket_connect(req)
        assert e503.value.status_code == 503 and e503.value.retryable is True
        mode["behavior"] = "401"
        with pytest.raises(WebSocketHandshakeError) as e401:
            await default_websocket_connect(req)
        assert e401.value.status_code == 401 and e401.value.retryable is False

    anyio.run(_run)


def test_default_websocket_connect_legacy_client_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    real_import = importlib.import_module

    class _LegacyClosed(Exception):
        code = 1006
        reason = "gone"

    class _LegacyInvalidStatusCode(Exception):
        status_code = 502

    class _LegacySocket:
        async def send(self, _data: str) -> None:
            raise _LegacyClosed()

        async def recv(self) -> bytearray:
            return bytearray(b'{"type":"heartbeat","timestamp":"t"}')

        async def close(self, code: int = 1000, reason: str = "") -> None:
            return None

    fail_first = {"flag": True}
    seen: dict[str, Any] = {}

    async def legacy_connect(_url: str, **kwargs: Any) -> _LegacySocket:
        seen["kwargs"] = kwargs
        if fail_first["flag"]:
            fail_first["flag"] = False
            raise _LegacyInvalidStatusCode()
        return _LegacySocket()

    def legacy_import(name: str, package: str | None = None) -> Any:
        if name == "websockets.exceptions":
            return SimpleNamespace(ConnectionClosed=_LegacyClosed, InvalidStatusCode=_LegacyInvalidStatusCode)
        if name == "websockets.asyncio.client":
            raise ModuleNotFoundError("no asyncio subpackage")
        if name == "websockets.client":
            return SimpleNamespace(__name__="websockets.client", connect=legacy_connect)
        return real_import(name, package)

    monkeypatch.setattr(importlib, "import_module", legacy_import)
    req = WebSocketConnectRequest(url="wss://honua.example.com/api/v1/streaming/features", headers={"X-API-Key": "k"})

    async def _run() -> None:
        with pytest.raises(WebSocketHandshakeError) as e502:
            await default_websocket_connect(req)
        assert e502.value.status_code == 502 and e502.value.retryable is True
        conn = await default_websocket_connect(req)
        assert seen["kwargs"]["extra_headers"] == {"X-API-Key": "k"}
        assert await conn.recv() == b'{"type":"heartbeat","timestamp":"t"}'
        with pytest.raises(WebSocketClosedError) as closed:
            await conn.send("x")
        assert closed.value.code == 1006

    anyio.run(_run)
