"""Server-Sent Events (SSE) fallback transport for real-time FeatureStream."""

from __future__ import annotations

import json
from collections import deque
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field
from typing import Any

import httpx

from honua_sdk._default_transport import AsyncDefaultTransport
from honua_sdk._http import HTTP_LIBRARY_ERRORS
from honua_sdk._json_parse_errors import JSON_PARSE_ERRORS
from honua_sdk._masked_printing import print_without_credentials
from honua_sdk._redaction import redact_text

from ._events import DEFAULT_MAX_MESSAGE_BYTES, FeatureStreamError
from ._transport import (
    WS_CLOSE_NORMAL,
    HandshakeDisposition,
    WebSocketClosedError,
    WebSocketConnection,
    WebSocketHandshakeError,
)

_RETRYABLE_SSE_STATUSES = frozenset({408, 429, 500, 502, 503, 504})
_HTTP_OK = 200
_SSE_ACCEPT = "text/event-stream"
_MAX_CONTROL_LINE_BYTES = 4096


@print_without_credentials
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
    except JSON_PARSE_ERRORS:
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
        self._chunks: AsyncIterator[bytes] = handle.response.aiter_bytes()
        self._buf = _SseEventBuffer(max_bytes=handle.max_message_bytes)
        self._line_buf = bytearray()
        self._ready_events: deque[str] = deque()
        self._saw_cr = False
        self._chunks_done = False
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

    def _complete_line(self) -> None:
        line = bytes(self._line_buf).decode("utf-8", errors="replace")
        self._line_buf.clear()
        if line:
            self._buf.feed_line(line)
            return
        flushed = self._buf.flush()
        if flushed is not None:
            self._ready_events.append(self._consume_flushed(flushed))
            return
        self._buf.reset()

    def _append_bounded_segment(self, segment: bytes) -> None:
        if not segment:
            return
        current_buffered = self._buf.buffered_bytes
        new_len = len(self._line_buf) + len(segment)
        head = bytes(self._line_buf[:6]) + segment[: max(0, 6 - len(self._line_buf))]
        if head.startswith(b"data:"):
            prefix_len = 6 if head.startswith(b"data: ") else 5
            payload_bytes = max(0, new_len - prefix_len) + (1 if current_buffered > 0 else 0)
            if current_buffered + payload_bytes > self._handle.max_message_bytes:
                self._line_buf.clear()
                self._buf.reset()
                raise FeatureStreamError(
                    "message-too-large",
                    f"Received SSE event exceeding limit of {self._handle.max_message_bytes} bytes.",
                )
        elif new_len > max(self._handle.max_message_bytes, _MAX_CONTROL_LINE_BYTES):
            limit = max(self._handle.max_message_bytes, _MAX_CONTROL_LINE_BYTES)
            self._line_buf.clear()
            self._buf.reset()
            raise FeatureStreamError(
                "message-too-large",
                f"Received SSE line exceeding limit of {limit} bytes.",
            )
        self._line_buf.extend(segment)

    def _feed_chunk_bytes(self, chunk: bytes) -> None:
        if not chunk:
            return
        pos = 0
        if self._saw_cr:
            self._saw_cr = False
            if chunk[0:1] == b"\n":
                pos = 1
        total = len(chunk)
        while pos < total:
            nl = chunk.find(b"\n", pos)
            cr = chunk.find(b"\r", pos)
            if nl == -1 and cr == -1:
                self._append_bounded_segment(chunk[pos:])
                return
            if cr != -1 and (nl == -1 or cr < nl):
                self._append_bounded_segment(chunk[pos:cr])
                self._complete_line()
                if cr + 1 < total and chunk[cr + 1 : cr + 2] == b"\n":
                    pos = cr + 2
                elif cr + 1 == total:
                    self._saw_cr = True
                    return
                else:
                    pos = cr + 1
            else:
                self._append_bounded_segment(chunk[pos:nl])
                self._complete_line()
                pos = nl + 1

    async def _read_next_event(self) -> str | None:
        """Return the next event that ended with an empty line. The rest of a stream that was cut off is no event."""
        if self._ready_events:
            return self._ready_events.popleft()
        if not self._chunks_done:
            async for chunk in self._chunks:
                self._feed_chunk_bytes(chunk)
                if self._ready_events:
                    return self._ready_events.popleft()
            self._chunks_done = True
        return None

    async def recv(self) -> str | bytes:
        if self._closed or self._exhausted:
            raise WebSocketClosedError(WS_CLOSE_NORMAL, "SSE stream closed")

        try:
            event_payload = await self._read_next_event()
        except FeatureStreamError:
            raise
        except httpx.TimeoutException as exc:
            raise TimeoutError(redact_text(str(exc))) from exc
        except HTTP_LIBRARY_ERRORS as exc:
            self._exhausted = True
            raise WebSocketClosedError(1006, redact_text(str(exc))) from exc

        if event_payload is not None:
            return event_payload

        self._exhausted = True
        if self._buf.data_lines or self._line_buf:
            raise WebSocketClosedError(1006, "SSE stream ended mid-event")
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
        transport=AsyncDefaultTransport(),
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
    stream_cm = client.stream("GET", request.url, headers=headers, follow_redirects=False)
    try:
        response = await stream_cm.__aenter__()
    except httpx.TimeoutException as exc:
        if owned_client is not None:
            await owned_client.aclose()
        raise TimeoutError(redact_text(str(exc))) from exc
    except HTTP_LIBRARY_ERRORS as exc:
        if owned_client is not None:
            await owned_client.aclose()
        raise WebSocketHandshakeError(
            f"SSE stream connection failed ({redact_text(str(exc))}).",
            disposition="retryable",
        ) from exc

    if response.status_code != _HTTP_OK:
        status_code = response.status_code
        try:
            await stream_cm.__aexit__(None, None, None)
        finally:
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
