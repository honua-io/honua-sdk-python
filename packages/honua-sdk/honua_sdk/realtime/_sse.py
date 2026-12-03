"""Server-Sent Events (SSE) fallback transport for real-time FeatureStream."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field
from typing import Any

import httpx

from honua_sdk._http import _sanitize_transport_message

from ._events import DEFAULT_MAX_MESSAGE_BYTES, FeatureStreamError
from ._transport import (
    WS_CLOSE_NORMAL,
    HandshakeDisposition,
    WebSocketClosedError,
    WebSocketConnection,
    WebSocketHandshakeError,
)

_RETRYABLE_SSE_STATUSES = frozenset({408, 429, 500, 502, 503, 504})
_SSE_ACCEPT = "text/event-stream"


@dataclass(frozen=True)
class SseConnectRequest:
    """Parameters handed to an SSE FeatureStream connection factory."""

    url: str
    headers: Mapping[str, str] = field(default_factory=dict, repr=False)
    max_message_bytes: int = DEFAULT_MAX_MESSAGE_BYTES
    open_timeout_seconds: float = 30.0
    last_event_id: str | None = None


@dataclass(frozen=True)
class _SseStreamHandle:
    stream_cm: Any
    response: httpx.Response
    max_message_bytes: int
    owned_client: httpx.AsyncClient | None = None


def _inject_event_metadata(data: str, *, event_type: str | None, event_id: str | None) -> str:
    """Merge SSE ``event:`` / ``id:`` metadata into a JSON frame when absent."""
    if not event_type and not event_id:
        return data
    try:
        parsed = json.loads(data)
    except ValueError:
        return data
    if not isinstance(parsed, dict):
        return data
    mutated = False
    if event_type and "type" not in parsed:
        parsed["type"] = event_type
        mutated = True
    if event_id and "resumeCursor" not in parsed and parsed.get("type") in {
        "feature-change",
        "snapshot-end",
        "snapshot",
    }:
        parsed["resumeCursor"] = event_id
        mutated = True
    if not mutated:
        return data
    return json.dumps(parsed, separators=(",", ":"))


@dataclass
class _SseEventBuffer:
    max_bytes: int
    event_type: str | None = None
    event_id: str | None = None
    data_lines: list[str] = field(default_factory=list)
    buffered_bytes: int = 0

    def reset(self) -> None:
        self.event_type = None
        self.event_id = None
        self.data_lines.clear()
        self.buffered_bytes = 0

    def feed_line(self, line: str) -> None:
        if line.startswith(":"):
            return
        field_name, sep, field_value = line.partition(":")
        if sep and field_value.startswith(" "):
            field_value = field_value[1:]
        if field_name == "event":
            self.event_type = field_value.strip() or None
        elif field_name == "id":
            self.event_id = field_value.strip() or None
        elif field_name == "data":
            self.buffered_bytes += len(field_value.encode("utf-8")) + (1 if self.data_lines else 0)
            if self.buffered_bytes > self.max_bytes:
                raise FeatureStreamError(
                    "message-too-large",
                    f"Received SSE event exceeding limit of {self.max_bytes} bytes.",
                )
            self.data_lines.append(field_value)

    def flush(self) -> tuple[str, str | None] | None:
        if not self.data_lines:
            return None
        payload = "\n".join(self.data_lines)
        event_id = self.event_id
        encoded = _inject_event_metadata(payload, event_type=self.event_type, event_id=event_id)
        self.reset()
        return encoded, event_id


class _HttpxSseConnection:
    """Unidirectional SSE connection adapting an ``httpx`` streaming response to :class:`WebSocketConnection`."""

    def __init__(self, handle: _SseStreamHandle) -> None:
        self._handle = handle
        self._lines: AsyncIterator[str] = handle.response.aiter_lines()
        self._exhausted = False
        self._closed = False
        self._last_event_id: str | None = None

    @property
    def last_event_id(self) -> str | None:
        return self._last_event_id

    async def send(self, data: str) -> None:
        del data
        raise FeatureStreamError(
            "unsupported-operation",
            "SSE FeatureStream transport is unidirectional; control frames require WebSocket.",
        )

    def _consume_flushed(self, flushed: tuple[str, str | None]) -> str:
        payload, event_id = flushed
        if event_id is not None:
            self._last_event_id = event_id
        return payload

    async def _read_next_event(self, buf: _SseEventBuffer) -> str | None:
        async for raw_line in self._lines:
            line = raw_line.rstrip("\r")
            if line:
                buf.feed_line(line)
                continue
            flushed = buf.flush()
            if flushed is not None:
                return self._consume_flushed(flushed)
            buf.reset()
        trailing = buf.flush()
        return self._consume_flushed(trailing) if trailing is not None else None

    async def recv(self) -> str | bytes:
        if self._closed or self._exhausted:
            raise WebSocketClosedError(WS_CLOSE_NORMAL, "SSE stream closed")

        buf = _SseEventBuffer(max_bytes=self._handle.max_message_bytes)
        try:
            event_payload = await self._read_next_event(buf)
        except FeatureStreamError:
            raise
        except httpx.TimeoutException as exc:
            raise TimeoutError(_sanitize_transport_message(str(exc))) from exc
        except httpx.HTTPError as exc:
            self._exhausted = True
            raise WebSocketClosedError(1006, _sanitize_transport_message(str(exc))) from exc

        if event_payload is not None:
            return event_payload

        self._exhausted = True
        raise WebSocketClosedError(1006, "SSE stream ended")

    async def close(self, code: int = WS_CLOSE_NORMAL, reason: str = "") -> None:
        del code, reason
        if self._closed:
            return
        self._closed = True
        self._exhausted = True
        try:
            await self._handle.stream_cm.__aexit__(None, None, None)
        finally:
            if self._handle.owned_client is not None:
                await self._handle.owned_client.aclose()


def _create_sse_client(
    request: SseConnectRequest,
    http_client: httpx.AsyncClient | None,
) -> tuple[httpx.AsyncClient, httpx.AsyncClient | None]:
    if http_client is not None:
        return http_client, None
    owned = httpx.AsyncClient(
        timeout=httpx.Timeout(
            connect=request.open_timeout_seconds,
            read=None,
            write=request.open_timeout_seconds,
            pool=request.open_timeout_seconds,
        ),
        follow_redirects=False,
    )
    return owned, owned


async def open_sse_stream_connection(
    request: SseConnectRequest,
    *,
    http_client: httpx.AsyncClient | None = None,
) -> WebSocketConnection:
    """Open an SSE stream against ``GET /api/v1/streaming/features`` with ``Accept: text/event-stream``."""
    headers = dict(request.headers)
    headers["Accept"] = _SSE_ACCEPT
    headers.setdefault("Cache-Control", "no-cache")
    if request.last_event_id:
        headers.setdefault("Last-Event-ID", request.last_event_id)

    client, owned_client = _create_sse_client(request, http_client)
    stream_cm = client.stream("GET", request.url, headers=headers)
    try:
        response = await stream_cm.__aenter__()
    except httpx.TimeoutException as exc:
        if owned_client is not None:
            await owned_client.aclose()
        raise TimeoutError(_sanitize_transport_message(str(exc))) from exc
    except httpx.HTTPError as exc:
        if owned_client is not None:
            await owned_client.aclose()
        raise WebSocketHandshakeError(
            f"SSE stream connection failed ({_sanitize_transport_message(str(exc))}).",
            disposition="retryable",
        ) from exc

    if response.is_error:
        status_code = response.status_code
        await stream_cm.__aexit__(None, None, None)
        if owned_client is not None:
            await owned_client.aclose()
        disposition: HandshakeDisposition = (
            "retryable" if status_code in _RETRYABLE_SSE_STATUSES else "terminal"
        )
        raise WebSocketHandshakeError(
            f"SSE stream handshake failed (HTTP {status_code}).",
            status_code=status_code,
            disposition=disposition,
        )

    return _HttpxSseConnection(
        _SseStreamHandle(
            stream_cm=stream_cm,
            response=response,
            max_message_bytes=request.max_message_bytes,
            owned_client=owned_client,
        )
    )
