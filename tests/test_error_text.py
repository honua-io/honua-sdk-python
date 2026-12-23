"""Errors say what the server explained, and a timeout says which request, which limit and how many attempts."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient, HonuaHttpError, HonuaTimeoutError
from honua_sdk._retry import RetryTransport
from honua_sdk.agent_tools import HonuaAgentToolkit
from honua_sdk.agent_tools._serialization import serialize_error
from honua_sdk.http import to_http_error, to_transport_error

_BASE_URL = "https://gis.example.test"
_UNKNOWN_FIELD = "Field 'zoning_cod' does not exist on layer 0."
_QUERY_ERROR = {"error": {"code": 400, "message": "Unable to run the query.", "details": [_UNKNOWN_FIELD]}}


def _client(body: Any, status: int = 200) -> HonuaClient:
    return HonuaClient(
        _BASE_URL, transport=httpx.MockTransport(lambda _request: httpx.Response(status, json=body)), max_retries=0
    )


@pytest.mark.parametrize("status", [200, 400])
def test_a_query_on_an_unknown_field_names_the_field(status: int) -> None:
    with _client(_QUERY_ERROR, status) as client, pytest.raises(HonuaHttpError) as raised:
        client.query_features("parcels", 0, where="zoning_cod = 'R1'")

    assert _UNKNOWN_FIELD in str(raised.value)
    assert raised.value.message == "Unable to run the query."
    assert raised.value.details == (_UNKNOWN_FIELD,)


def test_the_agent_tool_result_names_the_field() -> None:
    with _client(_QUERY_ERROR) as client:
        result = HonuaAgentToolkit(client).invoke(
            "honua_query_features", {"service_id": "parcels", "layer_id": 0, "where": "zoning_cod = 'R1'"}
        )
    assert result.error is not None
    assert _UNKNOWN_FIELD in result.error.message


@pytest.mark.parametrize(
    ("body", "details", "text"),
    [
        ({"error": {"message": "Bad.", "details": "One reason."}}, ("One reason.",), "Bad. One reason."),
        ({"error": {"message": "Bad.", "details": []}}, (), "Bad."),
        ({"error": {"message": "Bad.", "details": None}}, (), "Bad."),
        ({"error": {"message": "Bad", "details": ["One.", 2, "", "Two."]}}, ("One.", "Two."), "Bad: One. Two."),
        ({"error": {"message": "No field x.", "details": ["No field x."]}}, ("No field x.",), "No field x."),
        ({"title": "Bad", "detail": "No field x."}, ("No field x.",), "No field x."),
        (
            {"message": "Invalid.", "errors": {"where": ["No field x."]}},
            ("where: No field x.",),
            "Invalid. where: No field x.",
        ),
        (
            {"message": "Invalid.", "errors": [{"path": "where", "message": "No field x."}, "Also bad."]},
            ("where: No field x.", "Also bad."),
            "Invalid. where: No field x. Also bad.",
        ),
        ({"message": "Invalid.", "errors": {"": ["No field x."]}}, ("No field x.",), "Invalid. No field x."),
        ("plain text", (), "Bad Request"),
        (["a list"], (), "Bad Request"),
    ],
)
def test_details_come_from_every_form_of_error_body(body: Any, details: tuple[str, ...], text: str) -> None:
    error = to_http_error(httpx.Response(400, json=body))
    assert error.details == details
    assert str(error) == f"HTTP 400: {text}"


def test_details_are_masked() -> None:
    secret = "abcdefgh12345678"
    error = to_http_error(httpx.Response(400, json={"error": {"message": "Bad.", "details": [f"token={secret}"]}}))
    assert len(error.details) == 1
    assert secret not in f"{error} {error.details}"


@pytest.mark.parametrize(
    "errors",
    [
        {"api_key": ["password: abcdefgh12345678"]},
        {"api_key": ["abcdefgh12345678"]},
        [{"path": "api_key", "message": "password: abcdefgh12345678"}],
    ],
)
def test_a_field_named_like_a_credential_does_not_unmask_its_message(errors: Any) -> None:
    error = to_http_error(httpx.Response(400, json={"message": "Bad.", "errors": errors}))
    assert error.details[0].startswith("api_key: ")
    assert "abcdefgh12345678" not in f"{error} {error.details}"


class _AlwaysTimesOut(httpx.BaseTransport, httpx.AsyncBaseTransport):
    def handle_request(self, request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("", request=request)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("", request=request)


def _check_timeout(error: HonuaTimeoutError, attempts: str) -> None:
    assert str(error) == (
        "Transport error: GET /rest/services/parcels/FeatureServer/0/query timed out "
        f"after {attempts} (read limit: 0.5 seconds)."
    )
    assert error.request_path == "/rest/services/parcels/FeatureServer/0/query"
    assert error.limit_seconds == 0.5


@pytest.mark.parametrize(("max_retries", "attempts"), [(0, "1 attempt"), (2, "3 attempts")])
def test_a_timeout_states_path_limit_and_attempts(
    max_retries: int, attempts: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("honua_sdk._retry.time.sleep", lambda _seconds: None)
    with HonuaClient(_BASE_URL, transport=_AlwaysTimesOut(), timeout=0.5, max_retries=max_retries) as client:
        with pytest.raises(HonuaTimeoutError) as raised:
            client.query_features("parcels", 0)
    _check_timeout(raised.value, attempts)
    assert raised.value.attempts == max_retries + 1
    assert attempts in serialize_error(raised.value).message


@pytest.mark.anyio
async def test_an_async_timeout_states_path_limit_and_attempts(monkeypatch: pytest.MonkeyPatch) -> None:
    async def no_wait(_seconds: float) -> None:
        return None

    monkeypatch.setattr("honua_sdk._async_retry.asyncio.sleep", no_wait)
    async with AsyncHonuaClient(_BASE_URL, transport=_AlwaysTimesOut(), max_retries=2) as client:
        with pytest.raises(HonuaTimeoutError) as raised:
            await client.with_options(timeout=0.5).query_features("parcels", 0)
    _check_timeout(raised.value, "3 attempts")


def test_a_timeout_counts_the_retries_of_a_supplied_retry_transport(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("honua_sdk._retry.time.sleep", lambda _seconds: None)
    supplied = httpx.Client(base_url=_BASE_URL, transport=RetryTransport(_AlwaysTimesOut(), max_retries=1), timeout=httpx.Timeout(9, read=0.5))
    with supplied, HonuaClient(_BASE_URL, client=supplied) as client, pytest.raises(HonuaTimeoutError) as raised:
        client.query_features("parcels", 0)
    _check_timeout(raised.value, "2 attempts")


@pytest.mark.parametrize("error", [httpx.ReadTimeout("slow"), httpx.ConnectError("refused")])
def test_an_error_without_a_request_still_maps(error: Exception) -> None:
    mapped = to_transport_error(error)
    assert str(error) in str(mapped)


def test_a_timeout_without_a_limit_says_so_and_masks_the_path() -> None:
    secret = "abcdefgh12345678"
    request = httpx.Request("GET", f"{_BASE_URL}/download/token={secret}")
    error = to_transport_error(httpx.PoolTimeout("", request=request))
    assert isinstance(error, HonuaTimeoutError)
    assert "limit" not in str(error)
    assert error.limit_seconds is None
    assert secret not in f"{error} {error.request_path}"
