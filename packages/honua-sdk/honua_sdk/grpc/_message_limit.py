"""Time limit for each message of a response stream."""

from __future__ import annotations

import asyncio
import threading
import time
import weakref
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
        self._finished = threading.Event()
        self._stream = stream
        self._messages = iter(stream)
        self._seconds = seconds
        self._watch_lock = threading.Lock()
        self._wait_ends_at: float | None = None
        self._is_watched = False
        self._expired = False

    def __iter__(self) -> Iterator[Any]:
        return self

    def __next__(self) -> Any:
        self._start_wait()
        try:
            return next(self._messages)
        except BaseException as error:
            self._finished.set()
            if self._expired and isinstance(error, grpc.RpcError):
                raise _no_message_error(self._seconds) from error
            raise
        finally:
            with self._watch_lock:
                self._wait_ends_at = None

    def __del__(self) -> None:
        self._finished.set()

    def _start_wait(self) -> None:
        with self._watch_lock:
            self._wait_ends_at = time.monotonic() + self._seconds
            if self._is_watched:
                return
            self._is_watched = True
        threading.Thread(target=_watch, args=(weakref.ref(self), self._finished), daemon=True).start()

    def seconds_left(self) -> float | None:
        """Return the rest of the wait that is running; end the call when nothing is left."""
        with self._watch_lock:
            left = None if self._wait_ends_at is None else self._wait_ends_at - time.monotonic()
            if left is not None and left > 0:
                return left
            self._is_watched = False
            self._expired = left is not None
        if self._expired:
            self._stream.cancel()
        return None


def _watch(reference: weakref.ref[_LimitedMessages], finished: threading.Event) -> None:
    """Sleep until a wait may have lasted too long; a stream needs one such thread, not one per message."""
    while (messages := reference()) is not None and (left := messages.seconds_left()) is not None:
        del messages
        if finished.wait(min(left, threading.TIMEOUT_MAX)):
            return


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
