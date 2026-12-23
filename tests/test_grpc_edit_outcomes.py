"""An edit over gRPC whose reply is lost is repeated under its key, or reported as an unknown outcome."""

from __future__ import annotations

import inspect
import socketserver
from collections.abc import Iterator
from concurrent import futures
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from typing import Any

import pytest

from honua_sdk import (
    AsyncHonuaClient,
    HonuaClient,
    HonuaGrpcError,
    HonuaTimeoutError,
    HonuaTransportError,
)

grpc = pytest.importorskip("grpc")

from honua_sdk.grpc._generated.geospatial.v1 import feature_service_pb2 as messages
from honua_sdk.grpc._generated.geospatial.v1 import feature_service_pb2_grpc as services

pytestmark = pytest.mark.anyio
ADDED = [{"attributes": {"name": "Pier"}, "geometry": {"x": 1.0, "y": 2.0}}]


class _Layer(services.FeatureServiceServicer):
    """Stores every edit once per key, and answers the first ``lost_replies`` of them with ``status``."""

    def __init__(self) -> None:
        self.lost_replies = 0
        self.status = grpc.StatusCode.UNAVAILABLE
        self.message = "the reply is lost"
        self.keys: list[str] = []
        self.rows: dict[str, str] = {}
        self.target = ""

    def ApplyEdits(self, request: Any, context: Any) -> messages.ApplyEditsResponse:
        self.keys.append(request.idempotency_key)
        self.rows[request.idempotency_key or f"attempt {len(self.keys)}"] = "Pier"
        if len(self.keys) <= self.lost_replies:
            context.abort(self.status, self.message)
        response = messages.ApplyEditsResponse()
        response.add_results.add(success=True, object_id=7)
        return response


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("honua_sdk._retry_core.random.uniform", lambda low, high: 0.0)


@pytest.fixture
def layer() -> Iterator[_Layer]:
    layer = _Layer()
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=2))
    services.add_FeatureServiceServicer_to_server(layer, server)
    port = server.add_insecure_port("127.0.0.1:0")
    server.start()
    layer.target = f"127.0.0.1:{port}"
    yield layer
    server.stop(None).wait()


async def _add(client_type: Any, layer: _Layer, **options: Any) -> Any:
    client = client_type(f"http://{layer.target}", max_retries=options.pop("max_retries", 3))
    try:
        result = client.layer("harbour", 0, protocol="grpc").apply_edits(adds=ADDED, **options)
        return await result if inspect.isawaitable(result) else result
    finally:
        closed = client.close()
        if inspect.isawaitable(closed):
            await closed


both_clients = pytest.mark.parametrize("client_type", [HonuaClient, AsyncHonuaClient])


@both_clients
@pytest.mark.parametrize("status", [grpc.StatusCode.UNAVAILABLE, grpc.StatusCode.DEADLINE_EXCEEDED])
async def test_an_edit_with_a_key_is_repeated_under_that_key(
    client_type: Any, status: Any, layer: _Layer
) -> None:
    layer.lost_replies, layer.status = 2, status

    result = await _add(client_type, layer, idempotency_key="pier-1")

    assert result.all_succeeded
    assert layer.keys == ["pier-1"] * 3
    assert len(layer.rows) == 1


@both_clients
@pytest.mark.parametrize("key", [None, "", "  "])
async def test_an_edit_without_a_key_is_sent_once_and_its_outcome_is_unknown(
    client_type: Any, key: str | None, layer: _Layer
) -> None:
    layer.lost_replies = 1

    with pytest.raises(HonuaTransportError, match="the reply is lost") as caught:
        await _add(client_type, layer, idempotency_key=key)

    assert isinstance(caught.value, HonuaGrpcError)
    assert caught.value.code is grpc.StatusCode.UNAVAILABLE
    assert layer.keys == [""]


@both_clients
async def test_an_edit_that_ran_out_of_time_raises_the_timeout_error(
    client_type: Any, layer: _Layer
) -> None:
    layer.lost_replies, layer.status = 1, grpc.StatusCode.DEADLINE_EXCEEDED

    with pytest.raises(HonuaTimeoutError) as caught:
        await _add(client_type, layer)

    assert isinstance(caught.value, HonuaGrpcError)


@both_clients
async def test_an_edit_that_the_server_refuses_is_not_repeated(client_type: Any, layer: _Layer) -> None:
    layer.lost_replies, layer.status = 1, grpc.StatusCode.INVALID_ARGUMENT

    with pytest.raises(HonuaGrpcError) as caught:
        await _add(client_type, layer, idempotency_key="pier-1")

    assert not isinstance(caught.value, HonuaTransportError)
    assert layer.keys == ["pier-1"]


@both_clients
@pytest.mark.parametrize("max_retries", [0, 1])
async def test_the_retry_budget_of_the_client_bounds_the_attempts(
    client_type: Any, max_retries: int, layer: _Layer
) -> None:
    layer.lost_replies = 5

    with pytest.raises(HonuaTransportError):
        await _add(client_type, layer, max_retries=max_retries, idempotency_key="pier-1")

    assert len(layer.keys) == 1 + max_retries


_DATA, _HEADERS, _RESET, _SETTINGS = 0, 1, 3, 4
_END_STREAM, _ACKNOWLEDGED, _END_HEADERS = 1, 1, 4


def _frame(kind_and_flags: tuple[int, int], stream: int, payload: bytes = b"") -> bytes:
    return len(payload).to_bytes(3, "big") + bytes(kind_and_flags) + stream.to_bytes(4, "big") + payload


def _reset(code: int) -> list[tuple[tuple[int, int], bytes]]:
    return [((_RESET, 0), code.to_bytes(4, "big"))]


def _field(name: bytes, value: bytes) -> bytes:
    return b"\x00" + bytes([len(name)]) + name + bytes([len(value)]) + value


_OPENING = ((_HEADERS, _END_HEADERS), b"\x88" + _field(b"content-type", b"application/grpc"))
_EMPTY_MESSAGE = b"\x00" * 5
_REPLIES_WITHOUT_STATUS = {
    "headers only": [((_HEADERS, _END_HEADERS | _END_STREAM), _OPENING[1])],
    "message only": [_OPENING, ((_DATA, _END_STREAM), _EMPTY_MESSAGE)],
    "part of a message": [_OPENING, ((_DATA, _END_STREAM), b"\x00\x00\x00\x00\x05ab")],
    "trailers without a status": [
        _OPENING,
        ((_DATA, 0), _EMPTY_MESSAGE),
        ((_HEADERS, _END_HEADERS | _END_STREAM), _field(b"x-served-by", b"edge")),
    ],
    "status that is not a number": [
        _OPENING,
        ((_DATA, 0), _EMPTY_MESSAGE),
        ((_HEADERS, _END_HEADERS | _END_STREAM), _field(b"grpc-status", b"none")),
    ],
}


class _ScriptedServer(socketserver.ThreadingTCPServer):
    """An HTTP/2 server that takes every call completely and answers with the same frames."""

    daemon_threads = True

    def __init__(self, reply: list[tuple[tuple[int, int], bytes]]) -> None:
        super().__init__(("127.0.0.1", 0), _ScriptedConnection)
        self.reply = reply
        self.calls = 0


class _ScriptedConnection(socketserver.StreamRequestHandler):
    server: _ScriptedServer

    def handle(self) -> None:
        self.rfile.read(len(b"PRI * HTTP/2.0\r\n\r\nSM\r\n\r\n"))
        self.wfile.write(_frame((_SETTINGS, 0), 0))
        while head := self.rfile.read(9):
            self.rfile.read(int.from_bytes(head[:3], "big"))
            kind, flags, stream = head[3], head[4], int.from_bytes(head[5:], "big")
            if kind == _SETTINGS and not flags & _ACKNOWLEDGED:
                self.wfile.write(_frame((_SETTINGS, _ACKNOWLEDGED), 0))
            if kind in (_DATA, _HEADERS) and flags & _END_STREAM:
                self.server.calls += 1
                for kind_and_flags, payload in self.server.reply:
                    self.wfile.write(_frame(kind_and_flags, stream, payload))


@both_clients
@pytest.mark.parametrize("reset_code", [2, 8, 11], ids=["internal-error", "cancel", "enhance-your-calm"])
@pytest.mark.parametrize("key", ["pier-1", None])
async def test_a_reset_stream_is_a_lost_reply(client_type: Any, reset_code: int, key: str | None) -> None:
    assert await _calls_until_a_transport_error(client_type, _reset(reset_code), key) == (2 if key else 1)


@both_clients
@pytest.mark.parametrize("reply", _REPLIES_WITHOUT_STATUS.values(), ids=_REPLIES_WITHOUT_STATUS)
@pytest.mark.parametrize("key", ["pier-1", None])
async def test_a_reply_without_a_status_is_a_lost_reply(
    client_type: Any, reply: list[tuple[tuple[int, int], bytes]], key: str | None
) -> None:
    assert await _calls_until_a_transport_error(client_type, reply, key) == (2 if key else 1)


async def _calls_until_a_transport_error(
    client_type: Any, reply: list[tuple[tuple[int, int], bytes]], key: str | None
) -> int:
    with _ScriptedServer(reply) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        client = client_type(f"http://127.0.0.1:{server.server_address[1]}", max_retries=1)
        with pytest.raises(HonuaTransportError):
            result = client.layer("harbour", 0, protocol="grpc").apply_edits(adds=ADDED, idempotency_key=key)
            await result if inspect.isawaitable(result) else result
        closed = client.close()
        await closed if inspect.isawaitable(closed) else closed
        server.shutdown()
    return server.calls


@both_clients
@pytest.mark.parametrize("message", ["Stream removed", "the reply is lost", "No status received from the upstream"])
async def test_a_failure_that_the_server_states_is_not_a_lost_reply(
    client_type: Any, message: str, layer: _Layer
) -> None:
    layer.lost_replies, layer.status, layer.message = 1, grpc.StatusCode.INTERNAL, message

    with pytest.raises(HonuaGrpcError) as caught:
        await _add(client_type, layer, idempotency_key="pier-1")

    assert not isinstance(caught.value, HonuaTransportError)
    assert (caught.value.code, layer.keys) == (grpc.StatusCode.INTERNAL, ["pier-1"])


@both_clients
@pytest.mark.parametrize("trailers", [b"", b"grpc-status:none\r\n", b"grpc-status:0\r\n"], ids=["no-status", "no-number", "no-message"])
async def test_a_browser_transport_reply_that_breaks_off_is_a_lost_reply(client_type: Any, trailers: bytes) -> None:
    class Incomplete(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            self.rfile.read(int(self.headers["Content-Length"]))
            body = b"\x80" + len(trailers).to_bytes(4, "big") + trailers if trailers else b""
            self.send_response(200)
            self.send_header("Content-Type", "application/grpc-web+proto")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_: object) -> None:
            pass

    request = messages.ApplyEditsRequest(service_id="harbour")
    with ThreadingHTTPServer(("127.0.0.1", 0), Incomplete) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        client = client_type(f"http://127.0.0.1:{server.server_port}")
        with pytest.raises(HonuaTransportError):
            result = client.grpc(transport="grpc-web").apply_edits(request)
            await result if inspect.isawaitable(result) else result
        closed = client.close()
        await closed if inspect.isawaitable(closed) else closed
        server.shutdown()
