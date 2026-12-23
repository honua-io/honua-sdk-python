"""gRPC-Web channels that the generated FeatureService stub can call over plain HTTP/1.1 or HTTP/2."""

from __future__ import annotations

import base64
import re
import struct
from collections.abc import AsyncGenerator, AsyncIterator, Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any
from urllib.parse import unquote

import grpc
import grpc.aio
import httpx

from honua_sdk._http import HTTP_LIBRARY_ERRORS

_CONTENT_TYPE = "application/grpc-web+proto"
_FRAME_HEADER = struct.Struct(">BI")
_TRAILER_FLAG = 0x80
_COMPRESSED_FLAG = 0x01
_MAX_TIMEOUT_DIGITS = 99_999_999

Metadata = Sequence[tuple[str, str]]
Serializer = Callable[[Any], bytes]
Deserializer = Callable[[bytes], Any]


@dataclass(frozen=True, slots=True)
class GrpcWebStatus:
    """Final status and metadata of one gRPC-Web call."""

    code: grpc.StatusCode
    details: str
    initial_metadata: tuple[tuple[str, str], ...]
    trailing_metadata: tuple[tuple[str, str], ...]


class GrpcWebRpcError(grpc.RpcError):  # type: ignore[misc]
    """A failed gRPC-Web call, shaped like the error a native channel raises."""

    def __init__(self, status: GrpcWebStatus) -> None:
        super().__init__(status.details)
        self._status = status

    def code(self) -> grpc.StatusCode:
        return self._status.code

    def details(self) -> str:
        return self._status.details

    def initial_metadata(self) -> tuple[tuple[str, str], ...]:
        return self._status.initial_metadata

    def trailing_metadata(self) -> tuple[tuple[str, str], ...]:
        return self._status.trailing_metadata


_TARGET_PORT = re.compile(r"(?<=[\w.\]-]):\d+$", re.ASCII)
_ADDRESS_SCHEME = re.compile(r"^(?:dns:///|ipv4:|ipv6:(?=\[))")
_SINGLE_ADDRESS = re.compile(r"(?:\[[0-9A-Fa-f:.]+\]|[\w.-]+)(?::\d+)?", re.ASCII)


def grpc_web_base_url(target: str, scheme: str) -> str:
    """Return the HTTP origin for a target, or the target itself when it is a URL.

    A target names one address, and without a port it means port 443, as for a gRPC channel.
    """
    target = target.strip()
    if target.startswith(("http://", "https://")):
        return target.rstrip("/")
    address = _ADDRESS_SCHEME.sub("", target)
    if _SINGLE_ADDRESS.fullmatch(address) is None:
        raise ValueError(f"The grpc-web transport cannot open {target!r}. Name one host with an optional port.")
    port = "" if _TARGET_PORT.search(address) else ":443"
    return f"{scheme}://{address}{port}"


def _frame(message: bytes) -> bytes:
    return _FRAME_HEADER.pack(0, len(message)) + message


def _grpc_timeout(timeout: float) -> str:
    milliseconds = max(1, int(timeout * 1000))
    if milliseconds <= _MAX_TIMEOUT_DIGITS:
        return f"{milliseconds}m"
    return f"{min(_MAX_TIMEOUT_DIGITS, int(timeout))}S"


def _metadata_value(name: str, value: str | bytes) -> str:
    if name.endswith("-bin"):
        raw = value if isinstance(value, bytes) else value.encode()
        return base64.b64encode(raw).decode("ascii")
    return value.decode() if isinstance(value, bytes) else value


_PROTOCOL_HEADERS = frozenset({"content-type", "accept", "x-grpc-web", "grpc-timeout"})


def _request_headers(metadata: Metadata | None, timeout: float | None) -> list[tuple[str, str]]:
    headers = [
        (name.lower(), _metadata_value(name.lower(), value))
        for name, value in metadata or ()
        if name.lower() not in _PROTOCOL_HEADERS
    ]
    headers += [("content-type", _CONTENT_TYPE), ("accept", _CONTENT_TYPE), ("x-grpc-web", "1")]
    if timeout is not None:
        headers.append(("grpc-timeout", _grpc_timeout(timeout)))
    return headers


@contextmanager
def _transport_errors() -> Iterator[None]:
    try:
        yield
    except httpx.TimeoutException as error:
        raise GrpcWebRpcError(GrpcWebStatus(grpc.StatusCode.DEADLINE_EXCEEDED, str(error), (), ())) from error
    except httpx.TransportError as error:
        raise GrpcWebRpcError(GrpcWebStatus(grpc.StatusCode.UNAVAILABLE, str(error), (), ())) from error
    except HTTP_LIBRARY_ERRORS as error:
        raise GrpcWebRpcError(GrpcWebStatus(grpc.StatusCode.INTERNAL, str(error), (), ())) from error


def _parse_trailers(block: bytes) -> list[tuple[str, str]]:
    trailers: list[tuple[str, str]] = []
    for line in block.decode("utf-8", errors="replace").split("\r\n"):
        name, separator, value = line.partition(":")
        if separator:
            trailers.append((name.strip().lower(), value.strip()))
    return trailers


def _status_code(value: str | None) -> grpc.StatusCode:
    try:
        number = int(value) if value is not None else grpc.StatusCode.UNKNOWN.value[0]
    except ValueError:
        return grpc.StatusCode.UNKNOWN
    return next((code for code in grpc.StatusCode if code.value[0] == number), grpc.StatusCode.UNKNOWN)


_HTTP_STATUS_CODES = {
    400: grpc.StatusCode.INTERNAL,
    401: grpc.StatusCode.UNAUTHENTICATED,
    403: grpc.StatusCode.PERMISSION_DENIED,
    404: grpc.StatusCode.UNIMPLEMENTED,
    429: grpc.StatusCode.UNAVAILABLE,
    502: grpc.StatusCode.UNAVAILABLE,
    503: grpc.StatusCode.UNAVAILABLE,
    504: grpc.StatusCode.UNAVAILABLE,
}


class _CallDecoder:
    """Splits a gRPC-Web response body into messages and the final status."""

    def __init__(self, response: httpx.Response, deserializer: Deserializer) -> None:
        self._deserializer = deserializer
        self._buffer = bytearray()
        self._trailers: list[tuple[str, str]] | None = None
        self._initial = tuple((name.lower(), value) for name, value in response.headers.multi_items())
        self._http_status = response.status_code

    def feed(self, chunk: bytes) -> list[Any]:
        self._buffer += chunk
        messages: list[Any] = []
        while len(self._buffer) >= _FRAME_HEADER.size:
            flags, length = _FRAME_HEADER.unpack_from(self._buffer)
            end = _FRAME_HEADER.size + length
            if len(self._buffer) < end:
                break
            payload = bytes(self._buffer[_FRAME_HEADER.size : end])
            del self._buffer[:end]
            if flags & _TRAILER_FLAG:
                self._trailers = _parse_trailers(payload)
            elif flags & _COMPRESSED_FLAG:
                raise GrpcWebRpcError(
                    self._status_of(grpc.StatusCode.INTERNAL, "Compressed gRPC-Web frames are not supported.")
                )
            else:
                messages.append(self._deserializer(payload))
        return messages

    def finish(self) -> None:
        """Raise the call's error status, if any, once the body is read."""
        status = self.status()
        if status.code is not grpc.StatusCode.OK:
            raise GrpcWebRpcError(status)

    def status(self) -> GrpcWebStatus:
        trailers = self._trailers if self._trailers is not None else list(self._initial)
        values = dict(trailers)
        if "grpc-status" not in values:
            if self._http_status != httpx.codes.OK:
                code = _HTTP_STATUS_CODES.get(self._http_status, grpc.StatusCode.UNKNOWN)
                return self._status_of(code, f"gRPC-Web request failed with HTTP {self._http_status}.")
            return self._status_of(grpc.StatusCode.INTERNAL, "gRPC-Web response ended without a status.")
        return GrpcWebStatus(
            _status_code(values.get("grpc-status")),
            unquote(values.get("grpc-message", "")),
            self._initial,
            tuple(trailers),
        )

    def _status_of(self, code: grpc.StatusCode, details: str) -> GrpcWebStatus:
        return GrpcWebStatus(code, details, self._initial, tuple(self._trailers or ()))


@dataclass(frozen=True, slots=True)
class _Method:
    path: str
    serializer: Serializer
    deserializer: Deserializer


@dataclass(frozen=True, slots=True)
class _Call:
    method: _Method
    request: Any
    metadata: Metadata | None
    timeout: float | None


class _UnaryUnary:
    def __init__(self, channel: GrpcWebChannel, method: _Method) -> None:
        self._channel = channel
        self._method = method

    def __call__(
        self, request: Any, *, metadata: Metadata | None = None, timeout: float | None = None, **_: Any
    ) -> Any:
        messages = list(self._channel.stream(_Call(self._method, request, metadata, timeout)))
        if not messages:
            raise GrpcWebRpcError(GrpcWebStatus(grpc.StatusCode.INTERNAL, "gRPC-Web response had no message.", (), ()))
        return messages[0]


class _UnaryStream:
    def __init__(self, channel: GrpcWebChannel, method: _Method) -> None:
        self._channel = channel
        self._method = method

    def __call__(
        self, request: Any, *, metadata: Metadata | None = None, timeout: float | None = None, **_: Any
    ) -> _StreamCall:
        return _StreamCall(self._channel.stream(_Call(self._method, request, metadata, timeout)))


class _StreamCall:
    def __init__(self, messages: Iterator[Any]) -> None:
        self._messages = messages

    def __iter__(self) -> Iterator[Any]:
        return self._messages

    def __next__(self) -> Any:
        return next(self._messages)

    def cancel(self) -> bool:
        close = getattr(self._messages, "close", None)
        if close is not None:
            close()
        return True


class GrpcWebChannel:
    """Synchronous gRPC-Web channel compatible with generated ``*Stub`` classes."""

    def __init__(self, base_url: str, *, http_client: httpx.Client | None = None) -> None:
        self._base_url = base_url.rstrip("/")
        self._owns_client = http_client is None
        self._http = http_client if http_client is not None else httpx.Client(http2=False)

    def unary_unary(
        self, method: str, request_serializer: Serializer, response_deserializer: Deserializer, **_: Any
    ) -> _UnaryUnary:
        return _UnaryUnary(self, _Method(method, request_serializer, response_deserializer))

    def unary_stream(
        self, method: str, request_serializer: Serializer, response_deserializer: Deserializer, **_: Any
    ) -> _UnaryStream:
        return _UnaryStream(self, _Method(method, request_serializer, response_deserializer))

    def stream(self, call: _Call) -> Iterator[Any]:
        with (
            _transport_errors(),
            self._http.stream(
                "POST",
                self._base_url + call.method.path,
                content=_frame(call.method.serializer(call.request)),
                headers=_request_headers(call.metadata, call.timeout),
                timeout=call.timeout,
            ) as response,
        ):
            decoder = _CallDecoder(response, call.method.deserializer)
            for chunk in response.iter_bytes():
                yield from decoder.feed(chunk)
            decoder.finish()

    def close(self) -> None:
        if self._owns_client:
            self._http.close()

    def __enter__(self) -> GrpcWebChannel:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


def _aio_error(error: GrpcWebRpcError) -> grpc.aio.AioRpcError:
    return grpc.aio.AioRpcError(
        error.code(),
        grpc.aio.Metadata(*error.initial_metadata()),
        grpc.aio.Metadata(*error.trailing_metadata()),
        details=error.details(),
    )


class _AsyncUnaryUnary:
    def __init__(self, channel: AsyncGrpcWebChannel, method: _Method) -> None:
        self._channel = channel
        self._method = method

    async def __call__(
        self, request: Any, *, metadata: Metadata | None = None, timeout: float | None = None, **_: Any
    ) -> Any:
        messages = [message async for message in self._channel.stream(_Call(self._method, request, metadata, timeout))]
        if messages:
            return messages[0]
        raise _aio_error(
            GrpcWebRpcError(GrpcWebStatus(grpc.StatusCode.INTERNAL, "gRPC-Web response had no message.", (), ()))
        )


class _AsyncUnaryStream:
    def __init__(self, channel: AsyncGrpcWebChannel, method: _Method) -> None:
        self._channel = channel
        self._method = method

    def __call__(
        self, request: Any, *, metadata: Metadata | None = None, timeout: float | None = None, **_: Any
    ) -> _AsyncStreamCall:
        return _AsyncStreamCall(self._channel.stream(_Call(self._method, request, metadata, timeout)))


class _AsyncStreamCall:
    def __init__(self, messages: AsyncGenerator[Any, None]) -> None:
        self._messages = messages

    def __aiter__(self) -> AsyncIterator[Any]:
        return self._messages

    async def aclose(self) -> None:
        await self._messages.aclose()


class AsyncGrpcWebChannel:
    """Async gRPC-Web channel compatible with generated ``*Stub`` classes."""

    def __init__(self, base_url: str, *, http_client: httpx.AsyncClient | None = None) -> None:
        self._base_url = base_url.rstrip("/")
        self._owns_client = http_client is None
        self._http = http_client if http_client is not None else httpx.AsyncClient(http2=False)

    def unary_unary(
        self, method: str, request_serializer: Serializer, response_deserializer: Deserializer, **_: Any
    ) -> _AsyncUnaryUnary:
        return _AsyncUnaryUnary(self, _Method(method, request_serializer, response_deserializer))

    def unary_stream(
        self, method: str, request_serializer: Serializer, response_deserializer: Deserializer, **_: Any
    ) -> _AsyncUnaryStream:
        return _AsyncUnaryStream(self, _Method(method, request_serializer, response_deserializer))

    async def stream(self, call: _Call) -> AsyncGenerator[Any, None]:
        try:
            with _transport_errors():
                async with self._http.stream(
                    "POST",
                    self._base_url + call.method.path,
                    content=_frame(call.method.serializer(call.request)),
                    headers=_request_headers(call.metadata, call.timeout),
                    timeout=call.timeout,
                ) as response:
                    decoder = _CallDecoder(response, call.method.deserializer)
                    async for chunk in response.aiter_bytes():
                        for message in decoder.feed(chunk):
                            yield message
                    decoder.finish()
        except GrpcWebRpcError as error:
            raise _aio_error(error) from error

    async def close(self) -> None:
        if self._owns_client:
            await self._http.aclose()

    async def __aenter__(self) -> AsyncGrpcWebChannel:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.close()
