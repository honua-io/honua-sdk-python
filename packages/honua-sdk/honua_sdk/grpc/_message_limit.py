"""Time limit for each message of a response stream."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import AsyncIterator, Iterator
from typing import Any

import grpc

from honua_sdk.errors import HonuaGrpcTimeoutError

from ._web import AsyncGrpcWebStreamCall, GrpcWebStreamCall


def messages_within(stream: Any, seconds: float | None) -> Iterator[Any]:
    """Iterate over *stream* and raise when the next message takes longer than *seconds* to arrive.

    Time that the caller spends between two messages does not count.
    """
    if isinstance(stream, GrpcWebStreamCall):
        return stream.with_read_limit(seconds)
    return iter(stream) if seconds is None else _LimitedMessages(stream, seconds)


def messages_within_async(stream: Any, seconds: float | None) -> AsyncIterator[Any]:
    """Asynchronous form of :func:`messages_within`."""
    if isinstance(stream, AsyncGrpcWebStreamCall):
        return stream.with_read_limit(seconds)
    return aiter(stream) if seconds is None else _AsyncLimitedMessages(stream, seconds)


def _no_message_error(seconds: float) -> HonuaGrpcTimeoutError:
    return HonuaGrpcTimeoutError(
        grpc.StatusCode.DEADLINE_EXCEEDED, f"The next message of the stream did not arrive within {seconds:g} s."
    )


class _LimitedMessages:
    def __init__(self, stream: Any, seconds: float) -> None:
        self._stream = stream
        self._messages = iter(stream)
        self._seconds = seconds

    def __iter__(self) -> Iterator[Any]:
        return self

    def __next__(self) -> Any:
        expired = threading.Event()

        def end_call() -> None:
            expired.set()
            self._stream.cancel()

        timer = threading.Timer(min(self._seconds, threading.TIMEOUT_MAX), end_call)
        timer.daemon = True
        timer.start()
        try:
            message = next(self._messages)
        except grpc.RpcError as error:
            if expired.is_set():
                raise _no_message_error(self._seconds) from error
            raise
        finally:
            timer.cancel()
        if expired.is_set():
            raise _no_message_error(self._seconds)
        return message


class _AsyncLimitedMessages:
    def __init__(self, stream: Any, seconds: float) -> None:
        self._messages = aiter(stream)
        self._seconds = seconds

    def __aiter__(self) -> AsyncIterator[Any]:
        return self

    async def __anext__(self) -> Any:
        try:
            async with asyncio.timeout(self._seconds):
                return await anext(self._messages)
        except TimeoutError as error:
            raise _no_message_error(self._seconds) from error

    async def aclose(self) -> None:
        close = getattr(self._messages, "aclose", None)
        if close is not None:
            await close()
