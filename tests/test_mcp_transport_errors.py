"""Every failed MCP exchange raises ``HonuaMcpError`` with the reason that the server or the transport gave."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
import pytest

from honua_sdk.agent_tools.mcp_client import (
    MCP_SESSION_HEADER,
    AsyncHonuaMcpClient,
    HonuaMcpClient,
    HonuaMcpError,
    McpClientConfig,
)

_SECRET = "abcdefgh12345678"
_CONFIG = McpClientConfig(endpoint_url="https://gis.example.test/mcp", timeout=0.5)
_INITIALIZED = {"protocolVersion": "2025-03-26", "capabilities": {}, "serverInfo": {"name": "s", "version": "1"}}

Handler = Callable[[httpx.Request], httpx.Response]

#: What fails: the request itself, the notification after ``initialize``, or the end of the session.
_FAILING_STEPS = ("tools/list", "notifications/initialized", "terminate")


def _step(request: httpx.Request) -> str:
    return "terminate" if request.method == "DELETE" else str(json.loads(request.content)["method"])


def _failing_at(failing_step: str, fail: Handler) -> Handler:
    def handle(request: httpx.Request) -> httpx.Response:
        if _step(request) == failing_step:
            return fail(request)
        answer = {"jsonrpc": "2.0", "id": 1, "result": _INITIALIZED}
        return httpx.Response(200, headers={MCP_SESSION_HEADER: "session-1"}, json=answer)

    return handle


@pytest.fixture(params=[HonuaMcpClient, AsyncHonuaMcpClient])
def error_at(request: pytest.FixtureRequest) -> Callable[[str, Handler], Awaitable[HonuaMcpError]]:
    """Return the error that one client raises when *step* fails."""

    async def run(step: str, fail: Handler) -> HonuaMcpError:
        transport = httpx.MockTransport(_failing_at(step, fail))
        with pytest.raises(HonuaMcpError) as raised:
            if request.param is HonuaMcpClient:
                with HonuaMcpClient(_CONFIG, transport=transport) as client:
                    if step == "tools/list":
                        client.list_tools()
                    client.initialize()
                    client.terminate_session()
            else:
                async with AsyncHonuaMcpClient(_CONFIG, transport=transport) as async_client:
                    if step == "tools/list":
                        await async_client.list_tools()
                    await async_client.initialize()
                    await async_client.terminate_session()
        return raised.value

    return run


def _raise(error: Exception) -> Handler:
    def fail(_request: httpx.Request) -> httpx.Response:
        raise error

    return fail


@pytest.mark.anyio
@pytest.mark.parametrize("step", _FAILING_STEPS)
@pytest.mark.parametrize(
    "library_error",
    [
        httpx.ConnectError("connection refused"),
        httpx.InvalidURL("bad redirect target"),
        httpx.StreamError("stream was closed"),
        httpx.CookieConflict("two cookies share a name"),
    ],
    ids=lambda error: type(error).__name__,
)
async def test_every_library_error_becomes_an_mcp_error(error_at: Any, step: str, library_error: Exception) -> None:
    error = await error_at(step, _raise(library_error))
    assert str(library_error) in str(error)
    assert error.__cause__ is library_error


@pytest.mark.anyio
@pytest.mark.parametrize("step", _FAILING_STEPS)
async def test_a_timeout_states_path_limit_and_attempts(error_at: Any, step: str) -> None:
    def time_out(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("", request=request)

    text = str(await error_at(step, time_out))
    assert "/mcp timed out after 1 attempt (read limit: 0.5 seconds)" in text


@pytest.mark.anyio
@pytest.mark.parametrize("step", _FAILING_STEPS)
@pytest.mark.parametrize(
    "answer",
    [
        ({"title": "Unavailable", "detail": "The map store is offline."}, "The map store is offline."),
        ({"error": {"code": 503, "message": "Unavailable.", "details": ["Try at noon."]}}, "Unavailable. Try at noon."),
        ({"error": {"code": -32000, "message": "Unavailable.", "data": "Try at noon."}}, "Unavailable. Try at noon."),
        ({"error": "The map store is offline."}, "The map store is offline."),
        ("not an object", "Service Unavailable"),
    ],
)
async def test_an_http_error_carries_the_server_explanation(
    error_at: Any, step: str, answer: tuple[Any, str]
) -> None:
    body, explanation = answer
    error = await error_at(step, lambda _request: httpx.Response(503, json=body))
    assert explanation in str(error)
    assert error.status_code == 503


@pytest.mark.anyio
async def test_a_json_rpc_error_names_the_unknown_field(error_at: Any) -> None:
    rpc_error = {"code": -32602, "message": "Invalid params", "data": {"errors": {"where": ["No field zoning_cod."]}}}
    answer = {"jsonrpc": "2.0", "id": 1, "error": rpc_error}
    error = await error_at("tools/list", lambda _request: httpx.Response(200, json=answer))
    assert str(error) == "Invalid params: where: No field zoning_cod."
    assert error.rpc_code == -32602


@pytest.mark.anyio
@pytest.mark.parametrize(
    "fail",
    [
        _raise(httpx.ConnectError(f"refused token={_SECRET}")),
        lambda _request: httpx.Response(503, json={"detail": f"refused token={_SECRET}"}),
        lambda _request: httpx.Response(200, json={"error": {"code": 1, "message": f"refused token={_SECRET}"}}),
    ],
    ids=["transport", "http", "json-rpc"],
)
async def test_credentials_in_the_reason_are_masked(error_at: Any, fail: Handler) -> None:
    text = str(await error_at("tools/list", fail))
    assert "refused" in text
    assert _SECRET not in text
