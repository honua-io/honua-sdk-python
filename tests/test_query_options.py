"""Query options reach every protocol, or the query is refused before a request is sent."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from _frontdoor_fakes import _FakeSyncGrpcClient

from honua_sdk import AsyncHonuaClient, HonuaCapabilityNotSupportedError, HonuaClient, Query, SourceDescriptor

pytestmark = pytest.mark.anyio

CRS84 = "http://www.opengis.net/def/crs/OGC/1.3/CRS84"
WEB_MERCATOR = "http://www.opengis.net/def/crs/EPSG/0/3857"
TOTAL_ROWS = 12


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


class ItemsServer:
    """An OGC API Features collection that pages by offset and states its CRS in a header."""

    def __init__(self, *, content_crs: str | None = "requested") -> None:
        self.requests: list[httpx.Request] = []
        self._content_crs = content_crs

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        params = request.url.params
        offset, limit = int(params.get("offset", 0)), int(params.get("limit", 10))
        crs = params.get("crs", CRS84)
        x = 100_000.0 if crs == WEB_MERCATOR else 1.0
        rows = [
            {"type": "Feature", "id": i, "properties": {}, "geometry": {"type": "Point", "coordinates": [x, 2.0]}}
            for i in range(offset, min(offset + limit, TOTAL_ROWS))
        ]
        stated = crs if self._content_crs == "requested" else self._content_crs
        return httpx.Response(
            200,
            json={"type": "FeatureCollection", "features": rows, "numberMatched": TOTAL_ROWS},
            headers={"Content-Crs": f"<{stated}>"} if stated else {},
        )


def _descriptor(protocol: str) -> SourceDescriptor:
    locator = {
        "geoservices-feature-service": {"service_id": "roads", "layer_id": 0},
        "grpc": {"service_id": "roads", "layer_id": 0},
        "odata": {"layer_id": 0},
    }.get(protocol, {"collection_id": "roads"})
    return SourceDescriptor.from_dict(
        {"id": "roads", "protocol": protocol, "locator": locator, "capabilities": ["query", "stream"]}
    )


def _client(handler: Any) -> HonuaClient:
    return HonuaClient("https://example.test", transport=httpx.MockTransport(handler))


def _async_client(handler: Any) -> AsyncHonuaClient:
    return AsyncHonuaClient("https://example.test", transport=httpx.MockTransport(handler))


def _refuse(request: httpx.Request) -> httpx.Response:
    raise AssertionError(f"sent {request.url}")


async def test_ogc_features_offset_skips_rows() -> None:
    expected = list(range(5, TOTAL_ROWS))
    with _client(ItemsServer()) as client:
        source = client.source(_descriptor("ogc-features"))
        assert [feature.id for feature in source.query(offset=5, page_size=3).features] == expected
        assert [feature.id for feature in source.stream(offset=5, page_size=3)] == expected
        assert [feature.id for feature in source.query(offset=5, limit=2).features] == [5, 6]
    async with _async_client(ItemsServer()) as client:
        source = client.source(_descriptor("ogc-features"))
        assert [feature.id for feature in (await source.query(offset=5, page_size=3)).features] == expected
        assert [feature.id async for feature in source.stream(offset=5, page_size=3)] == expected


def test_ogc_features_treats_an_unset_offset_as_the_start() -> None:
    with _client(ItemsServer()) as client:
        result = client.query("roads", protocol="ogc-features", limit=2, extra_params={"offset": None})
    assert [feature.id for feature in result.features] == [0, 1]


def test_ogc_features_refuses_a_negative_offset() -> None:
    with _client(_refuse) as client, pytest.raises(ValueError, match="non-negative"):
        client.source(_descriptor("ogc-features")).query(offset=-5)


@pytest.mark.parametrize("crs", [3857, "3857", "EPSG:3857", 102100, WEB_MERCATOR])
def test_ogc_features_returns_and_labels_the_requested_crs(crs: int | str) -> None:
    pytest.importorskip("geopandas")
    server = ItemsServer()
    with _client(server) as client:
        result = client.source(_descriptor("ogc-features")).query(crs=crs, page_size=5)
    assert {request.url.params["crs"] for request in server.requests} == {WEB_MERCATOR}
    frame = result.to_geodataframe()
    assert frame.geometry[0].x == 100_000.0
    assert frame.crs.to_epsg() == 3857


@pytest.mark.parametrize("crs", [4326, "EPSG:4326", "CRS84", "http://www.opengis.net/def/crs/EPSG/0/4326"])
def test_ogc_features_asks_for_longitude_first_wgs84(crs: int | str) -> None:
    server = ItemsServer()
    with _client(server) as client:
        client.source(_descriptor("ogc-features")).query(crs=crs, limit=1)
    assert server.requests[0].url.params["crs"] == CRS84


@pytest.mark.parametrize(
    ("stated", "expected"),
    [(CRS84, 4326), ("http://www.opengis.net/def/crs/EPSG/0/2193", 2193), (None, None)],
)
def test_label_is_the_crs_of_the_response_not_of_the_request(stated: str | None, expected: int | None) -> None:
    pytest.importorskip("geopandas")
    with _client(ItemsServer(content_crs=stated)) as client:
        frame = client.source(_descriptor("ogc-features")).query(crs=3857, limit=1).to_geodataframe()
    assert (frame.crs.to_epsg() if frame.crs else None) == expected


def test_response_without_a_crs_keeps_the_geojson_default_when_none_was_requested() -> None:
    pytest.importorskip("geopandas")
    with _client(ItemsServer(content_crs=None)) as client:
        frame = client.source(_descriptor("ogc-features")).query(limit=1).to_geodataframe()
    assert frame.crs.to_epsg() == 4326


def test_feature_service_label_comes_from_the_response() -> None:
    pytest.importorskip("geopandas")

    def native_crs_only(request: httpx.Request) -> httpx.Response:
        assert request.url.params["outSR"] == "3857"
        row = {"attributes": {"OBJECTID": 1}, "geometry": {"x": 1.0, "y": 2.0}}
        return httpx.Response(200, json={"spatialReference": {"wkid": 2193}, "features": [row]})

    with _client(native_crs_only) as client:
        frame = client.source(_descriptor("geoservices-feature-service")).query(crs=3857).to_geodataframe()
    assert frame.crs.to_epsg() == 2193


async def test_items_page_keeps_the_crs_header() -> None:
    with _client(ItemsServer()) as client:
        assert client.ogc_features().items("roads", crs=WEB_MERCATOR)["coordRefSys"] == WEB_MERCATOR
    async with _async_client(ItemsServer()) as client:
        page = await client.ogc_features().collection("roads").items(crs=WEB_MERCATOR)
    assert page["coordRefSys"] == WEB_MERCATOR


def _one_item(content_crs: str | None) -> Any:
    def respond(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/items/7")
        item = {"type": "Feature", "id": 7, "properties": {}, "geometry": {"type": "Point", "coordinates": [1, 2]}}
        return httpx.Response(200, json=item, headers={"Content-Crs": content_crs} if content_crs else {})

    return respond


async def test_single_item_keeps_the_crs_header() -> None:
    respond = _one_item(f"<{WEB_MERCATOR}>")
    with _client(respond) as client:
        assert client.ogc_features().item("roads", 7, crs=WEB_MERCATOR)["coordRefSys"] == WEB_MERCATOR
        assert client.ogc_features().collection("roads").item(7)["coordRefSys"] == WEB_MERCATOR
    async with _async_client(respond) as client:
        assert (await client.ogc_features().item("roads", 7))["coordRefSys"] == WEB_MERCATOR
        assert (await client.ogc_features().collection("roads").item(7))["coordRefSys"] == WEB_MERCATOR


def test_single_item_without_a_crs_header_states_none() -> None:
    with _client(_one_item(None)) as client:
        assert "coordRefSys" not in client.ogc_features().item("roads", 7)


@pytest.mark.parametrize(
    ("protocol", "query"),
    [
        ("ogc-features", Query(include_geometry=False)),
        ("ogc-features", Query(ids=[1])),
        ("ogc-features", Query(aggregation={"group_by": "zone"})),
        ("odata", Query(aggregation={"group_by": "zone"})),
        ("stac", Query(aggregation={"out_statistics": [{"statisticType": "sum", "onStatisticField": "acres"}]})),
        ("stac", Query(aggregation={"return_count_only": True})),
        ("stac", Query(include_geometry=False)),
        ("stac", Query(crs=3857)),
        ("stac", Query(cql_filter="cloud < 10")),
        ("stac", Query(where="cloud < 10")),
        ("stac", Query(where="cloud < 10", where_as_cql=True)),
        ("stac", Query(fields=["datetime"])),
        ("stac", Query(order_by="datetime")),
        ("stac", Query(spatial_filter={"geometry": {"x": 1, "y": 2}})),
        ("odata", Query(include_geometry=False)),
        ("odata", Query(crs=3857)),
        ("odata", Query(bbox=(0, 0, 1, 1))),
        ("odata", Query(cql_filter="a = 1")),
        ("geoservices-feature-service", Query(cql_filter="a = 1")),
    ],
)
async def test_option_a_protocol_cannot_carry_is_refused(protocol: str, query: Query) -> None:
    with _client(_refuse) as client:
        source = client.source(_descriptor(protocol))
        with pytest.raises(HonuaCapabilityNotSupportedError):
            source.query(query)
        with pytest.raises(HonuaCapabilityNotSupportedError):
            list(source.stream(query))
    async with _async_client(_refuse) as client:
        source = client.source(_descriptor(protocol))
        with pytest.raises(HonuaCapabilityNotSupportedError):
            await source.query(query)


async def test_stac_collection_items_send_only_what_the_endpoint_lists() -> None:
    listed = {"bbox": "0,0,1,1", "datetime": "2026-01-01T00:00:00Z", "f": "json"}
    server = ItemsServer()
    with _client(server) as client:
        assert len(client.stac().items_all("scenes", extra_params=listed, page_size=5, limit=7)) == 7
        client.stac().items("scenes", extra_params=listed)
        source = client.source(_descriptor("stac"))
        assert source.query(bbox=(0, 0, 1, 1), fields="*", offset=5).features
    async with _async_client(server) as client:
        await client.stac().items("scenes", extra_params=listed)
    sent = {name for request in server.requests for name in request.url.params}
    assert sent == {*listed, "limit", "offset"}


@pytest.mark.parametrize("name", ["filter", "fields", "sortby", "collections"])
async def test_stac_collection_items_refuse_an_unlisted_parameter(name: str) -> None:
    unlisted = {name: "a", "bbox": "0,0,1,1"}
    with _client(_refuse) as client:
        stac = client.stac()
        for read in (stac.items, stac.items_all, lambda *a, **k: list(stac.item_pages(*a, **k))):
            with pytest.raises(HonuaCapabilityNotSupportedError, match=rf"accept no {name};.*search_items"):
                read("scenes", extra_params=unlisted)
    async with _async_client(_refuse) as client:
        async_stac = client.stac()

        async def read_pages(*args: Any, **options: Any) -> list[Any]:
            return [page async for page in async_stac.item_pages(*args, **options)]

        for read_async in (async_stac.items, async_stac.items_all, read_pages):
            with pytest.raises(HonuaCapabilityNotSupportedError, match=f"accept no {name};"):
                await read_async("scenes", extra_params=unlisted)


def test_client_query_refuses_dropped_options() -> None:
    with _client(_refuse) as client:
        with pytest.raises(HonuaCapabilityNotSupportedError, match="geometry"):
            client.query("roads", protocol="ogc-features", return_geometry=False)
        with pytest.raises(HonuaCapabilityNotSupportedError, match="spatial_filter"):
            client.query("roads", protocol="ogc-features", spatial_filter={"geometry": {"x": 1, "y": 2}})


@pytest.mark.parametrize("query", [Query(extra_params={"gdbVersion": "a"}), Query(cql_filter="a = 1")])
def test_grpc_refuses_options_it_cannot_carry(query: Query, monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("grpc")
    pytest.importorskip("pyarrow")
    monkeypatch.setattr(HonuaClient, "grpc", lambda self, **kwargs: _FakeSyncGrpcClient())
    with _client(_refuse) as client:
        source = client.source(_descriptor("grpc"))
        for read in (source.query, source.to_arrow, lambda q: list(source.stream(q))):
            with pytest.raises(HonuaCapabilityNotSupportedError):
                read(query)
