"""gRPC calls keep the timeout of the client, and a stream may last as long as its messages keep coming."""

from __future__ import annotations

import inspect
import threading
import time
from collections.abc import Iterator
from concurrent import futures
from threading import Event
from typing import Any

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient, HonuaTimeoutError

grpc = pytest.importorskip("grpc")

from honua_sdk.grpc import HonuaGrpcAsyncClient, HonuaGrpcClient, QueryFeaturesRequest
from honua_sdk.grpc._generated.geospatial.v1 import feature_service_pb2 as messages
from honua_sdk.grpc._generated.geospatial.v1 import feature_service_pb2_grpc as services
from honua_sdk.grpc import _message_limit
from honua_sdk.grpc._web import AsyncGrpcWebChannel, GrpcWebChannel

pytestmark = pytest.mark.anyio
_CLIENT_TYPES = [HonuaClient, AsyncHonuaClient]


class _Layer(services.FeatureServiceServicer):
    """Streams one row per page and waits ``pause`` seconds before each of them."""

    def __init__(self) -> None:
        self.pages = 3
        self.pause = 0.0
        self.seconds_left: list[float | None] = []
        self.stream_ended = Event()
        self.target = ""

    def QueryFeatures(self, request: Any, context: Any) -> messages.QueryFeaturesResponse:
        self.seconds_left.append(context.time_remaining())
        response = messages.QueryFeaturesResponse(object_id_field_name="objectid")
        response.features.add(id=1)
        return response

    def QueryFeaturesStream(self, request: Any, context: Any) -> Iterator[messages.FeaturePage]:
        self.seconds_left.append(context.time_remaining())
        context.add_callback(self.stream_ended.set)
        for number in range(1, self.pages + 1):
            self.stream_ended.wait(self.pause)
            page = messages.FeaturePage(object_id_field_name="objectid", is_last_page=number == self.pages)
            page.features.add(id=number)
            yield page


@pytest.fixture
def layer() -> Iterator[_Layer]:
    layer = _Layer()
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=4))
    services.add_FeatureServiceServicer_to_server(layer, server)
    layer.target = f"127.0.0.1:{server.add_insecure_port('127.0.0.1:0')}"
    server.start()
    yield layer
    server.stop(0).wait()


async def _finish(outcome: Any) -> Any:
    return await outcome if inspect.isawaitable(outcome) else outcome


def _source(client: Any) -> Any:
    return client.layer("parcels", 0, protocol="grpc")


@pytest.mark.parametrize("client_type", _CLIENT_TYPES)
@pytest.mark.parametrize(
    "case",
    [
        ((300.0, None, None), 300.0),
        ((300.0, 90.0, None), 90.0),
        ((300.0, 90.0, 60.0), 60.0),
        ((300.0, None, httpx.Timeout(5.0, read=45.0)), 45.0),
        ((httpx.Timeout(5.0, read=120.0), None, None), 120.0),
        ((300.0, None, httpx.Timeout(None)), None),
    ],
)
async def test_a_query_has_the_time_that_the_client_or_the_call_gives(
    client_type: Any, case: tuple[tuple[Any, Any, Any], float | None], layer: _Layer
) -> None:
    (client_timeout, clone_timeout, call_timeout), expected = case
    client = client_type(f"http://{layer.target}", timeout=client_timeout)
    bound = client if clone_timeout is None else client.with_options(timeout=clone_timeout)

    await _finish(_source(bound).query(limit=1, timeout=call_timeout))
    await _finish(client.close())

    (seconds_left,) = layer.seconds_left
    if expected is None:
        assert seconds_left is None or seconds_left > 10**6
    else:
        assert seconds_left == pytest.approx(expected, abs=5)


@pytest.mark.parametrize(("client_type", "http_type"), [(HonuaClient, httpx.Client), (AsyncHonuaClient, httpx.AsyncClient)])
async def test_a_query_has_the_time_that_the_supplied_http_client_gives(
    client_type: Any, http_type: Any, layer: _Layer
) -> None:
    base_url = f"http://{layer.target}"
    client = client_type(base_url, client=http_type(base_url=base_url, timeout=200.0))

    await _finish(_source(client).query(limit=1))
    await _finish(client.close())

    assert layer.seconds_left == [pytest.approx(200.0, abs=5)]


@pytest.mark.parametrize("client_type", _CLIENT_TYPES)
async def test_a_stream_may_last_longer_than_the_timeout(client_type: Any, layer: _Layer) -> None:
    layer.pages, layer.pause = 5, 0.4
    client = client_type(f"http://{layer.target}", timeout=1.2)

    rows = await _finish(_source(client).query_all())
    await _finish(client.close())

    assert [row.id for row in rows] == [1, 2, 3, 4, 5]


async def test_the_time_that_the_caller_spends_between_rows_does_not_count(layer: _Layer) -> None:
    client = HonuaClient(f"http://{layer.target}", timeout=0.5)

    ids = []
    for row in _source(client).stream():
        time.sleep(0.4)
        ids.append(row.id)
    client.close()

    assert ids == [1, 2, 3]


@pytest.mark.parametrize("client_type", _CLIENT_TYPES)
async def test_a_stream_that_falls_silent_ends_with_a_timeout_error(client_type: Any, layer: _Layer) -> None:
    layer.pause = 20.0
    client = client_type(f"http://{layer.target}", timeout=0.3, max_retries=0)

    started = time.monotonic()
    with pytest.raises(HonuaTimeoutError, match=r"did not arrive within 0\.3 s"):
        await _finish(_source(client).query_all())

    assert time.monotonic() - started < 10
    assert layer.stream_ended.wait(5)
    await _finish(client.close())


def _web_page(number: int) -> bytes:
    page = messages.FeaturePage(is_last_page=number == 2)
    page.features.add(id=number)
    body = page.SerializeToString()
    return b"\x00" + len(body).to_bytes(4, "big") + body


@pytest.mark.parametrize("client_type", [HonuaGrpcClient, HonuaGrpcAsyncClient])
async def test_a_web_stream_limits_the_silence_of_the_connection_and_sends_no_deadline(client_type: Any) -> None:
    requests: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        trailers = b"grpc-status: 0\r\n"
        body = _web_page(1) + _web_page(2) + b"\x80" + len(trailers).to_bytes(4, "big") + trailers
        return httpx.Response(200, headers={"content-type": "application/grpc-web+proto"}, content=body)

    transport = httpx.MockTransport(answer)
    wanted = QueryFeaturesRequest(service_id="parcels", layer_id=0)
    if client_type is HonuaGrpcAsyncClient:
        web = AsyncGrpcWebChannel("https://edge.test", http_client=httpx.AsyncClient(transport=transport))
        client = HonuaGrpcAsyncClient("edge.test:443", channel=web, timeout=7.0)
        pages = [page async for page in client.query_features_stream(wanted)]
    else:
        web = GrpcWebChannel("https://edge.test", http_client=httpx.Client(transport=transport))
        pages = list(HonuaGrpcClient("edge.test:443", channel=web, timeout=7.0).query_features_stream(wanted))

    assert [page.features[0].id for page in pages] == [1, 2]
    assert "grpc-timeout" not in requests[0].headers
    assert requests[0].extensions["timeout"]["read"] == 7.0


def test_one_thread_watches_all_messages_of_a_stream(layer: _Layer, monkeypatch: pytest.MonkeyPatch) -> None:
    layer.pages = 200
    watchers: list[threading.Thread] = []
    watch = _message_limit._watch

    def recorded_watch(*args: Any) -> None:
        watchers.append(threading.current_thread())
        watch(*args)

    monkeypatch.setattr(_message_limit, "_watch", recorded_watch)
    client = HonuaClient(f"http://{layer.target}", timeout=30.0)

    rows = _source(client).query_all()
    client.close()

    assert len(rows) == 200
    (watcher,) = watchers
    watcher.join(5)
    assert not watcher.is_alive()


class _StreamThatExpiresWithItsMessage:
    """Delivers a message at the moment the time runs out, and fails after its cancellation."""

    def __init__(self) -> None:
        self.cancelled = threading.Event()
        self.delivered = False

    def __iter__(self) -> _StreamThatExpiresWithItsMessage:
        return self

    def __next__(self) -> str:
        assert self.cancelled.wait(5)
        if self.delivered:
            raise grpc.RpcError("Locally cancelled by application!")
        self.delivered = True
        return "message"

    def cancel(self) -> None:
        self.cancelled.set()


def test_a_limit_that_passes_as_a_message_arrives_is_reported_as_a_timeout() -> None:
    messages_in_time = _message_limit.messages_within(_StreamThatExpiresWithItsMessage(), 0.05)

    assert next(messages_in_time) == "message"
    with pytest.raises(HonuaTimeoutError, match=r"did not arrive within 0\.05 s"):
        next(messages_in_time)
