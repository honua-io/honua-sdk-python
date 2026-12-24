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


def _reset(reason: str = "retention") -> dict[str, Any]:
    return {"type": "reset", "reason": reason, "head": "features:100"}


def _baseline(kind: str, subscription_id: str) -> dict[str, Any]:
    frame = {"type": f"snapshot-{kind}", "snapshotId": "s1", "subscriptionId": subscription_id, "sequence": 1}
    return {**frame, "cursor": 90, "reason": "cursor-expired", "layerIds": [1], "complete": True, "timestamp": ""}


async def _resumed_cursors(*frames: dict[str, Any], cursors: tuple[str, str | None]) -> list[str | None]:
    second = _Socket([], close_code=1000)
    server = _Server(_Socket(frames), second)
    async with server.stream(subscription=SubscriptionFilter(layer_ids=(3,), cursor="features:1")) as stream:
        for subscription_id, cursor in zip("ab", cursors, strict=True):
            await stream.subscribe(SubscriptionFilter(layer_ids=(1,), cursor=cursor), subscription_id=subscription_id)
        await _cursors(stream)
    (own,) = parse_qs(urlsplit(server.requests[-1].url).query)["cursor"]
    return [own, *(frame.get("cursor") for frame in second.sent)]


@pytest.mark.parametrize("after_the_reset", [[], [_baseline("begin", "a")]], ids=["at once", "in the baseline"])
async def test_a_reset_that_is_cut_off_loses_no_events(after_the_reset: list[dict[str, Any]]) -> None:
    resumed = await _resumed_cursors(_reset(), *after_the_reset, cursors=("features:2", "features:50"))

    assert resumed == ["features:1", "features:2", "features:50"]


async def test_the_end_of_the_baseline_moves_only_its_subscription() -> None:
    end = {**_baseline("end", "a"), "resumeCursor": "features:90"}

    resumed = await _resumed_cursors(
        _reset(), _baseline("begin", "a"), end, cursors=("features:2", "features:50")
    )

    assert resumed == ["features:1", "features:90", "features:50"]


_FAILED = "The baseline snapshot could not be completed. Reconnect to take a fresh snapshot."
_ROWS_LIMITED = "snapshot subscriptions cannot be combined with row-level security, bbox, attribute, or temporal filters."
_OUTSIDE_SOURCE = "snapshot subscriptions cannot be served for layer 1: it is published from a source outside the server."


def _failure(subscription_id: str, message: str = _FAILED) -> dict[str, Any]:
    return {**_STATUS, "status": "error", "message": message, "subscriptionId": subscription_id}


def _cut_short(subscription_id: str) -> list[dict[str, Any]]:
    end = {**_baseline("end", subscription_id), "sequence": 2, "complete": False}
    return [_baseline("begin", subscription_id), end]


def _whole_baseline(subscription_id: str, *, complete: bool) -> dict[str, Any]:
    """The single frame that a ``snapshot-then-delta`` subscription gets."""
    frame = {**_baseline("end", subscription_id), "type": "snapshot", "featureCount": 0, "features": []}
    return {**frame, "complete": complete}


@pytest.mark.parametrize("subscription_id", ["a", "default"])
@pytest.mark.parametrize(
    "baseline", [_cut_short, lambda name: [_whole_baseline(name, complete=False)]], ids=["streamed", "one frame"]
)
async def test_a_baseline_that_was_cut_short_starts_at_the_head(
    baseline: Callable[[str], list[dict[str, Any]]], subscription_id: str
) -> None:
    frames = [_reset(), *baseline(subscription_id), _failure(subscription_id)]

    resumed = await _resumed_cursors(*frames, cursors=("features:2", "features:50"))

    expected = {"default": "features:1", "a": "features:2", "b": "features:50", subscription_id: "features:100"}
    assert resumed == list(expected.values())


_INCOMPLETE = "The baseline snapshot was incomplete: byte budget. Re-subscribe to take a fresh snapshot."


@pytest.mark.parametrize("begun", [_cut_short("a"), []], ids=["after a part", "before the first frame"])
async def test_a_subscription_dropped_after_a_part_of_its_baseline_goes_on_at_once(begun: list[dict[str, Any]]) -> None:
    dropped = [_reset(), *begun, _failure("a", _INCOMPLETE)]
    socket = _Socket([*dropped, _change("features:101", "a"), _failure("a")], close_code=1000)

    async with _Server(socket).stream() as stream:
        await stream.subscribe(SubscriptionFilter(layer_ids=(1,), cursor="features:2"), subscription_id="a")
        await stream.subscribe(SubscriptionFilter(layer_ids=(2,), cursor="features:50"), subscription_id="b")

        assert await _cursors(stream) == ["features:101"]

    assert [(frame["subscriptionId"], frame["cursor"]) for frame in socket.sent] == [
        ("a", "features:2"),
        ("b", "features:50"),
        ("a", "features:100"),
    ]


async def test_a_subscription_that_the_caller_gave_up_is_not_asked_for_again() -> None:
    socket = _Socket([_reset(), *_cut_short("a"), _failure("a", _INCOMPLETE)], close_code=1000)

    async with _Server(socket).stream() as stream:
        await stream.subscribe(SubscriptionFilter(layer_ids=(1,), cursor="features:2"), subscription_id="a")
        async for event in stream:
            if isinstance(event, SnapshotEndEvent):
                await stream.unsubscribe("a")

    assert [frame["type"] for frame in socket.sent] == ["subscribe", "unsubscribe"]


async def test_the_refusal_is_delivered_when_the_connection_is_lost_with_it() -> None:
    lost = _Socket([_reset(), *_cut_short("a"), _failure("a", _INCOMPLETE)])
    second = _Socket([], close_code=1000)
    received: list[str] = []

    async with _Server(lost, second).stream() as stream:
        await stream.subscribe(SubscriptionFilter(layer_ids=(1,), cursor="features:2"), subscription_id="a")
        lost.send = AsyncMock(side_effect=WebSocketClosedError(1006))  # type: ignore[method-assign]
        async for event in stream:
            received.append(event.type)

    assert received == ["reset", "snapshot-begin", "snapshot-end", "status"]
    assert [frame["cursor"] for frame in second.sent] == ["features:100"]


@pytest.mark.parametrize("begun", [[], [_baseline("begin", "a")]], ids=["before the first frame", "in the baseline"])
async def test_a_baseline_that_failed_is_asked_for_again(begun: list[dict[str, Any]]) -> None:
    resumed = await _resumed_cursors(_reset(), *begun, _failure("a"), cursors=("features:2", "features:50"))

    assert resumed == ["features:1", "features:2", "features:50"]


@pytest.mark.parametrize("failed", [[], [_whole_baseline("b", complete=False)]], ids=["failed", "cut short"])
async def test_the_reset_of_another_subscription_does_not_skip_a_first_baseline(failed: list[dict[str, Any]]) -> None:
    end = {**_whole_baseline("a", complete=True), "resumeCursor": "features:90"}

    resumed = await _resumed_cursors(_reset(), end, *failed, _failure("b"), cursors=("features:2", None))

    assert resumed == ["features:1", "features:90", None]


async def test_a_later_error_does_not_move_a_cursor_back() -> None:
    changes = [_change("features:500"), _change("features:600", "a")]
    errors = [{"type": "error", "code": "invalid-message", "message": ""}, _failure("a"), _failure("default")]

    resumed = await _resumed_cursors(_reset(), *changes, *errors, cursors=("features:2", "features:50"))

    assert resumed == ["features:500", "features:600", "features:50"]


async def test_an_unrelated_error_does_not_move_a_cursor() -> None:
    error = {"type": "error", "code": "session-closed", "message": "", "subscriptionId": "b"}

    resumed = await _resumed_cursors(_reset(), error, cursors=("features:2", "features:50"))

    assert resumed == ["features:1", "features:2", "features:50"]


@pytest.mark.parametrize("transport", ["websocket", "sse"])
@pytest.mark.parametrize(
    ("wanted", "answer"),
    [
        ({}, [_failure("default")]),
        ({"layer_ids": (1,), "filter": "a = 1"}, [_failure("default")]),
        ({"layer_ids": (1,)}, [_failure("default", _ROWS_LIMITED)]),
        ({"layer_ids": (1,)}, [_failure("default", _OUTSIDE_SOURCE)]),
        ({"layer_ids": (1,)}, [*_cut_short("default"), _failure("default")]),
    ],
    ids=["no layers", "filter", "limited rows", "outside source", "cut short"],
)
async def test_a_subscription_without_a_baseline_is_not_asked_for_twice(
    transport: Any, wanted: dict[str, Any], answer: list[dict[str, Any]]
) -> None:
    frames = [_STATUS, _reset(), *answer]
    asked: list[str | None] = []
    body = "".join(f"event: {frame['type']}\ndata: {json.dumps(frame)}\n\n" for frame in frames).encode()
    server = _Server(_Socket(frames), _Socket([], close_code=1000))
    subscription = SubscriptionFilter(**wanted, cursor="features:1")

    async with httpx.AsyncClient(transport=httpx.MockTransport(_sse_server([body], asked))) as http_client:
        stream = server.stream(transport=transport, http_client=http_client, subscription=subscription)
        if transport == "sse":
            assert [cursor async for cursor in _until_the_server_refuses(stream)] == []
        else:
            await _cursors(stream)
            asked = [parse_qs(urlsplit(request.url).query)["cursor"][0] for request in server.requests]

    assert asked == ["features:1", "features:100"]


async def test_a_baseline_that_is_always_cut_short_uses_up_the_attempts() -> None:
    server = _Server(*(_Socket([_STATUS, *_cut_short("default")]) for _ in range(9)))

    async with server.stream(subscription=SubscriptionFilter(layer_ids=(1,), cursor="features:1")) as stream:
        with pytest.raises(FeatureStreamError) as failed:
            await _cursors(stream)

    assert (failed.value.code, len(server.requests)) == ("disconnected", 4)


async def test_a_cursor_without_a_family_is_replaced_by_the_head() -> None:
    resumed = await _resumed_cursors(_reset("cursor-epoch"), cursors=("2", "features:50"))

    assert resumed == ["features:1", "features:100", "features:50"]


async def test_a_connection_with_a_heartbeat_starts_a_new_count() -> None:
    heartbeat = {"type": "heartbeat", "timestamp": ""}
    server = _Server(*(_Socket([_STATUS, heartbeat]) for _ in range(6)), _Socket([], close_code=1000))

    async with server.stream() as stream:
        await _cursors(stream)

    assert server.delays == [0.5] * 6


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
