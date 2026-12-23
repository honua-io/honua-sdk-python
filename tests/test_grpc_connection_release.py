"""A gRPC read that ends early leaves no call and, once its client is closed, no connection behind."""

from __future__ import annotations

import asyncio
import gc
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import aclosing, asynccontextmanager
from typing import Any

import pytest

from honua_sdk import AsyncHonuaClient

grpc = pytest.importorskip("grpc")
pytest.importorskip("pyarrow")

from honua_sdk.grpc._generated.geospatial.v1 import feature_service_pb2 as messages
from honua_sdk.grpc._generated.geospatial.v1 import feature_service_pb2_grpc as services

pytestmark = pytest.mark.anyio
_PATIENCE = 10.0


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(autouse=True)
def only_reference_counts() -> Iterator[None]:
    """A connection has to close when the read ends, not at some later garbage collection."""
    gc.collect()
    gc.disable()
    yield
    gc.enable()


def _page(object_id: int) -> messages.FeaturePage:
    page = messages.FeaturePage()
    page.features.add(id=object_id)
    return page


class _EndlessLayer(services.FeatureServiceServicer):
    def __init__(self) -> None:
        self.open_calls = 0

    async def QueryFeaturesStream(self, request: Any, context: Any) -> AsyncIterator[messages.FeaturePage]:
        self.open_calls += 1
        try:
            for object_id in range(1, 1_000_000):
                yield _page(object_id)
                await asyncio.sleep(0.01)
        finally:
            self.open_calls -= 1


class _ConnectionCounter:
    """Forwards bytes to a port and counts the connections that the client keeps open."""

    def __init__(self, port: int) -> None:
        self._port = port
        self.open_connections = 0

    async def __call__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.open_connections += 1
        server_reader, server_writer = await asyncio.open_connection("127.0.0.1", self._port)
        answers = asyncio.create_task(self._forward(server_reader, writer))
        try:
            await self._forward(reader, server_writer)
        finally:
            self.open_connections -= 1
            server_writer.close()
            await answers

    @staticmethod
    async def _forward(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            while data := await reader.read(65_536):
                writer.write(data)
                await writer.drain()
        except ConnectionError:
            pass
        finally:
            writer.close()


@asynccontextmanager
async def _served(layer: _EndlessLayer) -> AsyncIterator[tuple[str, _ConnectionCounter]]:
    server = grpc.aio.server()
    services.add_FeatureServiceServicer_to_server(layer, server)
    counter = _ConnectionCounter(server.add_insecure_port("127.0.0.1:0"))
    await server.start()
    proxy = await asyncio.start_server(counter, "127.0.0.1", 0)
    try:
        yield f"http://127.0.0.1:{proxy.sockets[0].getsockname()[1]}", counter
    finally:
        proxy.close()
        await server.stop(0)


async def _reaches_zero(count: Callable[[], int]) -> bool:
    for _ in range(int(_PATIENCE / 0.02)):
        if count() == 0:
            return True
        await asyncio.sleep(0.02)
    return False


async def _wait_in_the_loop(source: Any, method: str, started: asyncio.Event) -> None:
    async with aclosing(getattr(source, method)()) as rows:
        async for _ in rows:
            started.set()
            await asyncio.Event().wait()


async def _wait_for_the_server(source: Any, method: str, started: asyncio.Event) -> None:
    async with aclosing(getattr(source, method)()) as rows:
        async for _ in rows:
            started.set()


@pytest.mark.parametrize("method", ["stream", "iter_arrow"])
@pytest.mark.parametrize("read", [_wait_in_the_loop, _wait_for_the_server])
async def test_a_cancelled_read_closes_its_call_and_connection(
    method: str, read: Callable[[Any, str, asyncio.Event], Awaitable[None]]
) -> None:
    layer = _EndlessLayer()
    async with _served(layer) as (url, connections):
        async with AsyncHonuaClient(url) as client:
            started = asyncio.Event()
            reading = asyncio.create_task(
                read(client.layer("parcels", 0, protocol="grpc"), method, started)  # type: ignore[arg-type]
            )
            await asyncio.wait_for(started.wait(), _PATIENCE)
            reading.cancel()
            with pytest.raises(asyncio.CancelledError):
                await reading
            assert await _reaches_zero(lambda: layer.open_calls), "the call stays open"
            assert connections.open_connections == 1
        assert await _reaches_zero(lambda: connections.open_connections), "the connection stays open"


async def test_a_limit_that_ends_a_stream_closes_the_connection() -> None:
    layer = _EndlessLayer()
    async with _served(layer) as (url, connections):
        async with AsyncHonuaClient(url) as client:
            source = client.layer("parcels", 0, protocol="grpc")
            assert len([feature async for feature in source.stream(limit=3)]) == 3
        assert await _reaches_zero(lambda: connections.open_connections), "the connection stays open"
