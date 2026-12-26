"""Regression tests for singleflight auth refresh, GET body retries, and mid-event SSE EOF."""

from __future__ import annotations

import anyio
import httpx
import pytest

from honua_sdk._async_retry import AsyncRetryTransport
from honua_sdk._auth_refresh import refresh_auth_headers_async
from honua_sdk._retry import RetryTransport
from honua_sdk._retry_core import WHOLE_BODY_EXTENSION
from honua_sdk.realtime._sse import _HttpxSseConnection, _SseStreamHandle
from honua_sdk.realtime._transport import WebSocketClosedError


class _CountingAsyncAuth:
    def __init__(self) -> None:
        self.token = "stale"
        self.refreshes = 0

    def auth_headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}

    async def refresh(self) -> None:
        self.refreshes += 1
        await anyio.sleep(0.02)
        self.token = f"fresh-{self.refreshes}"


@pytest.mark.anyio
async def test_ten_concurrent_auth_challenges_trigger_one_refresh() -> None:
    provider = _CountingAsyncAuth()
    trusted = ("https", "gis.example.com", None)
    requests = [
        httpx.Request("GET", f"https://gis.example.com/item/{idx}", headers={"Authorization": "Bearer stale"})
        for idx in range(10)
    ]
    results: list[bool] = []

    async def run_one(req: httpx.Request) -> None:
        results.append(await refresh_auth_headers_async(req, trusted_authority=trusted, auth_provider=provider))

    async with anyio.create_task_group() as tg:
        for req in requests:
            tg.start_soon(run_one, req)

    assert all(results)
    assert provider.refreshes == 1
    assert all(req.headers["Authorization"] == "Bearer fresh-1" for req in requests)


@pytest.mark.anyio
async def test_non_weakrefable_provider_shares_loop_fallback_lock() -> None:
    state = {"token": "stale", "refreshes": 0}

    class _SlottedAuth:
        __slots__ = ()

        def auth_headers(self) -> dict[str, str]:
            return {"Authorization": f"Bearer {state['token']}"}

        async def refresh(self) -> None:
            state["refreshes"] += 1
            await anyio.sleep(0.02)
            state["token"] = "fresh-slotted"

    provider = _SlottedAuth()
    trusted = ("https", "gis.example.com", None)
    requests = [
        httpx.Request("GET", f"https://gis.example.com/s/{idx}", headers={"Authorization": "Bearer stale"})
        for idx in range(5)
    ]

    async def run_one(req: httpx.Request) -> None:
        await refresh_auth_headers_async(req, trusted_authority=trusted, auth_provider=provider)

    async with anyio.create_task_group() as tg:
        for req in requests:
            tg.start_soon(run_one, req)

    assert state["refreshes"] == 1
    assert all(req.headers["Authorization"] == "Bearer fresh-slotted" for req in requests)


class _BodyFailThenOkStream(httpx.SyncByteStream):
    def __init__(self, *, fail: bool) -> None:
        self._fail = fail

    def __iter__(self):
        if self._fail:
            raise httpx.ReadError("connection reset mid-body")
        yield b'{"ok":true}'


def test_sync_get_body_read_error_is_retried() -> None:
    attempts = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(200, stream=_BodyFailThenOkStream(fail=attempts == 1))

    transport = RetryTransport(httpx.MockTransport(handler), max_retries=2, backoff_initial=0.0, jitter=False)
    response = transport.handle_request(
        httpx.Request("GET", "https://gis.example.com/data", extensions={WHOLE_BODY_EXTENSION: True})
    )
    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert attempts == 2


class _AsyncBodyFailThenOkStream(httpx.AsyncByteStream):
    def __init__(self, *, fail: bool) -> None:
        self._fail = fail

    async def __aiter__(self):
        if self._fail:
            raise httpx.ReadError("connection reset mid-body")
        yield b'{"ok":true}'


@pytest.mark.anyio
async def test_async_get_body_read_error_is_retried() -> None:
    attempts = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(200, stream=_AsyncBodyFailThenOkStream(fail=attempts == 1))

    transport = AsyncRetryTransport(
        httpx.MockTransport(handler), max_retries=2, backoff_initial=0.0, jitter=False
    )
    response = await transport.handle_async_request(
        httpx.Request("GET", "https://gis.example.com/data", extensions={WHOLE_BODY_EXTENSION: True})
    )
    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert attempts == 2


class _TruncatedSseStream(httpx.AsyncByteStream):
    async def __aiter__(self):
        yield b"event: feature-change\ndata: {\"partial\":true"


@pytest.mark.anyio
async def test_sse_eof_mid_event_reports_truncation() -> None:
    class _NoopCm:
        async def __aexit__(self, *args: object) -> None:
            return None

    response = httpx.Response(200, stream=_TruncatedSseStream())
    conn = _HttpxSseConnection(_SseStreamHandle(stream_cm=_NoopCm(), response=response, max_message_bytes=4096))
    with pytest.raises(WebSocketClosedError, match="mid-event"):
        await conn.recv()
