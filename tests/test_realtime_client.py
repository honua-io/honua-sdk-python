"""Unit tests for AsyncFeatureStreamClient lifecycle, reconnect, heartbeats, and capabilities."""

from __future__ import annotations

import json
from collections import deque
from typing import Any
from urllib.parse import parse_qs, urlsplit

import anyio
import httpx
import pytest

from honua_sdk.auth import AsyncRefreshableBearerTokenProvider
from honua_sdk.errors import HonuaAuthError
from honua_sdk.realtime import (
    WS_CLOSE_NORMAL,
    WS_CLOSE_POLICY_VIOLATION,
    WS_CLOSE_SERVICE_RESTART,
    AsyncFeatureStreamClient,
    FeatureChangeEvent,
    FeatureStreamCapabilities,
    FeatureStreamConfig,
    FeatureStreamError,
    HeartbeatEvent,
    ReconnectPolicy,
    StreamResetEvent,
    StreamStatusEvent,
    SubscriptionFilter,
    WebSocketClosedError,
    WebSocketConnectRequest,
    WebSocketHandshakeError,
)


class _FakeWebSocket:
    def __init__(self, incoming: list[str | bytes | BaseException]) -> None:
        self._incoming: deque[str | bytes | BaseException] = deque(incoming)
        self.sent: list[str] = []
        self.closed_with: tuple[int, str] | None = None

    async def send(self, data: str) -> None:
        self.sent.append(data)

    async def recv(self) -> str | bytes:
        if not self._incoming:
            raise WebSocketClosedError(WS_CLOSE_NORMAL, "eof")
        item = self._incoming.popleft()
        if isinstance(item, BaseException):
            raise item
        return item

    async def close(self, code: int = WS_CLOSE_NORMAL, reason: str = "") -> None:
        self.closed_with = (code, reason)


def _change_frame(cursor: int, seq: int, sub_id: str | None = None) -> str:
    payload: dict[str, Any] = {
        "type": "feature-change",
        "eventId": f"e-{cursor}",
        "cursor": cursor,
        "resumeCursor": f"features:{cursor}",
        "sequence": seq,
        "timestamp": "2026-06-01T00:00:00Z",
        "serviceId": "default",
        "layerId": 1,
        "featureId": f"f-{cursor}",
        "objectId": cursor,
        "operation": "update",
        "protocol": "grpc",
        "requestId": f"r-{cursor}",
    }
    if sub_id:
        payload["subscriptionId"] = sub_id
    return json.dumps(payload)


def _capabilities_payload() -> dict[str, Any]:
    return {
        "success": True,
        "data": {
            "enabled": True,
            "edition": "Pro",
            "minimumEdition": "Pro",
            "transports": ["websocket", "sse"],
            "filterFamilies": ["layer", "bbox", "attribute", "temporal"],
            "replaySupported": True,
            "cursorRetentionLimit": 10000,
            "heartbeatIntervalSeconds": 30.0,
            "maxConcurrentSessions": 256,
            "deleteBeforeImages": True,
            "modes": ["delta", "snapshot", "snapshot-then-delta"],
            "subscriptionSequence": True,
            "maxSnapshotFeatures": 5000,
            "maxSnapshotScanRows": 20000,
            "maxSnapshotBytes": 4194304,
            "serverVersion": "2026.2.0",
            "deploymentRevision": "abc123",
            "layers": [
                {
                    "layerId": 1,
                    "name": "parcels",
                    "canSubscribe": True,
                    "canCompleteBaseline": True,
                    "supportsSpatialFilters": True,
                    "supportsTemporalFilters": False,
                    "temporalFields": None,
                    "crs": "EPSG:4326",
                }
            ],
        },
    }


def _build_reconnect_factory(
    requests: list[WebSocketConnectRequest],
    sockets: list[_FakeWebSocket],
) -> Any:
    async def factory(req: WebSocketConnectRequest) -> _FakeWebSocket:
        requests.append(req)
        if len(requests) == 1:
            sock = _FakeWebSocket([
                json.dumps({"type": "status", "status": "connected", "message": "hi", "sessionId": "sess-1"}),
                _change_frame(42, 1),
                _change_frame(50, 2, sub_id="dyn-sub"),
                WebSocketClosedError(WS_CLOSE_SERVICE_RESTART, "restarting"),
            ])
            sockets.append(sock)
            return sock
        if len(requests) == 2:
            raise WebSocketHandshakeError("HTTP 503", status_code=503, disposition="retryable")
        sock = _FakeWebSocket([
            json.dumps({"type": "reset", "reason": "retention", "head": "features:88"}),
            json.dumps({"type": "heartbeat", "timestamp": "2026-06-01T00:01:00Z"}),
        ])
        sockets.append(sock)
        return sock

    return factory


def test_stream_client_reconnect_backoff_handshake_503_resume_and_dynamic_replay() -> None:
    requests: list[WebSocketConnectRequest] = []
    sockets: list[_FakeWebSocket] = []
    sleeps: list[float] = []
    token_counter = 0

    async def next_token() -> dict[str, Any]:
        nonlocal token_counter
        token_counter += 1
        return {"access_token": f"tok-{token_counter}", "expires_in": 0}

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    async def _run() -> None:
        config = FeatureStreamConfig(
            base_url="https://honua.example.com",
            subscription=SubscriptionFilter(service_id="default", layer_ids=(1,)),
            client_label="py-sdk-test",
            auth_provider=AsyncRefreshableBearerTokenProvider(next_token, refresh_window_seconds=60),
            heartbeat_interval_seconds=None,
            heartbeat_timeout_seconds=None,
            reconnect=ReconnectPolicy(max_attempts=3, initial_delay_seconds=0.25, max_delay_seconds=2.0, jitter_ratio=0.0),
            connection_factory=_build_reconnect_factory(requests, sockets),
            sleep=fake_sleep,
        )
        async with AsyncFeatureStreamClient(config) as stream:
            assert await stream.subscribe(SubscriptionFilter(service_id="default", layer_ids=(2,)), subscription_id="dyn-sub") == "dyn-sub"
            await stream.ping()
            events = [ev async for ev in stream]
            assert stream.session_id == "sess-1" and stream.last_resume_cursor == "features:88" and stream.last_sequence == 2
        assert not stream.is_connected and len(events) == 5
        assert isinstance(events[0], StreamStatusEvent) and isinstance(events[1], FeatureChangeEvent)
        assert isinstance(events[3], StreamResetEvent) and isinstance(events[4], HeartbeatEvent)

    anyio.run(_run)
    assert sleeps == [0.25, 0.5]
    assert [r.headers["Authorization"] for r in requests] == ["Bearer tok-1", "Bearer tok-2", "Bearer tok-3"]
    assert parse_qs(urlsplit(requests[2].url).query)["cursor"] == ["features:42"]
    assert [json.loads(f) for f in sockets[1].sent] == [
        {"type": "subscribe", "subscriptionId": "dyn-sub", "serviceId": "default", "layers": [2], "cursor": "features:50"}
    ]


def test_stream_client_heartbeat_ping_and_liveness_timeout() -> None:
    sent_pings: list[str] = []

    class _SilentSocket(_FakeWebSocket):
        async def send(self, data: str) -> None:
            sent_pings.append(data)

        async def recv(self) -> str | bytes:
            await anyio.sleep(10.0)
            return ""

    async def make_silent(_req: WebSocketConnectRequest) -> _SilentSocket:
        return _SilentSocket([])

    async def _run() -> None:
        config = FeatureStreamConfig(
            base_url="wss://honua.example.com",
            heartbeat_interval_seconds=0.02,
            heartbeat_timeout_seconds=0.05,
            reconnect=ReconnectPolicy(enabled=False),
            connection_factory=make_silent,
        )
        async with AsyncFeatureStreamClient(config) as stream:
            with pytest.raises(FeatureStreamError, match="disconnected"):
                async for _ in stream:
                    pass

    anyio.run(_run)
    assert any(json.loads(msg) == {"type": "ping"} for msg in sent_pings)


def test_stream_client_policy_violation_permanent_handshake_and_frame_limits() -> None:
    async def _run() -> None:
        sock = _FakeWebSocket([WebSocketClosedError(WS_CLOSE_POLICY_VIOLATION, "revoked")])
        config = FeatureStreamConfig(
            base_url="wss://honua.example.com",
            max_control_frame_bytes=32,
            heartbeat_interval_seconds=None,
            heartbeat_timeout_seconds=None,
            reconnect=ReconnectPolicy(max_attempts=5),
            connection_factory=lambda _r: _return_sock(sock),
        )
        async with AsyncFeatureStreamClient(config) as stream:
            with pytest.raises(FeatureStreamError, match="control-frame-too-large"):
                await stream.subscribe(SubscriptionFilter(service_id="default", filter="a = 'longer than 32 bytes filter'"))
            with pytest.raises(FeatureStreamError, match="policy-violation"):
                async for _ in stream:
                    pass

        attempts = 0

        async def reject_401(_req: WebSocketConnectRequest) -> _FakeWebSocket:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                return _FakeWebSocket([OSError("drop")])
            raise WebSocketHandshakeError("HTTP 401", status_code=401, disposition="terminal")

        async def no_sleep(_d: float) -> None:
            return None

        perm = AsyncFeatureStreamClient(
            FeatureStreamConfig(
                base_url="wss://honua.example.com",
                heartbeat_interval_seconds=None,
                heartbeat_timeout_seconds=None,
                reconnect=ReconnectPolicy(max_attempts=5, initial_delay_seconds=0.0, max_delay_seconds=0.0),
                connection_factory=reject_401,
                sleep=no_sleep,
            )
        )
        with pytest.raises(WebSocketHandshakeError, match="401"):
            async for _ in perm:
                pass
        assert attempts == 2

    anyio.run(_run)


async def _return_sock(sock: _FakeWebSocket) -> _FakeWebSocket:
    return sock


def test_stream_client_snapshots_reconnect_exhaustion_and_not_connected() -> None:
    async def _run() -> None:
        with pytest.raises(FeatureStreamError, match="not-connected"):
            await AsyncFeatureStreamClient(FeatureStreamConfig(base_url="wss://honua.example.com")).ping()

        snap_sock = _FakeWebSocket([
            json.dumps({"type": "snapshot-begin", "snapshotId": "s1", "subscriptionId": "default", "sequence": 1, "cursor": 10, "reason": "initial", "layerIds": [1]}),
            json.dumps({"type": "snapshot-end", "snapshotId": "s1", "subscriptionId": "default", "sequence": 2, "cursor": 10, "resumeCursor": "features:10", "featureCount": 0, "complete": True}),
        ])
        async with AsyncFeatureStreamClient(
            FeatureStreamConfig(base_url="wss://honua.example.com", client_label="snap", heartbeat_interval_seconds=None, heartbeat_timeout_seconds=None, connection_factory=lambda _r: _return_sock(snap_sock))
        ) as stream:
            assert len([ev async for ev in stream]) == 2
            assert stream.last_resume_cursor == "features:10" and stream.last_sequence == 2

        attempts = 0

        async def fail_reconnect(_req: WebSocketConnectRequest) -> _FakeWebSocket:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                return _FakeWebSocket([OSError("drop")])
            raise OSError("still down")

        async def no_sleep(_d: float) -> None:
            return None

        exhausted = AsyncFeatureStreamClient(
            FeatureStreamConfig(
                base_url="wss://honua.example.com",
                heartbeat_interval_seconds=None,
                heartbeat_timeout_seconds=None,
                reconnect=ReconnectPolicy(max_attempts=2, initial_delay_seconds=0.0, max_delay_seconds=0.0),
                connection_factory=fail_reconnect,
                sleep=no_sleep,
            )
        )
        with pytest.raises(FeatureStreamError, match="reconnect-failed"):
            async for _ in exhausted:
                pass
        assert attempts == 3

    anyio.run(_run)


def test_stream_client_unsubscribe_and_capabilities() -> None:
    def caps_handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["X-API-Key"] == "k-123"
        if "unauthorized" in str(request.url):
            return httpx.Response(401, json={"error": "denied"})
        if "bad-json" in str(request.url):
            return httpx.Response(200, json=["not-an-object"])
        if "boom" in str(request.url):
            raise httpx.ConnectError("down")
        return httpx.Response(200, json=_capabilities_payload())

    async def _run() -> None:
        sock = _FakeWebSocket([])
        async with httpx.AsyncClient(transport=httpx.MockTransport(caps_handler)) as http_client:
            config = FeatureStreamConfig(base_url="https://honua.example.com", api_key="k-123", connection_factory=lambda _r: _return_sock(sock), http_client=http_client)
            async with AsyncFeatureStreamClient(config) as stream:
                assert "k-123" not in repr(stream)
                await stream.subscribe(SubscriptionFilter(layer_ids=(1,)), subscription_id="s1")
                assert "s1" in stream.active_subscriptions
                await stream.unsubscribe("s1")
                assert "s1" not in stream.active_subscriptions and json.loads(sock.sent[-1]) == {"type": "unsubscribe", "subscriptionId": "s1"}
                caps = await stream.get_capabilities()
                assert isinstance(caps, FeatureStreamCapabilities) and caps.enabled and caps.layers[0].name == "parcels"

            for url, exc_type in (("https://unauthorized.example.com", HonuaAuthError), ("https://bad-json.example.com", FeatureStreamError), ("https://boom.example.com", FeatureStreamError)):
                client = AsyncFeatureStreamClient(FeatureStreamConfig(base_url=url, api_key="k-123", http_client=http_client))
                with pytest.raises(exc_type):
                    await client.get_capabilities()

    anyio.run(_run)
