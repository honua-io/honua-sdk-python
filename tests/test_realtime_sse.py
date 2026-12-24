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
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, content=sse_payload)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        client = AsyncFeatureStreamClient(
            FeatureStreamConfig(
                base_url="https://demo.honua.io",
                transport="sse",
                subscription=SubscriptionFilter(service_id="parcels", layer_ids=(0,)),
                reconnect=ReconnectPolicy(enabled=False),
                http_client=http_client,
            )
        )
        await client.connect()
        assert client.active_transport == "sse"
        with pytest.raises(FeatureStreamError, match="unidirectional"):
            await client.ping()

        events = []
        with pytest.raises(FeatureStreamError, match="exhausted"):
            async for event in client:
                events.append(event)

    assert seen_requests[0].headers["accept"] == "text/event-stream"
    assert isinstance(events[0], StreamStatusEvent)
    assert isinstance(events[1], FeatureChangeEvent) and events[1].resume_cursor == "42"
    assert isinstance(events[2], HeartbeatEvent)


@pytest.mark.anyio
async def test_auto_mode_fallback_and_auth_rejection_guard() -> None:
    async def failing_ws(_request: WebSocketConnectRequest) -> None:  # type: ignore[return]
        raise WebSocketHandshakeError("HTTP 426", status_code=426, disposition="terminal")

    def sse_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            content=_sse_body('event: status\ndata: {"status":"connected","message":"sse"}\n\n'),
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(sse_handler)) as http_client:
        client = AsyncFeatureStreamClient(
            FeatureStreamConfig(
                base_url="https://demo.honua.io",
                transport="auto",
                connection_factory=failing_ws,  # type: ignore[arg-type]
                http_client=http_client,
            )
        )
        await client.connect()
        assert client.active_transport == "sse"
        await client.close()
        assert client.active_transport is None

    async def auth_rejected_ws(_request: WebSocketConnectRequest) -> None:  # type: ignore[return]
        raise WebSocketHandshakeError("HTTP 401", status_code=401, disposition="terminal")

    auth_client = AsyncFeatureStreamClient(
        FeatureStreamConfig(base_url="https://demo.honua.io", transport="auto", connection_factory=auth_rejected_ws)  # type: ignore[arg-type]
    )
    with pytest.raises(WebSocketHandshakeError, match="401"):
        await auth_client.connect()


@pytest.mark.anyio
async def test_sse_reconnect_last_event_id_and_owned_client_cleanup(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[httpx.Request] = []
    closed_owned: list[bool] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        cid = 100 if len(calls) == 1 else 101
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            content=_sse_body(f'id: {cid}\nevent: feature-change\ndata: {{"cursor":{cid},"objectId":1}}\n\n'),
        )

    real_async_client = httpx.AsyncClient

    class _TrackingAsyncClient(httpx.AsyncClient):
        def __init__(self, **kwargs: object) -> None:
            super().__init__(**{**kwargs, "transport": httpx.MockTransport(handler)})  # type: ignore[arg-type]

        async def aclose(self) -> None:
            closed_owned.append(True)
            await super().aclose()

    monkeypatch.setattr("honua_sdk.realtime._sse.httpx.AsyncClient", _TrackingAsyncClient)
    _ = real_async_client

    async def no_sleep(_delay: float) -> None:
        return None

    client = AsyncFeatureStreamClient(
        FeatureStreamConfig(
            base_url="https://demo.honua.io",
            transport="sse",
            reconnect=ReconnectPolicy(enabled=True, max_attempts=1, initial_delay_seconds=0.0),
            sleep=no_sleep,
        )
    )
    received = []
    async for event in client:
        received.append(event)
        if len(received) == 2:
            await client.close()

    assert calls[1].headers.get("last-event-id") == "100"
    # First owned client closed on stream exhaustion before reconnect; second closed on client.close()!
    assert len(closed_owned) == 2


@pytest.mark.anyio
async def test_sse_size_limit_and_handshake_errors() -> None:
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, headers={"Content-Type": "text/event-stream"}, content=b"data: " + b"x" * 256 + b"\n\n"))
    ) as http_client:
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

    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _r: httpx.Response(503, text="busy"))) as hc:
        c503 = AsyncFeatureStreamClient(FeatureStreamConfig(base_url="https://demo.honua.io", transport="sse", http_client=hc))
        with pytest.raises(WebSocketHandshakeError) as exc_info:
            await c503.connect()
        assert exc_info.value.retryable is True

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(302, headers={"Location": "/login"}))
    ) as hc_redir:
        c302 = AsyncFeatureStreamClient(
            FeatureStreamConfig(base_url="https://demo.honua.io", transport="sse", http_client=hc_redir)
        )
        with pytest.raises(WebSocketHandshakeError) as redir_exc:
            await c302.connect()
        assert redir_exc.value.status_code == 302 and redir_exc.value.retryable is False
        assert c302.is_connected is False

    endpoints = resolve_stream_endpoints("wss://demo.honua.io/subpath")
    assert endpoints.sse_base_url == "https://demo.honua.io/subpath/api/v1/streaming/features"
    with pytest.raises(ValueError, match="Unsupported transport mode"):
        FeatureStreamConfig(base_url="https://demo.honua.io", transport="grpc")  # type: ignore[arg-type]


class _DelayedSseStream(httpx.AsyncByteStream):
    async def __aiter__(self):  # type: ignore[no-untyped-def]
        import anyio

        await anyio.sleep(0.04)
        yield b'id: 9\nevent: feature-change\ndata: {"cursor":9,"objectId":5}\n\n'


@pytest.mark.anyio
async def test_sse_delayed_event_not_cancelled_by_heartbeat_ping_interval() -> None:
    def delayed_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            stream=_DelayedSseStream(),
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(delayed_handler)) as hc:
        client = AsyncFeatureStreamClient(
            FeatureStreamConfig(
                base_url="https://demo.honua.io",
                transport="sse",
                heartbeat_interval_seconds=0.01,
                heartbeat_timeout_seconds=0.25,
                reconnect=ReconnectPolicy(enabled=False),
                http_client=hc,
            )
        )
        received = []
        async for event in client:
            received.append(event)
            await client.close()
        assert len(received) == 1
        assert isinstance(received[0], FeatureChangeEvent) and received[0].resume_cursor == "9"


class _UnterminatedOversizedSseStream(httpx.AsyncByteStream):
    async def __aiter__(self):  # type: ignore[no-untyped-def]
        yield b"data: " + b"x" * 40
        yield b"x" * 40
        raise AssertionError("Should reject oversized SSE data line before reading subsequent chunks!")


@pytest.mark.anyio
async def test_sse_bounds_unterminated_chunked_line_before_newline() -> None:
    def handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            stream=_UnterminatedOversizedSseStream(),
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as hc:
        client = AsyncFeatureStreamClient(
            FeatureStreamConfig(
                base_url="https://demo.honua.io",
                transport="sse",
                max_message_bytes=64,
                reconnect=ReconnectPolicy(enabled=False),
                http_client=hc,
            )
        )
        with pytest.raises(FeatureStreamError, match="message-too-large"):
            async for _ in client:
                pass


class _CrossBoundaryMultiEventSseStream(httpx.AsyncByteStream):
    async def __aiter__(self):  # type: ignore[no-untyped-def]
        ev1 = b'{"type":"feature-change","cursor":1,"objectId":1}'  # 49 bytes <= 64
        ev2 = b'{"type":"feature-change","cursor":2,"objectId":2}'  # 49 bytes <= 64
        yield b"data: " + ev1
        yield b"\n\ndata: " + ev2 + b"\n\n"


@pytest.mark.anyio
async def test_sse_resets_byte_budget_across_event_boundaries_within_chunk() -> None:
    def handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            stream=_CrossBoundaryMultiEventSseStream(),
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as hc:
        client = AsyncFeatureStreamClient(
            FeatureStreamConfig(
                base_url="https://demo.honua.io",
                transport="sse",
                max_message_bytes=64,
                reconnect=ReconnectPolicy(enabled=False),
                http_client=hc,
            )
        )
        received = []
        async for event in client:
            received.append(event)
            if len(received) == 2:
                await client.close()
        assert [ev.resume_cursor for ev in received if isinstance(ev, FeatureChangeEvent)] == [
            "features:1",
            "features:2",
        ]


class _DroppingWsConnection:
    def __init__(self) -> None:
        self._sent: list[str] = []
        self._done = False

    async def send(self, data: str) -> None:
        self._sent.append(data)

    async def recv(self) -> str:
        if not self._done:
            self._done = True
            return '{"type":"feature-change","subscriptionId":"sub-1","resumeCursor":"cur-7","objectId":1}'
        from honua_sdk.realtime import WebSocketClosedError

        raise WebSocketClosedError(1006, "dropped")

    async def close(self, code: int = 1000, reason: str = "") -> None:
        del code, reason


@pytest.mark.anyio
async def test_auto_reconnect_sse_fallback_preserves_dynamic_subscription() -> None:
    sse_urls: list[str] = []
    ws_attempts = 0

    async def ws_factory(_req: object) -> _DroppingWsConnection:
        nonlocal ws_attempts
        ws_attempts += 1
        if ws_attempts == 1:
            return _DroppingWsConnection()
        raise WebSocketHandshakeError("ws unavailable", status_code=501, disposition="terminal")

    def sse_handler(req: httpx.Request) -> httpx.Response:
        sse_urls.append(str(req.url))
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            content=b'data: {"type":"feature-change","cursor":8,"resumeCursor":"cur-8","objectId":2}\n\n',
        )

    async def no_sleep(_d: float) -> None:
        return None

    async with httpx.AsyncClient(transport=httpx.MockTransport(sse_handler)) as hc:
        client = AsyncFeatureStreamClient(
            FeatureStreamConfig(
                base_url="https://demo.honua.io",
                transport="auto",
                connection_factory=ws_factory,  # type: ignore[arg-type]
                http_client=hc,
                reconnect=ReconnectPolicy(enabled=True, max_attempts=2, initial_delay_seconds=0.0),
                sleep=no_sleep,
            )
        )
        await client.connect()
        await client.subscribe(SubscriptionFilter(service_id="roads", layer_ids=(3,)), subscription_id="sub-1")
        seen = []
        async for ev in client:
            seen.append(ev)
            if len(seen) == 2:
                await client.close()

        assert len(sse_urls) == 1
        assert "serviceId=roads" in sse_urls[0]
        assert "layers=3" in sse_urls[0]
        assert "cursor=features%3A7" in sse_urls[0] or "cursor=cur-7" in sse_urls[0]
