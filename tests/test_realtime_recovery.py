"""What a feature stream does when its server goes away, resets it, or keeps dropping it."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable, Sequence
from itertools import repeat
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from honua_sdk.realtime import (
    AsyncFeatureStreamClient,
    FeatureChangeEvent,
    FeatureStreamConfig,
    FeatureStreamError,
    ReconnectPolicy,
    SubscriptionFilter,
    WebSocketClosedError,
    WebSocketConnectRequest,
    WebSocketHandshakeError,
)
from honua_sdk.realtime import _client as stream_client

pytestmark = pytest.mark.anyio

_SERVER = "https://gis.example.test"
_STATUS = {"type": "status", "status": "connected", "message": "", "sessionId": "s"}


def _change(cursor: str, subscription_id: str | None = None) -> dict[str, Any]:
    change = {"type": "feature-change", "operation": "update", "layerId": 1, "objectId": 7, "resumeCursor": cursor}
    return change if subscription_id is None else {**change, "subscriptionId": subscription_id}


class _Socket:
    """Delivers its frames and then drops the connection."""

    def __init__(self, frames: Sequence[dict[str, Any]], close_code: int = 1006) -> None:
        self.sent: list[dict[str, Any]] = []
        self._frames = list(frames)
        self._close_code = close_code

    async def send(self, data: str) -> None:
        self.sent.append(json.loads(data))

    async def recv(self) -> str:
        if not self._frames:
            raise WebSocketClosedError(self._close_code)
        return json.dumps(self._frames.pop(0))

    async def close(self, code: int = 1000, reason: str = "") -> None:
        self._frames.clear()


class _Server:
    """Answers each connection attempt with the next of *answers* and records it."""

    def __init__(self, *answers: _Socket | Exception) -> None:
        self.requests: list[WebSocketConnectRequest] = []
        self.delays: list[float] = []
        self._answers = iter(answers)

    async def connect(self, request: WebSocketConnectRequest) -> _Socket:
        self.requests.append(request)
        answer = next(self._answers)
        if isinstance(answer, Exception):
            raise answer
        return answer

    async def sleep(self, delay: float) -> None:
        self.delays.append(delay)

    def stream(self, **options: Any) -> AsyncFeatureStreamClient:
        policy = ReconnectPolicy(max_attempts=3, initial_delay_seconds=0.5, jitter_ratio=0.0)
        config = {
            "heartbeat_interval_seconds": None,
            "heartbeat_timeout_seconds": None,
            "reconnect": policy,
            **options,
        }
        return AsyncFeatureStreamClient(
            FeatureStreamConfig(_SERVER, connection_factory=self.connect, sleep=self.sleep, **config)
        )


async def _cursors(stream: AsyncFeatureStreamClient) -> list[str | None]:
    return [event.resume_cursor async for event in stream if isinstance(event, FeatureChangeEvent)]


@pytest.mark.parametrize("outage", [OSError("refused"), WebSocketHandshakeError("down", disposition="retryable")])
async def test_two_subscriptions_outlast_an_outage_with_the_automatic_transport(outage: Exception) -> None:
    second = _Socket([_change("features:9", "a")], close_code=1000)
    server = _Server(_Socket([_STATUS]), outage, second)

    async with server.stream(transport="auto") as stream:
        await stream.subscribe(SubscriptionFilter(layer_ids=(1,)), subscription_id="a")
        await stream.subscribe(SubscriptionFilter(layer_ids=(2,)), subscription_id="b")

        assert await _cursors(stream) == ["features:9"]

    assert [frame["subscriptionId"] for frame in second.sent] == ["a", "b"]


async def test_two_subscriptions_report_the_lost_connection_when_the_attempts_run_out() -> None:
    server = _Server(_Socket([]), *repeat(OSError("refused"), 3))

    async with server.stream(transport="auto") as stream:
        await stream.subscribe(SubscriptionFilter(layer_ids=(1,)), subscription_id="a")
        await stream.subscribe(SubscriptionFilter(layer_ids=(2,)), subscription_id="b")
        with pytest.raises(FeatureStreamError) as failed:
            await _cursors(stream)

    assert failed.value.code == "reconnect-failed"


@pytest.mark.parametrize("head", ["features:88", ""])
async def test_a_reset_moves_every_subscription_to_the_new_start(head: str) -> None:
    second = _Socket([], close_code=1000)
    reset = {"type": "reset", "reason": "retention", "head": head}
    server = _Server(_Socket([_change("features:50", "a"), reset]), second)

    async with server.stream(subscription=SubscriptionFilter(layer_ids=(3,), cursor="features:1")) as stream:
        await stream.subscribe(SubscriptionFilter(layer_ids=(1,)), subscription_id="a")
        await stream.subscribe(SubscriptionFilter(layer_ids=(2,), cursor="features:2"), subscription_id="b")
        await _cursors(stream)
        assert stream.last_resume_cursor == (head or None)

    expected = [head] if head else [None]
    assert [frame.get("cursor") for frame in second.sent] == expected * 2
    query = parse_qs(urlsplit(server.requests[-1].url).query)
    assert query.get("cursor", [None]) == expected


async def test_a_server_that_accepts_and_drops_uses_up_the_attempts() -> None:
    server = _Server(*(_Socket([_STATUS]) for _ in range(9)))

    async with server.stream() as stream:
        with pytest.raises(FeatureStreamError) as failed:
            await _cursors(stream)

    assert failed.value.code == "disconnected"
    assert len(server.requests) == 4
    assert server.delays == [0.5, 1.0, 2.0]


async def test_a_connection_that_delivered_a_change_starts_a_new_count() -> None:
    changes = [f"features:{number}" for number in range(6)]
    server = _Server(*(_Socket([_STATUS, _change(cursor)]) for cursor in changes), _Socket([], close_code=1000))

    async with server.stream() as stream:
        assert await _cursors(stream) == changes

    assert server.delays == [0.5] * 6


async def test_a_quiet_connection_that_lasted_starts_a_new_count(monkeypatch: pytest.MonkeyPatch) -> None:
    minutes = iter(range(0, 6000, 60))
    monkeypatch.setattr(stream_client, "time", type("Clock", (), {"monotonic": lambda: next(minutes)}))
    server = _Server(*(_Socket([_STATUS]) for _ in range(6)), _Socket([], close_code=1000))

    async with server.stream() as stream:
        assert await _cursors(stream) == []

    assert server.delays == [0.5] * 6


def _event(cursor: str) -> bytes:
    return f"event: feature-change\ndata: {json.dumps(_change(cursor))}\n\n".encode()


class _Body(httpx.AsyncByteStream):
    def __init__(self, parts: Sequence[bytes]) -> None:
        self._parts = parts

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for part in self._parts:
            yield part


def _sse_server(bodies: Sequence[bytes], asked: list[str | None]) -> Callable[[httpx.Request], httpx.Response]:
    remaining = iter(bodies)

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(request.headers.get("Last-Event-ID"))
        body = next(remaining, None)
        return httpx.Response(404) if body is None else httpx.Response(200, stream=_Body([body]))

    return answer


@pytest.mark.parametrize("cut", [8, 40, -2, -1], ids=["in the type", "in the data", "after the data", "before the end"])
async def test_an_event_that_was_cut_off_is_asked_for_again(cut: int) -> None:
    asked: list[str | None] = []
    bodies = [_event("features:1") + _event("features:2")[:cut], _event("features:2")]
    transport = httpx.MockTransport(_sse_server(bodies, asked))
    async with httpx.AsyncClient(transport=transport) as http_client:
        stream = _Server().stream(transport="sse", http_client=http_client)

        received = [event async for event in _until_the_server_refuses(stream)]

    assert received == ["features:1", "features:2"]
    assert asked == [None, "features:1", "features:2"]


async def _until_the_server_refuses(stream: AsyncFeatureStreamClient) -> AsyncIterator[str | None]:
    with pytest.raises(WebSocketHandshakeError):
        async for event in stream:
            if isinstance(event, FeatureChangeEvent):
                yield event.resume_cursor
