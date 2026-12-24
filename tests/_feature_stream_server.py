"""A feature stream server for tests: scripted connections and the frames that they deliver."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

from honua_sdk.realtime import (
    AsyncFeatureStreamClient,
    FeatureChangeEvent,
    FeatureStreamConfig,
    ReconnectPolicy,
    WebSocketClosedError,
    WebSocketConnectRequest,
)

_SERVER = "https://gis.example.test"
CONNECTED = {"type": "status", "status": "connected", "message": "", "sessionId": "s"}


def change(cursor: str, subscription_id: str | None = None) -> dict[str, Any]:
    change = {"type": "feature-change", "operation": "update", "layerId": 1, "objectId": 7, "resumeCursor": cursor}
    return change if subscription_id is None else {**change, "subscriptionId": subscription_id}


class Socket:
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


class StreamServer:
    """Answers each connection attempt with the next of *answers* and records it."""

    def __init__(self, *answers: Socket | Exception) -> None:
        self.requests: list[WebSocketConnectRequest] = []
        self.delays: list[float] = []
        self._answers = iter(answers)

    async def connect(self, request: WebSocketConnectRequest) -> Socket:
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


async def cursors_of(stream: AsyncFeatureStreamClient) -> list[str | None]:
    return [event.resume_cursor async for event in stream if isinstance(event, FeatureChangeEvent)]


def reset(reason: str = "retention") -> dict[str, Any]:
    return {"type": "reset", "reason": reason, "head": "features:100"}


def baseline(kind: str, subscription_id: str) -> dict[str, Any]:
    frame = {"type": f"snapshot-{kind}", "snapshotId": "s1", "subscriptionId": subscription_id, "sequence": 1}
    return {**frame, "cursor": 90, "reason": "cursor-expired", "layerIds": [1], "complete": True, "timestamp": ""}


BASELINE_FAILED = "The baseline snapshot could not be completed. Reconnect to take a fresh snapshot."


def failure(subscription_id: str, message: str = BASELINE_FAILED) -> dict[str, Any]:
    return {**CONNECTED, "status": "error", "message": message, "subscriptionId": subscription_id}


def cut_short(subscription_id: str) -> list[dict[str, Any]]:
    end = {**baseline("end", subscription_id), "sequence": 2, "complete": False}
    return [baseline("begin", subscription_id), end]
