"""``connect_source`` keeps the whole address of a service, and its parameters on every request."""

from __future__ import annotations

import inspect
import json
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk.connect import async_connect_source, connect_source

pytestmark = pytest.mark.anyio

_ORIGIN = "https://data.example.test"


class _Server:
    def __init__(self, root: str = "", document: dict[str, Any] | None = None) -> None:
        self.root, self.document = root, document
        self.urls: list[httpx.URL] = []
        self.batch: list[dict[str, Any]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.urls.append(request.url)
        path = request.url.path
        if not path.startswith(self.root):
            return httpx.Response(404, json={"title": "Not here"})
        if path.endswith("/$batch"):
            (read,) = json.loads(request.content)["requests"]
            self.batch.append(read)
            return httpx.Response(200, json={"responses": [{"id": read["id"], "status": 200, "body": {"value": []}}]})
        if self.document is not None and path == self.root:
            return httpx.Response(200, json=self.document)
        return httpx.Response(200, json={"collections": [], "features": [], "value": [], "type": "FeatureCollection"})


@pytest.fixture(params=[connect_source, async_connect_source])
def connect(request: pytest.FixtureRequest) -> Any:
    return request.param


async def _finish(outcome: Any) -> Any:
    return await outcome if inspect.isawaitable(outcome) else outcome


async def _connected(connect: Any, url: str, server: _Server) -> Any:
    connection = connect(url, transport=httpx.MockTransport(server))
    return await connection.__aenter__() if hasattr(connection, "__aenter__") else connection.__enter__()


@pytest.mark.parametrize("path", ["/api/stac/v1", "/api/stac/v1/", "/api/stac/v1/collections", "/api/stac/v1/search"])
async def test_a_versioned_stac_root_is_kept(connect: Any, path: str) -> None:
    server = _Server("/api/stac/v1")
    connection = await _connected(connect, f"{_ORIGIN}{path}", server)

    await _finish(connection.stac().collections())

    assert connection.protocol == "stac"
    assert server.urls[-1].path == "/api/stac/v1/collections"


@pytest.mark.parametrize("root", ["/stac", "/api/stac/v1"])
async def test_the_collection_of_a_stac_address_is_the_source(connect: Any, root: str) -> None:
    server = _Server(root)
    connection = await _connected(connect, f"{_ORIGIN}{root}/collections/sentinel%202", server)

    await _finish(connection.source().query())

    assert connection.inspection.collection_id == "sentinel 2"
    assert server.urls[-1].path.startswith(f"{root}/")


@pytest.mark.parametrize(
    ("address", "context"),
    [
        ("/V4/OData/OData.svc", "$metadata"),
        ("/V4/OData/OData.svc", f"{_ORIGIN}/V4/OData/OData.svc/$metadata"),
        ("/V4/OData/OData.svc/Products", f"{_ORIGIN}/V4/OData/OData.svc/$metadata#Products"),
        ("/V4/OData/OData.svc/Products", "$metadata#Products"),
        ("/V4/OData/OData.svc/Products", "../OData.svc/$metadata#Products"),
    ],
)
async def test_the_odata_service_says_where_its_root_is(connect: Any, address: str, context: str) -> None:
    root = "/V4/OData/OData.svc"
    server = _Server(root)
    server.document = {"@odata.context": context, "value": []}
    server.root = address
    connection = await _connected(connect, f"{_ORIGIN}{address}", server)
    server.root = root

    await _finish(connection.odata().features())

    assert connection.protocol == "odata"
    assert server.urls[-1].path == f"{root}/Features"


async def test_the_default_roots_need_no_probe(connect: Any) -> None:
    server = _Server()
    connection = await _connected(connect, f"{_ORIGIN}/gis/odata/Layers(3)/Features", server)

    await _finish(connection.odata().features())

    assert [url.path for url in server.urls] == ["/gis/odata/Features"]


async def test_a_long_filter_goes_to_the_batch_endpoint_of_its_service(connect: Any) -> None:
    server = _Server("/v4", {"@odata.context": "$metadata", "value": []})
    connection = await _connected(connect, f"{_ORIGIN}/v4", server)

    await _finish(connection.odata().features(filter="name eq 'a b" + "c" * 2_000 + "'", extra_params={"all": True, "n": None}))

    assert server.urls[-1].path == "/v4/$batch"
    (read,) = server.batch
    resource = urlsplit(read["url"])
    assert resource.path == "Features"
    query = parse_qs(resource.query, keep_blank_values=True)
    assert (query["all"], query["n"]) == (["true"], [""])
    assert "+" not in resource.query


async def test_the_token_of_the_address_reaches_a_columnar_read(connect: Any) -> None:
    server = _Server()
    connection = await _connected(connect, f"{_ORIGIN}/rest/services/roads/FeatureServer/0?token=abc", server)

    await _finish(connection.client.query_parquet("roads", 0, as_table=False))

    assert server.urls[-1].params["token"] == "abc"


async def test_the_token_of_the_address_reaches_a_streamed_request(connect: Any) -> None:
    server = _Server()
    connection = await _connected(connect, f"{_ORIGIN}/rest/services/roads/FeatureServer/0?token=abc", server)
    stream = connection.client.stream_request("GET", "/export", params={"format": "csv"})

    if isinstance(connection.client, HonuaClient):
        with stream:
            pass
    else:
        async with stream:
            pass

    assert dict(server.urls[-1].params) == {"token": "abc", "format": "csv"}


@pytest.mark.parametrize("client_type", [HonuaClient, AsyncHonuaClient])
async def test_a_link_keeps_its_own_query_beside_the_token(client_type: Any) -> None:
    server = _Server()
    client = client_type(_ORIGIN, transport=httpx.MockTransport(server))
    client._default_params = {"token": "abc"}

    await _finish(client._request("GET", f"{_ORIGIN}/items?cursor=7"))

    assert dict(server.urls[-1].params) == {"cursor": "7", "token": "abc"}
