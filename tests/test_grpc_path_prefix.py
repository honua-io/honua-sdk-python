"""A server that is published under a path gets its gRPC calls under that path too."""

from __future__ import annotations

import inspect
from collections.abc import Iterator
from concurrent import futures
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from typing import Any

import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient, HonuaGrpcError, Query

grpc = pytest.importorskip("grpc")

from honua_sdk.grpc import QueryFeaturesRequest
from honua_sdk.grpc._generated.geospatial.v1 import feature_service_pb2 as messages

pytestmark = pytest.mark.anyio

_SERVICE = "/geospatial.v1.FeatureService/"


class _PublishedUnder(grpc.GenericRpcHandler):
    """Answers the two reads of a layer under one path only."""

    def __init__(self, prefix: str) -> None:
        page = messages.FeaturePage(is_last_page=True)
        page.features.add(id=7)
        self._handlers = {
            f"{prefix}{_SERVICE}QueryFeatures": grpc.unary_unary_rpc_method_handler(
                lambda _request, _context: messages.QueryFeaturesResponse(count=1).SerializeToString()
            ),
            f"{prefix}{_SERVICE}QueryFeaturesStream": grpc.unary_stream_rpc_method_handler(
                lambda _request, _context: iter([page.SerializeToString()])
            ),
        }

    def service(self, details: Any) -> Any:
        return self._handlers.get(details.method)


@pytest.fixture
def address(request: pytest.FixtureRequest) -> Iterator[str]:
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=2))
    server.add_generic_rpc_handlers((_PublishedUnder(request.param),))
    port = server.add_insecure_port("127.0.0.1:0")
    server.start()
    yield f"127.0.0.1:{port}"
    server.stop(None).wait()


@pytest.fixture
def http_paths() -> Iterator[tuple[str, list[str]]]:
    """An address that refuses every POST, and the paths that arrived there."""
    paths: list[str] = []

    class Recorder(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            self.rfile.read(int(self.headers["Content-Length"]))
            paths.append(self.path)
            self.send_response(503)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *_: object) -> None:
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Recorder) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        yield f"127.0.0.1:{server.server_port}", paths
        server.shutdown()


async def _finish(value: Any) -> Any:
    return await value if inspect.isawaitable(value) else value


both_clients = pytest.mark.parametrize("client_type", [HonuaClient, AsyncHonuaClient])


@both_clients
@pytest.mark.parametrize(
    ("address", "path"),
    [
        ("/gis", "/gis"),
        ("/gis", "/gis/"),
        ("/a/b", "/a/b"),
        ("", ""),
        ("/my%20gis", "/my%20gis"),
        ("/caf%C3%A9", "/café"),
    ],
    indirect=["address"],
)
async def test_calls_go_under_the_path_of_the_base_url(client_type: Any, address: str, path: str) -> None:
    client = client_type(f"http://{address}{path}")
    layer = client.layer("parks", 0, protocol="grpc")

    rows = await _finish(layer.query_all())
    counted = await _finish(layer.query(Query(aggregation={"return_count_only": True})))
    await _finish(client.close())

    assert [row.id for row in rows] == [7]
    assert counted.total_count == 1


@both_clients
@pytest.mark.parametrize("address", [""], indirect=True)
async def test_a_named_grpc_address_has_no_path(client_type: Any, address: str) -> None:
    client = client_type(f"http://{address}/gis", grpc_target=address)

    rows = await _finish(client.layer("parks", 0, protocol="grpc").query_all())
    await _finish(client.close())

    assert [row.id for row in rows] == [7]


async def test_the_browser_transport_goes_under_the_path_too(http_paths: tuple[str, list[str]]) -> None:
    address, paths = http_paths
    with HonuaClient(f"http://{address}/gis") as client, pytest.raises(HonuaGrpcError):
        client.grpc(transport="grpc-web").query_features(QueryFeaturesRequest(service_id="parks", layer_id=0))
    async with AsyncHonuaClient(f"http://{address}/gis") as client:
        with pytest.raises(HonuaGrpcError):
            await client.grpc(transport="grpc-web").query_features(
                QueryFeaturesRequest(service_id="parks", layer_id=0)
            )

    assert paths == [f"/gis{_SERVICE}QueryFeatures"] * 2
