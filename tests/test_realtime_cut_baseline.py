"""A subscription that the server drops in the middle of its baseline goes on by itself."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock

import pytest

from _feature_stream_server import BASELINE_FAILED, CONNECTED, Socket, StreamServer, baseline, change, cursors_of, cut_short, failure, reset
from honua_sdk.realtime import SnapshotEndEvent, SubscriptionFilter, WebSocketClosedError

pytestmark = pytest.mark.anyio

_INCOMPLETE = "The baseline snapshot was incomplete: byte budget. Re-subscribe to take a fresh snapshot."


@pytest.mark.parametrize("begun", [cut_short("a"), []], ids=["after a part", "before the first frame"])
async def test_a_subscription_dropped_after_a_part_of_its_baseline_goes_on_at_once(begun: list[dict[str, Any]]) -> None:
    dropped = [reset(), *begun, failure("a", _INCOMPLETE)]
    socket = Socket([*dropped, change("features:101", "a"), failure("a")], close_code=1000)

    async with StreamServer(socket).stream() as stream:
        await stream.subscribe(SubscriptionFilter(layer_ids=(1,), cursor="features:2"), subscription_id="a")
        await stream.subscribe(SubscriptionFilter(layer_ids=(2,), cursor="features:50"), subscription_id="b")

        assert await cursors_of(stream) == ["features:101"]

    assert [(frame["subscriptionId"], frame["cursor"]) for frame in socket.sent] == [
        ("a", "features:2"),
        ("b", "features:50"),
        ("a", "features:100"),
    ]


async def test_a_subscription_that_the_caller_gave_up_is_not_asked_for_again() -> None:
    socket = Socket([reset(), *cut_short("a"), failure("a", _INCOMPLETE)], close_code=1000)

    async with StreamServer(socket).stream() as stream:
        await stream.subscribe(SubscriptionFilter(layer_ids=(1,), cursor="features:2"), subscription_id="a")
        async for event in stream:
            if isinstance(event, SnapshotEndEvent):
                await stream.unsubscribe("a")

    assert [frame["type"] for frame in socket.sent] == ["subscribe", "unsubscribe"]


async def test_the_refusal_is_delivered_when_the_connection_is_lost_with_it() -> None:
    lost = Socket([reset(), *cut_short("a"), failure("a", _INCOMPLETE)])
    second = Socket([], close_code=1000)
    received: list[str] = []

    async with StreamServer(lost, second).stream() as stream:
        await stream.subscribe(SubscriptionFilter(layer_ids=(1,), cursor="features:2"), subscription_id="a")
        lost.send = AsyncMock(side_effect=WebSocketClosedError(1006))  # type: ignore[method-assign]
        async for event in stream:
            received.append(event.type)

    assert received == ["reset", "snapshot-begin", "snapshot-end", "status"]
    assert [frame["cursor"] for frame in second.sent] == ["features:100"]
