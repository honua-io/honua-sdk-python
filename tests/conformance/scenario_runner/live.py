"""Scenario W10: a change stream that breaks off, is refused and connects again."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from honua_sdk import HonuaClient
from honua_sdk.realtime import (
    AsyncFeatureStreamClient,
    FeatureChangeEvent,
    FeatureStreamConfig,
    StreamResetEvent,
    SubscriptionFilter,
)

from .environment import ScenarioRun
from .sources import GEOSERVICES, open_client, open_layer, server_rows

STREAM_PATH = "/streaming/features$"
FIRST_UPDATES = range(1, 91)
LAST_UPDATES = range(91, 101)
EVENTS_PER_CUT = 30
CUTS = 2
REFUSALS = 5
WAIT_SECONDS = 120.0


@dataclass
class _Subscriber:
    """Keeps every change the stream delivers, by the number that its update wrote."""

    changes: list[str] = field(default_factory=list)
    gap_notices: int = 0

    async def listen(self, stream: AsyncFeatureStreamClient) -> None:
        async for event in stream:
            if isinstance(event, FeatureChangeEvent):
                self.changes.append(str((event.attributes or {}).get("status")))
            self.gap_notices += isinstance(event, StreamResetEvent)

    def received(self, numbers: range) -> set[str]:
        return {_status(number) for number in numbers} & set(self.changes)


def _status(number: int) -> str:
    return f"update-{number}"


async def _wait_until(condition: Callable[[], bool], seconds: float = WAIT_SECONDS) -> bool:
    deadline = asyncio.get_running_loop().time() + seconds
    while not condition():
        if asyncio.get_running_loop().time() > deadline:
            return False
        await asyncio.sleep(0.05)
    return True


def _stream_log(run: ScenarioRun) -> list[dict[str, Any]]:
    return [entry for entry in run.environment.proxy.log() if entry["path"].endswith("/streaming/features")]


def _connections(run: ScenarioRun) -> list[dict[str, Any]]:
    return [entry for entry in _stream_log(run) if entry["event"] == "request"]


def _arm_the_cuts(run: ScenarioRun) -> None:
    match = {"method": "GET", "path": STREAM_PATH}
    run.environment.proxy.arm("cut", times=CUTS, match=match, afterEvents=EVENTS_PER_CUT, eventText="update-")
    run.environment.proxy.arm("refuse", times=REFUSALS, match=match)


class _Updates:
    """Applies the numbered updates past the proxy, one row each."""

    def __init__(self, client: HonuaClient, run: ScenarioRun) -> None:
        direct = ScenarioRun(run.environment, GEOSERVICES, {}, run.work_directory)
        self._layer = open_layer(client, direct, run.environment.layer_id("editable"))
        self._ids = sorted(int(row["objectid"]) for row in server_rows(run, "editable"))

    async def apply(self, numbers: range) -> None:
        for number in numbers:
            update = {"attributes": {"objectid": self._ids[number - 1], "status": _status(number)}}
            result = await asyncio.to_thread(self._layer.apply_edits, updates=[update])
            if not result.all_succeeded:
                raise RuntimeError(f"update {number} was refused: {result}")


def _reconnections(run: ScenarioRun) -> tuple[int, list[float]]:
    """How often the client connected after the second cut, and how long it waited each time."""
    log = _stream_log(run)
    attempts = [entry for entry in log if entry["event"] == "request"][CUTS:]
    ended = [entry["at"] for entry in log if entry["event"] == "response"][CUTS - 1 :]
    return len(attempts), [round(attempt["at"] - end, 3) for attempt, end in zip(attempts, ended, strict=False)]


async def _follow_the_updates(run: ScenarioRun, client: HonuaClient) -> None:
    updates = _Updates(client, run)
    subscriber = _Subscriber()
    subscription = SubscriptionFilter(
        service_id=run.environment.service, layer_ids=(run.environment.layer_id("editable"),)
    )
    config = FeatureStreamConfig(run.environment.values["proxyUrl"], subscription, transport="sse")
    stream = AsyncFeatureStreamClient(config)
    listening = asyncio.create_task(subscriber.listen(stream))
    try:
        await _wait_until(lambda: stream.is_connected)
        await updates.apply(FIRST_UPDATES)
        connections = 1 + CUTS + REFUSALS
        await _wait_until(lambda: len(_connections(run)) >= connections and stream.is_connected)
        await updates.apply(LAST_UPDATES)
        await _wait_until(lambda: len(subscriber.received(LAST_UPDATES)) == len(LAST_UPDATES), seconds=30)
    finally:
        await stream.close()
        listening.cancel()
        await asyncio.gather(listening, return_exceptions=True)
    everything = range(FIRST_UPDATES.start, LAST_UPDATES.stop)
    attempts, delays = _reconnections(run)
    run.observations.update(
        distinctChangeCount=len(subscriber.received(everything)),
        unknownChangeCount=len(set(subscriber.changes) - subscriber.received(everything)),
        changesAfterReconnectCount=len(subscriber.received(LAST_UPDATES)),
        gapNoticeCount=subscriber.gap_notices,
        reconnectAttemptCount=attempts,
        reconnectDelays=delays,
    )


def live_updates(run: ScenarioRun) -> None:
    run.environment.proxy.clear_log()
    _arm_the_cuts(run)
    with open_client(run, run.environment.values["serverUrl"]) as client:
        asyncio.run(_follow_the_updates(run, client))
