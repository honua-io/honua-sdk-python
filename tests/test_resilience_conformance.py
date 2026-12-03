"""Cross-SDK resilience conformance test suite (sync and async parity).

Verifies the canonical retry, backoff, Retry-After, idempotency-gating,
GeoServices-200-envelope, reactive-401-refresh, and failure-receipt contracts
against deterministic mock HTTP sequences for both ``HonuaClient`` and
``AsyncHonuaClient``.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from typing import Any

import httpx
import pytest

from honua_sdk import (
    AsyncHonuaClient,
    FailureKind,
    HonuaAuthError,
    HonuaClient,
    HonuaHttpError,
    HonuaRateLimitError,
    HonuaTransportError,
)
from honua_sdk._async_retry import AsyncRetryTransport
from honua_sdk._retry import RetryTransport
from honua_sdk._retry_core import (
    _DEFAULT_INITIAL_BACKOFF,
    _DEFAULT_MAX_BACKOFF,
    _DEFAULT_MAX_RETRIES,
    _DEFAULT_RETRY_METHODS,
    _DEFAULT_RETRY_STATUSES,
    compute_backoff,
    compute_delay,
)
from honua_sdk.auth import AsyncRefreshableBearerTokenProvider, RefreshableBearerTokenProvider


def test_resilience_default_constants_contract() -> None:
    """Lock the documented Python SDK resilience defaults."""
    assert _DEFAULT_MAX_RETRIES == 3
    assert _DEFAULT_INITIAL_BACKOFF == 0.5
    assert _DEFAULT_MAX_BACKOFF == 5.0
    assert _DEFAULT_RETRY_STATUSES == frozenset({429, 502, 503, 504})
    assert _DEFAULT_RETRY_METHODS == frozenset({"GET", "HEAD", "PUT", "DELETE", "OPTIONS"})


def test_exponential_backoff_ceiling_and_retry_after_conformance() -> None:
    # Deterministic schedule (jitter=False): 0.5, 1.0, 2.0, 4.0, 5.0 (clamped)
    schedule = [
        compute_backoff(attempt, backoff_initial=0.5, backoff_max=5.0, jitter=False)
        for attempt in range(5)
    ]
    assert schedule == [0.5, 1.0, 2.0, 4.0, 5.0]

    # Full jitter stays within [0, cap]
    for attempt, cap in enumerate(schedule):
        sample = compute_backoff(attempt, backoff_initial=0.5, backoff_max=5.0, jitter=True)
        assert 0.0 <= sample <= cap

    # Retry-After delta-seconds honored verbatim and clamped at backoff_max
    resp_short = httpx.Response(429, headers={"Retry-After": "1.5"})
    assert compute_delay(resp_short, 0, backoff_initial=0.5, backoff_max=5.0, jitter=True) == 1.5

    resp_clamped = httpx.Response(429, headers={"Retry-After": "120"})
    assert compute_delay(resp_clamped, 0, backoff_initial=0.5, backoff_max=5.0, jitter=True) == 5.0

    # RFC 7231 HTTP-date parsed and clamped
    future_dt = datetime.now(tz=UTC) + timedelta(seconds=60)
    resp_date = httpx.Response(503, headers={"Retry-After": format_datetime(future_dt, usegmt=True)})
    assert compute_delay(resp_date, 0, backoff_initial=0.5, backoff_max=5.0, jitter=True) == 5.0

    # Invalid Retry-After falls back to exponential backoff
    resp_bad = httpx.Response(429, headers={"Retry-After": "not-a-number"})
    assert compute_delay(resp_bad, 1, backoff_initial=0.5, backoff_max=5.0, jitter=False) == 1.0


@pytest.mark.parametrize("status_code", [429, 502, 503, 504])
def test_sync_retries_transient_statuses_and_succeeds(
    status_code: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("honua_sdk._retry.time.sleep", lambda _s: None)
    attempts = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts <= 2:
            return httpx.Response(status_code, headers={"X-Request-Id": f"req-{attempts}"})
        return httpx.Response(200, json={"ok": True})

    with HonuaClient("https://demo.honua.io", max_retries=3, transport=httpx.MockTransport(handler)) as client:
        assert client._request_json("GET", "/odata/Features") == {"ok": True}
    assert attempts == 3


@pytest.mark.anyio
@pytest.mark.parametrize("status_code", [429, 502, 503, 504])
async def test_async_retries_transient_statuses_and_succeeds(
    status_code: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def no_sleep(_s: float) -> None:
        return None

    monkeypatch.setattr("honua_sdk._async_retry.asyncio.sleep", no_sleep)
    attempts = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts <= 2:
            return httpx.Response(status_code, headers={"X-Request-Id": f"req-{attempts}"})
        return httpx.Response(200, json={"ok": True})

    async with AsyncHonuaClient("https://demo.honua.io", max_retries=3, transport=httpx.MockTransport(handler)) as client:
        assert await client._request_json("GET", "/odata/Features") == {"ok": True}
    assert attempts == 3


@pytest.mark.parametrize("status_code", [400, 401, 403, 404, 422, 500])
def test_non_retryable_statuses_fail_immediately(status_code: int) -> None:
    attempts = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(status_code, json={"detail": "terminal"})

    with HonuaClient("https://demo.honua.io", max_retries=3, transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(HonuaHttpError) as exc_info:
            client._request_json("GET", "/odata/Features")
    assert attempts == 1
    assert exc_info.value.status_code == status_code


def test_retry_budget_semantics_and_method_idempotency_gating(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("honua_sdk._retry.time.sleep", lambda _s: None)
    attempts = 0

    def always_429(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(429, headers={"Retry-After": "1", "X-Request-Id": "rl-1"})

    # max_retries=2 -> 1 initial + 2 retries = 3 total sends, raises HonuaRateLimitError with receipt
    with HonuaClient("https://demo.honua.io", max_retries=2, transport=httpx.MockTransport(always_429)) as client:
        with pytest.raises(HonuaRateLimitError) as exc_info:
            client._request_json("GET", "/odata/Features")
    assert attempts == 3
    assert exc_info.value.receipt is not None
    assert exc_info.value.receipt.kind is FailureKind.THROTTLED
    assert exc_info.value.receipt.correlation_id == "rl-1"
    assert exc_info.value.request_id == "rl-1"

    # max_retries=0 -> exactly 1 send
    attempts = 0
    with HonuaClient("https://demo.honua.io", max_retries=0, transport=httpx.MockTransport(always_429)) as client:
        with pytest.raises(HonuaRateLimitError):
            client._request_json("GET", "/odata/Features")
    assert attempts == 1

    # Non-idempotent POST is NOT retried by default (prevents duplicate writes)
    attempts = 0
    with HonuaClient("https://demo.honua.io", max_retries=3, transport=httpx.MockTransport(always_429)) as client:
        with pytest.raises(HonuaRateLimitError):
            client._request_json("POST", "/odata/Features", json_body={"Attributes": {}})
    assert attempts == 1


def test_geoservices_http_200_transient_envelope_and_transport_error_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("honua_sdk._retry.time.sleep", lambda _s: None)
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise httpx.ConnectError("reset by peer", request=request)
        if calls == 2:
            return httpx.Response(200, json={"error": {"code": 503, "message": "Service busy"}})
        return httpx.Response(200, json={"features": []})

    with HonuaClient("https://demo.honua.io", max_retries=3, transport=httpx.MockTransport(handler)) as client:
        result = client._request_json("GET", "/rest/services/parcels/FeatureServer/0/query")
    assert result == {"features": []}
    assert calls == 3

    # Transport exhaustion raises HonuaTransportError
    def always_timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    with HonuaClient("https://demo.honua.io", max_retries=1, transport=httpx.MockTransport(always_timeout)) as client:
        with pytest.raises(HonuaTransportError):
            client._request_json("GET", "/odata/Features")


@pytest.mark.anyio
async def test_reactive_401_auth_refresh_single_retry_sync_and_async() -> None:
    sync_tokens = iter(["expired-token", "fresh-token"])
    sync_provider = RefreshableBearerTokenProvider(lambda: next(sync_tokens))
    sync_auths: list[str | None] = []

    def sync_handler(request: httpx.Request) -> httpx.Response:
        auth = request.headers.get("authorization")
        sync_auths.append(auth)
        if auth == "Bearer expired-token":
            return httpx.Response(401, json={"detail": "expired"})
        return httpx.Response(200, json={"ok": True})

    with HonuaClient(
        "https://demo.honua.io",
        auth_provider=sync_provider,
        max_retries=0,
        transport=httpx.MockTransport(sync_handler),
    ) as client:
        assert client._request_json("GET", "/odata/Features") == {"ok": True}
    assert sync_auths == ["Bearer expired-token", "Bearer fresh-token"]

    # Async single-refresh guard: never loops infinitely if refreshed token is still 401
    async_tokens = iter(["bad-1", "bad-2", "bad-3"])

    async def _next_async_token() -> str:
        return next(async_tokens)

    async_provider = AsyncRefreshableBearerTokenProvider(_next_async_token)
    async_calls = 0

    def always_401(_request: httpx.Request) -> httpx.Response:
        nonlocal async_calls
        async_calls += 1
        return httpx.Response(401, json={"detail": "unauthorized"})

    async with AsyncHonuaClient(
        "https://demo.honua.io",
        auth_provider=async_provider,
        max_retries=0,
        transport=httpx.MockTransport(always_401),
    ) as client:
        with pytest.raises(HonuaAuthError):
            await client._request_json("GET", "/odata/Features")
    assert async_calls == 2


def test_retry_transport_sync_async_method_configuration_parity() -> None:
    sync_t = RetryTransport(httpx.MockTransport(lambda _r: httpx.Response(200)), retry_methods=frozenset({"get", "post"}))
    async_t = AsyncRetryTransport(
        httpx.MockTransport(lambda _r: httpx.Response(200)),
        retry_methods=frozenset({"get", "post"}),
    )
    assert sync_t.retry_methods == frozenset({"GET", "POST"})
    assert async_t.retry_methods == sync_t.retry_methods
    _unused: Any = (sync_t, async_t)
    assert _unused is not None
