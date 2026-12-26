"""Async real-time FeatureStream WebSocket client with auto-reconnect and resume."""

from __future__ import annotations

import contextlib
import json
import time
import uuid
from collections.abc import AsyncIterator, Mapping
from types import TracebackType
from typing import Any, Literal

import anyio
import httpx

from honua_sdk._default_transport import AsyncDefaultTransport
from honua_sdk._http import (
    HTTP_LIBRARY_ERRORS,
    _resolve_dynamic_auth_headers_async,
    build_sensitive_auth_headers,
    to_http_error,
)
from honua_sdk._redaction import redact_text
from honua_sdk._responses import decode_json

from ._events import (
    FeatureChangeEvent,
    FeatureStreamError,
    FeatureStreamEvent,
    HeartbeatEvent,
    SnapshotBeginEvent,
    SnapshotEndEvent,
    SnapshotEvent,
    SnapshotFeatureEvent,
    StreamResetEvent,
    StreamStatusEvent,
    parse_stream_frame,
)
from ._models import (
    DEFAULT_HEARTBEAT_TIMEOUT_SECONDS,
    FeatureStreamCapabilities,
    FeatureStreamConfig,
    SubscriptionFilter,
)
from ._sse import SseConnectRequest, open_sse_stream_connection
from ._transport import (
    WS_CLOSE_NORMAL,
    WS_CLOSE_POLICY_VIOLATION,
    WebSocketClosedError,
    WebSocketConnection,
    WebSocketConnectRequest,
    WebSocketHandshakeError,
    build_stream_connect_url,
    default_websocket_connect,
    resolve_stream_endpoints,
)

_NON_RETRYABLE_CLOSE_CODES = frozenset({WS_CLOSE_NORMAL, WS_CLOSE_POLICY_VIOLATION})
_AUTH_ERROR_STATUSES = frozenset({401, 403})
#: A connection that stays open this long has recovered, also when nothing changes at the server.
_STABLE_CONNECTION_SECONDS = 30.0
# How the server starts the reason why a subscription can have no baseline, or got only a part of it.
_INCOMPLETE_BASELINE_PREFIX = "the baseline snapshot was incomplete"
_NO_BASELINE_MESSAGES = ("snapshot subscriptions ", _INCOMPLETE_BASELINE_PREFIX)
ActiveStreamTransport = Literal["websocket", "sse"]


class AsyncFeatureStreamClient:
    """Async WebSocket client for Honua Server's FeatureStream endpoint."""

    def __init__(self, config: FeatureStreamConfig) -> None:
        self._config = config
        self._endpoints = resolve_stream_endpoints(
            config.base_url,
            credential_mode=config.credential_mode,
            insecure_policy=config.insecure_policy,
        )
        self._connection: WebSocketConnection | None = None
        self._active_transport: ActiveStreamTransport | None = None
        self._closed = False
        self._session_id: str | None = None
        self._last_resume_cursor: str | None = (
            config.subscription.cursor if config.subscription is not None else None
        )
        self._last_sequence: int | None = None
        self._connected_at = 0.0
        self._was_useful = False
        self._reset_head: str | None = None
        self._cursors_at_reset: Mapping[str | None, str | None] = {}
        self._follows_reset = False
        self._dynamic_subscriptions: dict[str, SubscriptionFilter] = {}
        self._subscription_cursors: dict[str, str] = {}
        self._moved_to_head: set[str] = set()
        self._baseline_retries: dict[str | None, int] = {}
        self._reconnect_for_baseline = False

    def __repr__(self) -> str:
        return f"AsyncFeatureStreamClient(url={self._endpoints.websocket_base_url!r})"

    @property
    def is_connected(self) -> bool:
        return self._connection is not None and not self._closed

    @property
    def active_transport(self) -> ActiveStreamTransport | None:
        """Transport currently backing the open stream (``'websocket'`` or ``'sse'``)."""
        return self._active_transport if self.is_connected else None

    @property
    def session_id(self) -> str | None:
        return self._session_id

    @property
    def last_resume_cursor(self) -> str | None:
        return self._last_resume_cursor or None

    @property
    def last_sequence(self) -> int | None:
        return self._last_sequence

    @property
    def active_subscriptions(self) -> Mapping[str, SubscriptionFilter]:
        return dict(self._dynamic_subscriptions)

    async def __aenter__(self) -> AsyncFeatureStreamClient:
        await self.connect()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.close()

    async def connect(self) -> None:
        """Open the FeatureStream connection (WebSocket, SSE, or auto fallback) and restore dynamic subscriptions."""
        self._closed = False
        if self._connection is not None:
            return
        self._reset_head = None
        self._follows_reset = False
        self._moved_to_head.clear()
        await self._open_connection()
        self._connected_at = time.monotonic()
        self._was_useful = False

    async def _open_connection(self) -> None:
        headers = await self._build_headers()
        query = self._build_initial_query_params()
        mode = self._config.transport
        if mode == "sse":
            await self._connect_sse(headers=headers)
            return
        if mode == "websocket":
            await self._connect_websocket(headers=headers, query=query)
            return
        try:
            await self._connect_websocket(headers=headers, query=query)
        except (FeatureStreamError, WebSocketHandshakeError, OSError) as exc:
            if not self._falls_back_to_sse(exc):
                raise
            await self._connect_sse(headers=headers)

    def _falls_back_to_sse(self, error: Exception) -> bool:
        """Whether server-sent events can take over: never past a refused sign-in, nor for several subscriptions."""
        if isinstance(error, FeatureStreamError) and error.code != "missing-dependency":
            return False
        if isinstance(error, WebSocketHandshakeError) and error.status_code in _AUTH_ERROR_STATUSES:
            return False
        return self._fits_one_sse_stream()

    def _fits_one_sse_stream(self) -> bool:
        return not self._dynamic_subscriptions or (
            self._config.subscription is None and len(self._dynamic_subscriptions) == 1
        )

    async def _connect_websocket(
        self,
        *,
        headers: Mapping[str, str],
        query: Mapping[str, str],
    ) -> None:
        url = build_stream_connect_url(self._endpoints.websocket_base_url, query)
        request = WebSocketConnectRequest(
            url=url,
            headers=headers,
            max_message_bytes=self._config.max_message_bytes,
            open_timeout_seconds=self._config.open_timeout_seconds,
        )
        factory = self._config.connection_factory or default_websocket_connect
        self._connection = await factory(request)
        self._active_transport = "websocket"
        try:
            await self._replay_dynamic_subscriptions()
        except BaseException:
            await self._drop_connection("replay failed")
            raise

    async def _connect_sse(self, *, headers: Mapping[str, str]) -> None:
        query, resume_cursor = self._build_sse_query_params()
        sse_base = self._endpoints.sse_base_url or self._endpoints.websocket_base_url.replace(
            "wss://", "https://", 1
        ).replace("ws://", "http://", 1)
        url = build_stream_connect_url(sse_base, query)
        sse_request = SseConnectRequest(
            url=url,
            headers=headers,
            max_message_bytes=self._config.max_message_bytes,
            open_timeout_seconds=self._config.open_timeout_seconds,
            last_event_id=resume_cursor,
        )
        self._connection = await open_sse_stream_connection(
            sse_request,
            http_client=self._config.http_client,
        )
        self._active_transport = "sse"

    async def close(self) -> None:
        """Close the stream and suppress further reconnect attempts."""
        self._closed = True
        self._baseline_retries.clear()
        self._reconnect_for_baseline = False
        await self._drop_connection("client closed")

    async def ping(self) -> None:
        """Send a FeatureStream ``ping`` control frame."""
        await self._send_control({"type": "ping"})

    async def subscribe(
        self,
        subscription: SubscriptionFilter,
        *,
        subscription_id: str | None = None,
    ) -> str:
        """Send a ``subscribe`` control frame and register it for reconnect replay."""
        resolved_id = subscription_id.strip() if subscription_id else uuid.uuid4().hex
        if not resolved_id:
            raise ValueError("subscription_id must be non-empty when provided.")
        frame = subscription.to_subscribe_frame(subscription_id=resolved_id)
        await self._send_control(frame)
        self._moved_to_head.discard(resolved_id)
        self._baseline_retries.pop(resolved_id, None)
        self._dynamic_subscriptions[resolved_id] = subscription
        if subscription.cursor:
            self._subscription_cursors[resolved_id] = subscription.cursor
        return resolved_id

    async def unsubscribe(self, subscription_id: str) -> None:
        """Send an ``unsubscribe`` control frame and drop reconnect replay state."""
        resolved_id = subscription_id.strip()
        if not resolved_id:
            raise ValueError("subscription_id must be non-empty.")
        self._dynamic_subscriptions.pop(resolved_id, None)
        self._subscription_cursors.pop(resolved_id, None)
        self._moved_to_head.discard(resolved_id)
        self._baseline_retries.pop(resolved_id, None)
        await self._send_control({"type": "unsubscribe", "subscriptionId": resolved_id})

    async def get_capabilities(self) -> FeatureStreamCapabilities:
        """Fetch ``GET /api/v1/streaming/features/capabilities``."""
        headers = await self._build_headers()
        headers.setdefault("Accept", "application/json")
        url = self._endpoints.capabilities_url
        try:
            if self._config.http_client is not None:
                response = await self._config.http_client.get(url, headers=headers, follow_redirects=False)
            else:
                async with httpx.AsyncClient(
                    transport=AsyncDefaultTransport(),
                    timeout=self._config.open_timeout_seconds,
                    follow_redirects=False,
                ) as owned:
                    response = await owned.get(url, headers=headers)
        except HTTP_LIBRARY_ERRORS as exc:
            raise FeatureStreamError("capabilities-failed", redact_text(str(exc))) from exc
        if not response.is_success:
            raise to_http_error(response)
        payload = decode_json(response)
        if not isinstance(payload, Mapping):
            raise FeatureStreamError("invalid-capabilities", "Capabilities response must be a JSON object.")
        return FeatureStreamCapabilities.from_dict(payload)

    def __aiter__(self) -> AsyncIterator[FeatureStreamEvent]:
        return self._iterate_events()

    async def _iterate_events(self) -> AsyncIterator[FeatureStreamEvent]:
        if not self.is_connected and not self._closed:
            await self.connect()
        attempt = 0
        while not self._closed:
            try:
                raw_frame = await self._recv_with_heartbeat()
                event = parse_stream_frame(raw_frame, max_message_bytes=self._config.max_message_bytes)
                self._record_event_progress(event)
                await self._restore_dropped_subscription(event)
                yield event
                if self._reconnect_for_baseline and not self._closed:
                    self._reconnect_for_baseline = False
                    await self._drop_connection("baseline retry")
                    await self._open_connection()
                    self._connected_at = time.monotonic()
            except WebSocketClosedError as exc:
                if self._closed or exc.code in _NON_RETRYABLE_CLOSE_CODES:
                    await self._drop_connection("closed")
                    if not self._closed and exc.code == WS_CLOSE_POLICY_VIOLATION:
                        raise FeatureStreamError(
                            "policy-violation",
                            exc.reason or "Stream closed due to policy violation.",
                        ) from exc
                    return
                attempt = await self._reconnect_after_failure(attempt, exc)
            except (OSError, TimeoutError) as exc:
                if self._closed:
                    return
                attempt = await self._reconnect_after_failure(attempt, exc)

    async def _recv_with_heartbeat(self) -> str | bytes:
        connection = self._require_connection()
        ping_interval = (
            None if self._active_transport == "sse" else self._config.heartbeat_interval_seconds
        )
        dead_timeout = self._config.heartbeat_timeout_seconds
        if ping_interval is None and dead_timeout is None:
            return await connection.recv()
        idle_elapsed = 0.0
        step = ping_interval if ping_interval is not None else (dead_timeout or DEFAULT_HEARTBEAT_TIMEOUT_SECONDS)
        while True:
            remaining_limit = None if dead_timeout is None else max(0.0, dead_timeout - idle_elapsed)
            wait_budget = step if remaining_limit is None else min(step, remaining_limit)
            with anyio.move_on_after(wait_budget) as scope:
                return await connection.recv()
            if not scope.cancelled_caught:
                raise TimeoutError("FeatureStream receive timed out.")
            idle_elapsed += wait_budget
            if dead_timeout is not None and idle_elapsed >= dead_timeout:
                raise TimeoutError("FeatureStream heartbeat liveness timeout exceeded.")
            if ping_interval is not None and self._active_transport != "sse":
                await self.ping()

    async def _reconnect_after_failure(self, previous_attempt: int, cause: BaseException) -> int:
        await self._drop_connection("reconnecting")
        attempt = 1 if self._had_recovered() else previous_attempt + 1
        policy = self._config.reconnect
        if not policy.can_retry(attempt):
            raise FeatureStreamError(
                "disconnected",
                f"FeatureStream disconnected and reconnect attempts exhausted ({attempt - 1}).",
            ) from cause
        sleeper = self._config.sleep or anyio.sleep
        while not self._closed:
            delay = policy.delay_for_attempt(attempt)
            if delay > 0:
                await sleeper(delay)
            if self._closed:
                return attempt
            try:
                await self.connect()
                return attempt
            except (OSError, TimeoutError, WebSocketClosedError, WebSocketHandshakeError) as exc:
                await self._drop_connection("reconnecting")
                if isinstance(exc, WebSocketHandshakeError) and not exc.retryable:
                    raise
                attempt += 1
                if not policy.can_retry(attempt):
                    raise FeatureStreamError(
                        "reconnect-failed",
                        f"FeatureStream failed to reconnect after {attempt - 1} attempts.",
                    ) from exc
        return attempt

    def _had_recovered(self) -> bool:
        """Whether the last connection was of use, so that its loss starts a new count of attempts."""
        return self._was_useful or time.monotonic() - self._connected_at >= _STABLE_CONNECTION_SECONDS

    async def _drop_connection(self, reason: str) -> None:
        connection = self._connection
        self._connection = None
        self._active_transport = None
        if connection is not None:
            try:
                await connection.close(WS_CLOSE_NORMAL, reason)
            except (WebSocketClosedError, OSError):
                return

    async def _replay_dynamic_subscriptions(self) -> None:
        for subscription_id in self._dynamic_subscriptions:
            await self._replay_subscription(subscription_id)

    async def _replay_subscription(self, subscription_id: str) -> None:
        frame = self._dynamic_subscriptions[subscription_id].to_subscribe_frame(
            subscription_id=subscription_id,
            cursor_override=self._subscription_cursors.get(subscription_id),
        )
        await self._send_control(frame)

    async def _restore_dropped_subscription(self, event: FeatureStreamEvent) -> None:
        """Ask again for a subscription that the server dropped after a part of its baseline, now from the head.

        The server drops it before it sends the error, and keeps the connection open. If the connection is lost
        meanwhile, the next one asks for the subscription.
        """
        if not isinstance(event, StreamStatusEvent) or event.status != "error":
            return
        subscription_id = event.subscription_id
        if subscription_id not in self._moved_to_head or self._active_transport != "websocket":
            return
        self._moved_to_head.discard(subscription_id)
        with contextlib.suppress(WebSocketClosedError, OSError):
            await self._replay_subscription(subscription_id)

    async def _send_control(self, frame: Mapping[str, Any]) -> None:
        connection = self._require_connection()
        serialized = json.dumps(frame, separators=(",", ":"))
        encoded_size = len(serialized.encode("utf-8"))
        if encoded_size > self._config.max_control_frame_bytes:
            raise FeatureStreamError(
                "control-frame-too-large",
                f"Control frame of {encoded_size} bytes exceeds limit of {self._config.max_control_frame_bytes}.",
            )
        await connection.send(serialized)

    def _require_connection(self) -> WebSocketConnection:
        if self._connection is None or self._closed:
            raise FeatureStreamError("not-connected", "FeatureStream client is not connected.")
        return self._connection

    async def _build_headers(self) -> dict[str, str]:
        headers: dict[str, str] = dict(self._config.extra_headers)
        headers.update(build_sensitive_auth_headers(api_key=self._config.api_key, bearer_token=None))
        if self._config.auth_provider is not None:
            headers.update(await _resolve_dynamic_auth_headers_async(self._config.auth_provider))
        return headers

    def _build_sse_query_params(self) -> tuple[dict[str, str], str | None]:
        if self._dynamic_subscriptions:
            if not self._fits_one_sse_stream():
                raise FeatureStreamError(
                    "unsupported-operation",
                    "SSE fallback cannot multiplex multiple subscriptions; WebSocket transport is required.",
                )
            sub_id, sub_filter = next(iter(self._dynamic_subscriptions.items()))
            resume = self._subscription_cursors.get(sub_id) or self._last_resume_cursor
            return (
                sub_filter.to_query_params(
                    cursor_override=resume,
                    client_label=self._config.client_label,
                ),
                resume,
            )
        return self._build_initial_query_params(), self._last_resume_cursor

    def _build_initial_query_params(self) -> dict[str, str]:
        if self._config.subscription is not None:
            return self._config.subscription.to_query_params(
                cursor_override=self._last_resume_cursor,
                client_label=self._config.client_label,
            )
        params: dict[str, str] = {}
        if self._last_resume_cursor:
            params["cursor"] = self._last_resume_cursor
        if self._config.client_label:
            params["clientLabel"] = self._config.client_label
        return params

    def _record_event_progress(self, event: FeatureStreamEvent) -> None:
        follows_reset, self._follows_reset = self._follows_reset, isinstance(event, StreamResetEvent)
        if isinstance(event, StreamStatusEvent):
            self._session_id = event.session_id or self._session_id
            if event.status == "error" and follows_reset and self._is_without_baseline(event):
                self._skip_to_reset_head(event.subscription_id)
            elif event.status == "error" and event.message.casefold().startswith(_INCOMPLETE_BASELINE_PREFIX):
                self._retry_initial_baseline(event.subscription_id)
        elif isinstance(event, HeartbeatEvent):
            self._was_useful = True
        elif isinstance(event, StreamResetEvent):
            self._replace_plain_number_cursors(event.head)
            self._reset_head = event.head
            self._cursors_at_reset = self._current_cursors()
        elif isinstance(event, SnapshotEndEvent | SnapshotEvent) and not event.complete:
            self._last_sequence = event.sequence
            self._skip_to_reset_head(event.subscription_id)
        elif isinstance(event, FeatureChangeEvent | SnapshotEndEvent | SnapshotEvent):
            self._baseline_retries.pop(self._own_id(event.subscription_id), None)
            before = (self._current_cursors(), self._last_sequence)
            self._update_cursor_state(event.resume_cursor, event.sequence, event.subscription_id)
            after = (self._current_cursors(), self._last_sequence)
            self._was_useful = self._was_useful or before != after
        elif isinstance(event, SnapshotBeginEvent | SnapshotFeatureEvent):
            self._last_sequence = event.sequence

    def _current_cursors(self) -> dict[str | None, str | None]:
        """Return the cursor of each dynamic subscription, and under ``None`` that of the stream itself."""
        cursors: dict[str | None, str | None] = {None: self._last_resume_cursor}
        cursors.update(self._subscription_cursors)
        return cursors

    def _own_id(self, subscription_id: str | None) -> str | None:
        """Return the dynamic subscription that *subscription_id* names, or ``None`` for the stream itself."""
        if self._active_transport == "sse" and len(self._dynamic_subscriptions) == 1:
            return next(iter(self._dynamic_subscriptions))
        return subscription_id if subscription_id in self._dynamic_subscriptions else None

    def _is_without_baseline(self, refusal: StreamStatusEvent) -> bool:
        """Whether the server never gives a baseline to the subscription that *refusal* names.

        It gives one only to named layers without a filter. The rules for the user's rows and the
        source of a layer can rule it out too, and only the message of the server says so.
        """
        own_id = self._own_id(refusal.subscription_id)
        wanted = self._config.subscription if own_id is None else self._dynamic_subscriptions[own_id]
        if wanted is None or not wanted.layer_ids or wanted.bbox or wanted.filter or wanted.datetime:
            return True
        return refusal.message.casefold().startswith(_NO_BASELINE_MESSAGES)

    def _skip_to_reset_head(self, subscription_id: str | None) -> None:
        """Continue a subscription at the head of the last reset, once the server cannot give it a baseline.

        A subscription that had no cursor at the reset, or has moved since, was not the one that was reset.
        """
        own_id = self._own_id(subscription_id)
        cursor = self._current_cursors().get(own_id)
        if self._reset_head and cursor and cursor == self._cursors_at_reset.get(own_id):
            self._update_cursor_state(self._reset_head, None, subscription_id)
            if own_id is not None:
                self._moved_to_head.add(own_id)

    def _retry_initial_baseline(self, subscription_id: str | None) -> None:
        """Retry a subscription whose first baseline failed before any cursor was established."""
        own_id = self._own_id(subscription_id)
        is_initial = subscription_id is None or (
            self._config.subscription is not None and subscription_id == "default"
        )
        if own_id is None and not is_initial:
            return
        if self._current_cursors().get(own_id) is not None or self._baseline_retries.get(own_id, 0) >= 1:
            return
        self._baseline_retries[own_id] = 1
        if own_id is not None and self._active_transport == "websocket":
            self._moved_to_head.add(own_id)
        else:
            self._reconnect_for_baseline = True

    def _replace_plain_number_cursors(self, head: str) -> None:
        """Start at *head* where the server cannot resume, because the cursor is a number without a family.

        A reset does not name its subscription. One with an expired cursor gets a baseline, whose
        end moves the cursor. Until then the old cursor stays, so that a baseline that was cut off
        is sent again.
        """
        if self._last_resume_cursor and self._last_resume_cursor.isascii() and self._last_resume_cursor.isdigit():
            self._last_resume_cursor = head
        for subscription_id, sub_filter in self._dynamic_subscriptions.items():
            cursor = self._subscription_cursors.get(subscription_id) or sub_filter.cursor
            if cursor and cursor.isascii() and cursor.isdigit():
                self._subscription_cursors[subscription_id] = head

    def _update_cursor_state(
        self,
        resume_cursor: str | None,
        sequence: int | None,
        subscription_id: str | None,
    ) -> None:
        if sequence is not None:
            self._last_sequence = sequence
        if not resume_cursor:
            return
        if subscription_id and subscription_id in self._dynamic_subscriptions:
            self._subscription_cursors[subscription_id] = resume_cursor
        elif self._active_transport == "sse" and len(self._dynamic_subscriptions) == 1:
            only_sub_id = next(iter(self._dynamic_subscriptions))
            self._subscription_cursors[only_sub_id] = resume_cursor
            self._last_resume_cursor = resume_cursor
        else:
            self._last_resume_cursor = resume_cursor
