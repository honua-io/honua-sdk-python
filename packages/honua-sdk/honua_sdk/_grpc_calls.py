"""Options and retries of the calls that a gRPC source makes."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any, TypeVar

import httpx

from ._masked_printing import print_without_credentials
from ._retry_core import _DEFAULT_INITIAL_BACKOFF, _DEFAULT_MAX_BACKOFF, compute_backoff
from .errors import HonuaGrpcTransportError

ReplyT = TypeVar("ReplyT")


@print_without_credentials
@dataclass(frozen=True, slots=True)
class GrpcCallOptions:
    """The time limit and the headers that a caller gave for one read or edit."""

    timeout: float | httpx.Timeout | None = None
    headers: Mapping[str, str] | None = None

    @classmethod
    def for_read(
        cls,
        timeout: float | httpx.Timeout | None,
        extra_headers: Mapping[str, str] | None,
        idempotency_key: str | None,
    ) -> GrpcCallOptions:
        """Return the options of a read, which carries its key as the header that an HTTP read sends."""
        key = {"Idempotency-Key": idempotency_key} if idempotency_key else {}
        return cls(timeout, {**(extra_headers or {}), **key})

    def client_arguments(self) -> dict[str, Any]:
        """Return the arguments of ``client.grpc()`` that apply these options."""
        arguments = {"timeout": self.timeout, "extra_metadata": self.headers or None}
        return {name: value for name, value in arguments.items() if value is not None}


def retry_budget(client: Any) -> int:
    """Return how often *client* repeats a request that got no answer."""
    configured = getattr(client, "_options_max_retries", None)
    return int(getattr(client, "_init_max_retries", 0) if configured is None else configured)


class GrpcAttempts:
    """Says whether a call without a reply is sent again."""

    def __init__(self, allowed_retries: int) -> None:
        self._allowed_retries = allowed_retries
        self._retries = 0

    def delay_after(self, error: HonuaGrpcTransportError) -> float | None:
        """Return the seconds to wait before the next attempt, or ``None`` when there is none."""
        if self._retries >= self._allowed_retries or not error.retryable:
            return None
        self._retries += 1
        if error.retry_after is not None:
            return min(error.retry_after, _DEFAULT_MAX_BACKOFF)
        return compute_backoff(
            self._retries - 1,
            backoff_initial=_DEFAULT_INITIAL_BACKOFF,
            backoff_max=_DEFAULT_MAX_BACKOFF,
            jitter=True,
        )


def call_sync(rpc: Callable[[Any], ReplyT], request: Any, attempts: GrpcAttempts) -> ReplyT:
    """Return the reply to *request*, repeating the call as *attempts* allows."""
    while True:
        try:
            return rpc(request)
        except HonuaGrpcTransportError as error:
            delay = attempts.delay_after(error)
            if delay is None:
                raise
        time.sleep(delay)


async def call_async(rpc: Callable[[Any], Awaitable[ReplyT]], request: Any, attempts: GrpcAttempts) -> ReplyT:
    """Return the reply to *request*, repeating the call as *attempts* allows."""
    while True:
        try:
            return await rpc(request)
        except HonuaGrpcTransportError as error:
            delay = attempts.delay_after(error)
            if delay is None:
                raise
        await asyncio.sleep(delay)
