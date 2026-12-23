"""A write endpoint that commits a request and then loses its reply."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping
from typing import Any

import httpx

Commit = Callable[[httpx.Request], Mapping[str, Any]]


class LostReplyServer:
    """Commits every distinct write once and drops the reply to the first ``lost_replies`` requests.

    A request that repeats an ``Idempotency-Key`` gets the stored reply. A request
    without a key is committed again, as a server cannot recognise it.
    """

    def __init__(self, commit: Commit, *, lost_replies: int = 1) -> None:
        self._commit = commit
        self._remaining_losses = lost_replies
        self._replies: dict[str, Mapping[str, Any]] = {}
        self.keys: list[str | None] = []
        self.bodies: list[bytes] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = request.read()
        key = request.headers.get("Idempotency-Key")
        self.keys.append(key)
        self.bodies.append(body)
        receipt = key or uuid.uuid4().hex
        if receipt not in self._replies:
            self._replies[receipt] = self._commit(request)
        if self._remaining_losses > 0:
            self._remaining_losses -= 1
            raise httpx.ReadError("connection dropped before the reply arrived", request=request)
        return httpx.Response(200, json=dict(self._replies[receipt]))
