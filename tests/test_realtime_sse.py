"""Tests for SSE fallback transport on AsyncFeatureStreamClient."""

from __future__ import annotations

import httpx
import pytest

from honua_sdk.realtime import (
    AsyncFeatureStreamClient,
    FeatureChangeEvent,
    FeatureStreamConfig,
    FeatureStreamError,
    HeartbeatEvent,
    ReconnectPolicy,
    StreamStatusEvent,
    SubscriptionFilter,
    WebSocketConnectRequest,
    WebSocketHandshakeError,
    resolve_stream_endpoints,
)


def _sse_body(*chunks: str) -> bytes:
    return "".join(chunks).encode("utf-8")


@pytest.mark.anyio
async def test_sse_direct_mode_streams_events_and_tracks_cursor() -> None:
    seen_requests: list[httpx.Request] = []
    sse_payload = _sse_body(
        ": keep-alive comment\n\n",
        'event: status\ndata: {"status":"connected","message":"ok","sessionId":"sess-1"}\n\n',
        'id: 42\nevent: feature-change\ndata: {"eventId":"ev-1","cursor":42,"serviceId":"parcels","layerId":0,"featureId":"f-1","objectId":1,"operation":"update","protocol":"rest"}\n\n',
        'event: heartbeat\ndata: {"timestamp":"2026-12-03T00:00:00Z"}\n\n',
    )

    def handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append(request)
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            content=sse_payload,
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        config = FeatureStreamConfig(
            base_url="https://demo.honua.io",
            transport="sse",
            subscription=SubscriptionFilter(service_id="parcels", layer_ids=(0,)),
            reconnect=ReconnectPolicy(enabled=False),
            http_client=http_client,
        )
        client = AsyncFeatureStreamClient(config)
        await client.connect()
        assert client.active_transport == "sse"

        with pytest.raises(FeatureStreamError, match="unidirectional"):
            await client.ping()

        events = []
        with pytest.raises(FeatureStreamError, match="exhausted"):
            async for event in client:
                events.append(event)

    assert len(seen_requests) == 1
    assert seen_requests[0].headers["accept"] == "text/event-stream"
    assert seen_requests[0].url.path == "/api/v1/streaming/features"
    assert seen_requests[0].url.params["serviceId"] == "parcels"
    assert seen_requests[0].url.params["layers"] == "0"

    assert len(events) == 3
    assert isinstance(events[0], StreamStatusEvent)
    assert events[0].session_id == "sess-1"
    assert isinstance(events[1], FeatureChangeEvent)
    assert events[1].cursor == 42
    assert events[1].resume_cursor == "42"
    assert isinstance(events[2], HeartbeatEvent)
    assert client.session_id == "sess-1"
    assert client.last_resume_cursor == "42"


@pytest.mark.anyio
async def test_auto_mode_falls_back_to_sse_when_websocket_unavailable() -> None:
    ws_attempts = 0
    sse_attempts = 0

    async def failing_ws(request: WebSocketConnectRequest) -> None:  # type: ignore[return]
        nonlocal ws_attempts
        ws_attempts += 1
        raise WebSocketHandshakeError("HTTP 426", status_code=426, disposition="terminal")

    def sse_handler(request: httpx.Request) -> httpx.Response:
        nonlocal sse_attempts
        sse_attempts += 1
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            content=_sse_body(
                'event: status\ndata: {"status":"connected","message":"sse","sessionId":"sse-fallback"}\n\n',
            ),
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(sse_handler)) as http_client:
        config = FeatureStreamConfig(
            base_url="https://demo.honua.io",
            transport="auto",
            connection_factory=failing_ws,  # type: ignore[arg-type]
            http_client=http_client,
            reconnect=ReconnectPolicy(enabled=False),
        )
        client = AsyncFeatureStreamClient(config)
        await client.connect()
        assert ws_attempts == 1
        assert sse_attempts == 1
        assert client.active_transport == "sse"
        await client.close()
        assert client.active_transport is None


@pytest.mark.anyio
async def test_auto_mode_does_not_bypass_websocket_auth_rejection() -> None:
    async def auth_rejected_ws(request: WebSocketConnectRequest) -> None:  # type: ignore[return]
        del request
        raise WebSocketHandshakeError("HTTP 401", status_code=401, disposition="terminal")

    config = FeatureStreamConfig(
        base_url="https://demo.honua.io",
        transport="auto",
        connection_factory=auth_rejected_ws,  # type: ignore[arg-type]
    )
    client = AsyncFeatureStreamClient(config)
    with pytest.raises(WebSocketHandshakeError, match="401"):
        await client.connect()


@pytest.mark.anyio
async def test_sse_reconnect_sends_last_event_id_and_enforces_size_limit() -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                content=_sse_body(
                    'id: 100\nevent: feature-change\ndata: {"cursor":100,"objectId":1,"operation":"create"}\n\n'
                ),
            )
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            content=_sse_body(
                'id: 101\nevent: feature-change\ndata: {"cursor":101,"objectId":2,"operation":"update"}\n\n'
            ),
        )

    async def no_sleep(_delay: float) -> None:
        return None

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        config = FeatureStreamConfig(
            base_url="https://demo.honua.io",
            transport="sse",
            reconnect=ReconnectPolicy(enabled=True, max_attempts=1, initial_delay_seconds=0.0),
            http_client=http_client,
            sleep=no_sleep,
        )
        client = AsyncFeatureStreamClient(config)
        received = []
        async for event in client:
            received.append(event)
            if len(received) == 2:
                await client.close()

    assert len(calls) == 2
    assert calls[1].headers.get("last-event-id") == "100"
    assert calls[1].url.params.get("cursor") == "100"

    # Oversized SSE event triggers FeatureStreamError("message-too-large")
    def big_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            content=b"data: " + (b"x" * 256) + b"\n\n",
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(big_handler)) as http_client:
        client = AsyncFeatureStreamClient(
            FeatureStreamConfig(
                base_url="https://demo.honua.io",
                transport="sse",
                max_message_bytes=64,
                http_client=http_client,
                reconnect=ReconnectPolicy(enabled=False),
            )
        )
        with pytest.raises(FeatureStreamError, match="message-too-large"):
            async for _ in client:
                pass


def test_resolve_stream_endpoints_and_invalid_transport_validation() -> None:
    endpoints = resolve_stream_endpoints("wss://demo.honua.io/subpath")
    assert endpoints.websocket_base_url == "wss://demo.honua.io/subpath/api/v1/streaming/features"
    assert endpoints.sse_base_url == "https://demo.honua.io/subpath/api/v1/streaming/features"
    assert endpoints.capabilities_url == "https://demo.honua.io/subpath/api/v1/streaming/features/capabilities"

    with pytest.raises(ValueError, match="Unsupported transport mode"):
        FeatureStreamConfig(base_url="https://demo.honua.io", transport="grpc")  # type: ignore[arg-type]


@pytest.mark.anyio
async def test_sse_handshake_errors_and_trailing_event_flush() -> None:
    def err_503(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="busy")

    async with httpx.AsyncClient(transport=httpx.MockTransport(err_503)) as http_client:
        client = AsyncFeatureStreamClient(
            FeatureStreamConfig(base_url="https://demo.honua.io", transport="sse", http_client=http_client)
        )
        with pytest.raises(WebSocketHandshakeError) as exc_info:
            await client.connect()
        assert exc_info.value.status_code == 503
        assert exc_info.value.retryable is True

    def err_403(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(403, text="forbidden")

    async with httpx.AsyncClient(transport=httpx.MockTransport(err_403)) as http_client:
        client = AsyncFeatureStreamClient(
            FeatureStreamConfig(base_url="https://demo.honua.io", transport="sse", http_client=http_client)
        )
        with pytest.raises(WebSocketHandshakeError) as exc_info:
            await client.connect()
        assert exc_info.value.status_code == 403
        assert exc_info.value.retryable is False

    def net_timeout(req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timeout", request=req)

    async with httpx.AsyncClient(transport=httpx.MockTransport(net_timeout)) as http_client:
        client = AsyncFeatureStreamClient(
            FeatureStreamConfig(base_url="https://demo.honua.io", transport="sse", http_client=http_client)
        )
        with pytest.raises(TimeoutError):
            await client.connect()

    def connect_err(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=req)

    async with httpx.AsyncClient(transport=httpx.MockTransport(connect_err)) as http_client:
        client = AsyncFeatureStreamClient(
            FeatureStreamConfig(base_url="https://demo.honua.io", transport="sse", http_client=http_client)
        )
        with pytest.raises(WebSocketHandshakeError) as exc_info:
            await client.connect()
        assert exc_info.value.retryable is True

    # Trailing event with no final blank line still flushes cleanly
    def no_trailing_blank(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            content=b'event: heartbeat\ndata: {"timestamp":"2026-12-03T00:00:00Z"}',
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(no_trailing_blank)) as http_client:
        client = AsyncFeatureStreamClient(
            FeatureStreamConfig(
                base_url="https://demo.honua.io",
                transport="sse",
                http_client=http_client,
                reconnect=ReconnectPolicy(enabled=False),
            )
        )
        seen = []
        with pytest.raises(FeatureStreamError):
            async for ev in client:
                seen.append(ev)
        assert len(seen) == 1
        assert isinstance(seen[0], HeartbeatEvent)

