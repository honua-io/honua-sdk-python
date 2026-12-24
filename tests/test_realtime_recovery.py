"""What a feature stream does when its server goes away, resets it, or keeps dropping it."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable, Sequence
from itertools import repeat
from typing import Any
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from _feature_stream_server import BASELINE_FAILED, CONNECTED, Socket, StreamServer, baseline, change, cursors_of, cut_short, failure, reset
from honua_sdk.realtime import (
    AsyncFeatureStreamClient,
    FeatureChangeEvent,
    FeatureStreamConfig,
    FeatureStreamError,
    ReconnectPolicy,
    SnapshotEndEvent,
    SubscriptionFilter,
    WebSocketClosedError,
    WebSocketConnectRequest,
    WebSocketHandshakeError,
)
from honua_sdk.realtime import _client as stream_client

pytestmark = pytest.mark.anyio

@pytest.mark.parametrize("outage", [OSError("refused"), WebSocketHandshakeError("down", disposition="retryable")])
async def test_two_subscriptions_outlast_an_outage_with_the_automatic_transport(outage: Exception) -> None:
    second = Socket([change("features:9", "a")], close_code=1000)
    server = StreamServer(Socket([CONNECTED]), outage, second)

    async with server.stream(transport="auto") as stream:
        await stream.subscribe(SubscriptionFilter(layer_ids=(1,)), subscription_id="a")
        await stream.subscribe(SubscriptionFilter(layer_ids=(2,)), subscription_id="b")

        assert await cursors_of(stream) == ["features:9"]

    assert [frame["subscriptionId"] for frame in second.sent] == ["a", "b"]


async def test_two_subscriptions_report_the_lost_connection_when_the_attempts_run_out() -> None:
    server = StreamServer(Socket([]), *repeat(OSError("refused"), 3))

    async with server.stream(transport="auto") as stream:
        await stream.subscribe(SubscriptionFilter(layer_ids=(1,)), subscription_id="a")
        await stream.subscribe(SubscriptionFilter(layer_ids=(2,)), subscription_id="b")
        with pytest.raises(FeatureStreamError) as failed:
            await cursors_of(stream)

    assert failed.value.code == "reconnect-failed"


async def _resumed_cursors(*frames: dict[str, Any], cursors: tuple[str, str | None]) -> list[str | None]:
    second = Socket([], close_code=1000)
    server = StreamServer(Socket(frames), second)
    async with server.stream(subscription=SubscriptionFilter(layer_ids=(3,), cursor="features:1")) as stream:
        for subscription_id, cursor in zip("ab", cursors, strict=True):
            await stream.subscribe(SubscriptionFilter(layer_ids=(1,), cursor=cursor), subscription_id=subscription_id)
        await cursors_of(stream)
    (own,) = parse_qs(urlsplit(server.requests[-1].url).query)["cursor"]
    return [own, *(frame.get("cursor") for frame in second.sent)]


@pytest.mark.parametrize("after_the_reset", [[], [baseline("begin", "a")]], ids=["at once", "in the baseline"])
async def test_a_reset_that_is_cut_off_loses_no_events(after_the_reset: list[dict[str, Any]]) -> None:
    resumed = await _resumed_cursors(reset(), *after_the_reset, cursors=("features:2", "features:50"))

    assert resumed == ["features:1", "features:2", "features:50"]


async def test_the_end_of_the_baseline_moves_only_its_subscription() -> None:
    end = {**baseline("end", "a"), "resumeCursor": "features:90"}

    resumed = await _resumed_cursors(
        reset(), baseline("begin", "a"), end, cursors=("features:2", "features:50")
    )

    assert resumed == ["features:1", "features:90", "features:50"]


_ROWS_LIMITED = "snapshot subscriptions cannot be combined with row-level security, bbox, attribute, or temporal filters."
_OUTSIDE_SOURCE = "snapshot subscriptions cannot be served for layer 1: it is published from a source outside the server."


def _whole_baseline(subscription_id: str, *, complete: bool) -> dict[str, Any]:
    """The single frame that a ``snapshot-then-delta`` subscription gets."""
    frame = {**baseline("end", subscription_id), "type": "snapshot", "featureCount": 0, "features": []}
    return {**frame, "complete": complete}


@pytest.mark.parametrize("subscription_id", ["a", "default"])
@pytest.mark.parametrize(
    "baseline", [cut_short, lambda name: [_whole_baseline(name, complete=False)]], ids=["streamed", "one frame"]
)
async def test_a_baseline_that_was_cut_short_starts_at_the_head(
    baseline: Callable[[str], list[dict[str, Any]]], subscription_id: str
) -> None:
    frames = [reset(), *baseline(subscription_id), failure(subscription_id)]

    resumed = await _resumed_cursors(*frames, cursors=("features:2", "features:50"))

    expected = {"default": "features:1", "a": "features:2", "b": "features:50", subscription_id: "features:100"}
    assert resumed == list(expected.values())


@pytest.mark.parametrize("begun", [[], [baseline("begin", "a")]], ids=["before the first frame", "in the baseline"])
async def test_a_baseline_that_failed_is_asked_for_again(begun: list[dict[str, Any]]) -> None:
    resumed = await _resumed_cursors(reset(), *begun, failure("a"), cursors=("features:2", "features:50"))

    assert resumed == ["features:1", "features:2", "features:50"]


@pytest.mark.parametrize("failed", [[], [_whole_baseline("b", complete=False)]], ids=["failed", "cut short"])
async def test_the_reset_of_another_subscription_does_not_skip_a_first_baseline(failed: list[dict[str, Any]]) -> None:
    end = {**_whole_baseline("a", complete=True), "resumeCursor": "features:90"}

    resumed = await _resumed_cursors(reset(), end, *failed, failure("b"), cursors=("features:2", None))

    assert resumed == ["features:1", "features:90", None]


async def test_a_later_error_does_not_move_a_cursor_back() -> None:
    changes = [change("features:500"), change("features:600", "a")]
    errors = [{"type": "error", "code": "invalid-message", "message": ""}, failure("a"), failure("default")]

    resumed = await _resumed_cursors(reset(), *changes, *errors, cursors=("features:2", "features:50"))

    assert resumed == ["features:500", "features:600", "features:50"]


async def test_an_unrelated_error_does_not_move_a_cursor() -> None:
    error = {"type": "error", "code": "session-closed", "message": "", "subscriptionId": "b"}

    resumed = await _resumed_cursors(reset(), error, cursors=("features:2", "features:50"))

    assert resumed == ["features:1", "features:2", "features:50"]


@pytest.mark.parametrize("transport", ["websocket", "sse"])
@pytest.mark.parametrize(
    ("wanted", "answer"),
    [
        ({}, [failure("default")]),
        ({"layer_ids": (1,), "filter": "a = 1"}, [failure("default")]),
        ({"layer_ids": (1,)}, [failure("default", _ROWS_LIMITED)]),
        ({"layer_ids": (1,)}, [failure("default", _OUTSIDE_SOURCE)]),
        ({"layer_ids": (1,)}, [*cut_short("default"), failure("default")]),
    ],
    ids=["no layers", "filter", "limited rows", "outside source", "cut short"],
)
async def test_a_subscription_without_a_baseline_is_not_asked_for_twice(
    transport: Any, wanted: dict[str, Any], answer: list[dict[str, Any]]
) -> None:
    frames = [CONNECTED, reset(), *answer]
    asked: list[str | None] = []
    body = "".join(f"event: {frame['type']}\ndata: {json.dumps(frame)}\n\n" for frame in frames).encode()
    server = StreamServer(Socket(frames), Socket([], close_code=1000))
    subscription = SubscriptionFilter(**wanted, cursor="features:1")

    async with httpx.AsyncClient(transport=httpx.MockTransport(_sse_server([body], asked))) as http_client:
        stream = server.stream(transport=transport, http_client=http_client, subscription=subscription)
        if transport == "sse":
            assert [cursor async for cursor in _until_the_server_refuses(stream)] == []
        else:
            await cursors_of(stream)
            asked = [parse_qs(urlsplit(request.url).query)["cursor"][0] for request in server.requests]

    assert asked == ["features:1", "features:100"]


async def test_a_baseline_that_is_always_cut_short_uses_up_the_attempts() -> None:
    server = StreamServer(*(Socket([CONNECTED, *cut_short("default")]) for _ in range(9)))

    async with server.stream(subscription=SubscriptionFilter(layer_ids=(1,), cursor="features:1")) as stream:
        with pytest.raises(FeatureStreamError) as failed:
            await cursors_of(stream)

    assert (failed.value.code, len(server.requests)) == ("disconnected", 4)


async def test_a_cursor_without_a_family_is_replaced_by_the_head() -> None:
    resumed = await _resumed_cursors(reset("cursor-epoch"), cursors=("2", "features:50"))

    assert resumed == ["features:1", "features:100", "features:50"]


async def test_a_connection_with_a_heartbeat_starts_a_new_count() -> None:
    heartbeat = {"type": "heartbeat", "timestamp": ""}
    server = StreamServer(*(Socket([CONNECTED, heartbeat]) for _ in range(6)), Socket([], close_code=1000))

    async with server.stream() as stream:
        await cursors_of(stream)

    assert server.delays == [0.5] * 6


async def test_a_server_that_accepts_and_drops_uses_up_the_attempts() -> None:
    server = StreamServer(*(Socket([CONNECTED]) for _ in range(9)))

    async with server.stream() as stream:
        with pytest.raises(FeatureStreamError) as failed:
            await cursors_of(stream)

    assert failed.value.code == "disconnected"
    assert len(server.requests) == 4
    assert server.delays == [0.5, 1.0, 2.0]


async def test_a_connection_that_delivered_a_change_starts_a_new_count() -> None:
    changes = [f"features:{number}" for number in range(6)]
    server = StreamServer(*(Socket([CONNECTED, change(cursor)]) for cursor in changes), Socket([], close_code=1000))

    async with server.stream() as stream:
        assert await cursors_of(stream) == changes

    assert server.delays == [0.5] * 6


async def test_a_quiet_connection_that_lasted_starts_a_new_count(monkeypatch: pytest.MonkeyPatch) -> None:
    minutes = iter(range(0, 6000, 60))
    monkeypatch.setattr(stream_client, "time", type("Clock", (), {"monotonic": lambda: next(minutes)}))
    server = StreamServer(*(Socket([CONNECTED]) for _ in range(6)), Socket([], close_code=1000))

    async with server.stream() as stream:
        assert await cursors_of(stream) == []

    assert server.delays == [0.5] * 6


def _event(cursor: str) -> bytes:
    return f"event: feature-change\ndata: {json.dumps(change(cursor))}\n\n".encode()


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
        stream = StreamServer().stream(transport="sse", http_client=http_client)

        received = [event async for event in _until_the_server_refuses(stream)]

    assert received == ["features:1", "features:2"]
    assert asked == [None, "features:1", "features:2"]


async def _until_the_server_refuses(stream: AsyncFeatureStreamClient) -> AsyncIterator[str | None]:
    with pytest.raises(WebSocketHandshakeError):
        async for event in stream:
            if isinstance(event, FeatureChangeEvent):
                yield event.resume_cursor
