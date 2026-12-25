"""OData returns coordinates in the CRS that the Layer is stored in, and each geometry names it."""

from __future__ import annotations

import inspect
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaCapabilityNotSupportedError, HonuaClient, Query
from honua_sdk.connect import async_connect_source, connect_source
from honua_sdk.models import SourceDescriptor, SourceLocator

pytestmark = pytest.mark.anyio

BASE_URL = "https://honua.example.test"
UTM = 26904


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _descriptor(source_id: str = "7") -> SourceDescriptor:
    layer_id = int(source_id) if source_id.isdigit() else None
    return SourceDescriptor(id=source_id, protocol="odata", locator=SourceLocator(layer_id=layer_id))


class LayerServer:
    """One Layer with one point. It leaves out the geometry's ``crs`` for WGS 84, as GeoJSON 2008 allows."""

    def __init__(self, srid: Any = UTM) -> None:
        self._srid = srid
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.path == "/odata/Layers(7)":
            return httpx.Response(200, json={"Id": 7, "Srid": self._srid})
        geometry: dict[str, Any] = {"type": "Point", "coordinates": [620_000.0, 2_350_000.0]}
        if self._srid not in (0, 4326):
            geometry["crs"] = {"type": "name", "properties": {"name": f"EPSG:{self._srid}"}}
        rows = [{"ObjectId": 1, "Geometry": None}, {"ObjectId": 2, "Geometry": geometry}]
        return httpx.Response(200, json={"@odata.count": 2, "value": rows})

    @property
    def paths(self) -> list[str]:
        return [request.url.path for request in self.requests]


def _client(server: Callable[[httpx.Request], httpx.Response]) -> HonuaClient:
    return HonuaClient(BASE_URL, transport=httpx.MockTransport(server))


@pytest.mark.parametrize("crs", [UTM, "26904", "EPSG:26904", "http://www.opengis.net/def/crs/EPSG/0/26904"])
def test_the_stored_crs_can_be_asked_for_in_every_spelling(crs: int | str) -> None:
    pytest.importorskip("geopandas")
    with _client(LayerServer()) as client:
        frame = client.source(_descriptor()).to_geodataframe(crs=crs)
    assert frame.crs.to_epsg() == UTM
    assert (frame.geometry[1].x, frame.geometry[1].y) == (620_000.0, 2_350_000.0)


@pytest.mark.parametrize(("srid", "crs"), [(4326, 4326), (4326, "CRS84"), (0, 4326), (3857, 102100)])
def test_a_requested_crs_labels_the_result(srid: int, crs: int | str) -> None:
    pytest.importorskip("geopandas")
    with _client(LayerServer(srid)) as client:
        frame = client.source(_descriptor()).query(crs=crs).to_geodataframe()
    assert frame.crs.to_epsg() == (srid or 4326)


def test_coordinates_read_without_a_crs_are_labelled_with_the_stored_one() -> None:
    pytest.importorskip("geopandas")
    server = LayerServer()
    with _client(server) as client:
        frame = client.source(_descriptor()).to_geodataframe()
    assert frame.crs.to_epsg() == UTM
    assert server.paths == ["/odata/Layers(7)/Features"]


def test_a_north_first_crs_keeps_x_before_y() -> None:
    """OData sends easting, northing whatever axis order the CRS defines."""
    pytest.importorskip("geopandas")
    with _client(LayerServer(3851)) as client:
        frame = client.source(_descriptor()).to_geodataframe(crs="EPSG:3851")
    assert frame.crs.to_epsg() == 3851
    assert (frame.geometry[1].x, frame.geometry[1].y) == (620_000.0, 2_350_000.0)


async def _collect(rows: Any) -> list[Any]:
    return [row async for row in rows]


@pytest.mark.parametrize("srid", [UTM, None])
@pytest.mark.parametrize("crs", [4326, 3857, "EPSG:999999"])
async def test_any_other_crs_is_refused_before_a_row_is_read(srid: int | None, crs: int | str) -> None:
    server = LayerServer(srid)
    query = Query(crs=crs)
    with _client(server) as client:
        source = client.source(_descriptor())
        for read in (source.query, source.to_geodataframe, lambda q: list(source.stream(q))):
            with pytest.raises(HonuaCapabilityNotSupportedError, match="stores them|states no Srid"):
                read(query)
    async with AsyncHonuaClient(BASE_URL, transport=httpx.MockTransport(server)) as client:
        async_source = client.source(_descriptor())
        with pytest.raises(HonuaCapabilityNotSupportedError):
            await async_source.query(query)
        with pytest.raises(HonuaCapabilityNotSupportedError):
            await _collect(async_source.stream(query))
    assert set(server.paths) == {"/odata/Layers(7)"}


async def test_a_long_id_selection_keeps_the_crs_that_a_later_batch_names() -> None:
    pytest.importorskip("geopandas")
    server = LayerServer()

    def geometry_in_the_last_batch(request: httpx.Request) -> httpx.Response:
        if "300" in (request.url.params.get("$filter") or request.content.decode()):
            return server(request)
        return httpx.Response(200, json={"@odata.count": 1, "value": [{"ObjectId": 1, "Geometry": None}]})

    ids = list(range(1, 301))
    with _client(geometry_in_the_last_batch) as client:
        frame = client.source(_descriptor()).query(ids=ids).to_geodataframe()
    assert frame.crs.to_epsg() == UTM
    async with AsyncHonuaClient(BASE_URL, transport=httpx.MockTransport(geometry_in_the_last_batch)) as client:
        assert (await client.source(_descriptor()).to_geodataframe(ids=ids)).crs.to_epsg() == UTM


@pytest.mark.parametrize("no_rows", [{"ids": []}, {"limit": 0}])
def test_a_query_that_matches_no_rows_sends_no_request(no_rows: dict[str, Any]) -> None:
    server = LayerServer()
    with _client(server) as client:
        source = client.source(_descriptor())
        assert source.query(crs=UTM, **no_rows).features == ()
        assert list(source.stream(crs=UTM, **no_rows)) == []
    assert server.requests == []


def test_a_source_without_a_layer_has_no_crs_to_ask_for() -> None:
    server = LayerServer()
    with _client(server) as client, pytest.raises(HonuaCapabilityNotSupportedError, match="one Layer"):
        client.source(_descriptor("Features")).query(crs=UTM)
    assert server.requests == []


async def test_the_crs_check_carries_the_headers_and_the_timeout_of_the_query() -> None:
    server = LayerServer()
    options: dict[str, Any] = {"crs": UTM, "timeout": 7.0, "extra_headers": {"X-Trace": "a"}}
    with _client(server) as client:
        assert client.source(_descriptor()).query(**options).total_count == 2
    async with AsyncHonuaClient(BASE_URL, transport=httpx.MockTransport(server)) as client:
        assert len(await _collect(client.source(_descriptor()).stream(**options))) == 2
    assert server.paths == ["/odata/Layers(7)", "/odata/Layers(7)/Features"] * 2
    assert {request.headers["X-Trace"] for request in server.requests} == {"a"}
    assert {request.extensions["timeout"]["read"] for request in server.requests} == {7.0}


@pytest.mark.parametrize("connect", [async_connect_source, connect_source])
async def test_the_crs_of_a_layer_is_read_without_the_row_options_of_the_connected_address(connect: Any) -> None:
    server = LayerServer(4326)

    def strict(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith(")") and {"$top", "$select"} & set(request.url.params):
            return httpx.Response(400, json={"error": {"code": "400", "message": "Not an option of one entity"}})
        return server(request)

    address = f"{BASE_URL}/odata/Features?$top=5&$select=ObjectId&$format=json&tenant=a"
    connected = connect(address, transport=httpx.MockTransport(strict))
    connected = await connected if inspect.isawaitable(connected) else connected

    outcome = connected.client.source(_descriptor()).query(Query(crs=4326))
    result = await outcome if inspect.isawaitable(outcome) else outcome

    assert len(result.features) == 2
    layer_read, *row_reads = [request.url for request in server.requests if "Layers(7)" in request.url.path]
    assert dict(layer_read.params) == {"$format": "json", "tenant": "a"}
    assert all(url.params["$select"] == "ObjectId" and url.params["tenant"] == "a" for url in row_reads)
