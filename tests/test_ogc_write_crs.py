"""An OGC API Features write tells the server which coordinate system its geometry is in."""

from __future__ import annotations

import json
import math
from typing import Any

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient

pytestmark = pytest.mark.anyio

CRS84 = "http://www.opengis.net/def/crs/OGC/1.3/CRS84"
WEB_MERCATOR = "http://www.opengis.net/def/crs/EPSG/0/3857"
WGS84_LATITUDE_FIRST = "http://www.opengis.net/def/crs/EPSG/0/4326"
EARTH_RADIUS = 6378137.0
HONOLULU = (-157.858, 21.307)


def _mercator(longitude: float, latitude: float) -> list[float]:
    northing = math.log(math.tan(math.pi / 4 + math.radians(latitude) / 2))
    return [EARTH_RADIUS * math.radians(longitude), EARTH_RADIUS * northing]


def _longitude_latitude(coordinates: list[float], crs: str) -> tuple[float, float]:
    first, second = coordinates
    if crs == WEB_MERCATOR:
        latitude = 2 * math.atan(math.exp(second / EARTH_RADIUS)) - math.pi / 2
        return math.degrees(first / EARTH_RADIUS), math.degrees(latitude)
    return (second, first) if crs == WGS84_LATITUDE_FIRST else (first, second)


class _ItemServer:
    """Reads a geometry in the ``Content-Crs`` of the request, or as longitude, latitude without one."""

    def __init__(self) -> None:
        self.stored: tuple[float, float] | None = None
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        crs = request.headers.get("Content-Crs", f"<{CRS84}>").removeprefix("<").removesuffix(">")
        body = json.loads(request.content)
        if geometry := body.get("geometry"):
            self.stored = _longitude_latitude(geometry["coordinates"], crs)
        return httpx.Response(200, json={**body, "id": 1}, headers={"Content-Crs": f"<{crs}>"})


def _point(coordinates: list[float], **members: Any) -> dict[str, Any]:
    geometry = {"type": "Point", "coordinates": coordinates}
    return {"type": "Feature", "geometry": geometry, "properties": {"name": "pier"}, **members}


@pytest.mark.parametrize("operation", ["create", "replace", "patch"])
@pytest.mark.parametrize(
    ("feature", "crs"),
    [
        (_point(_mercator(*HONOLULU)), "EPSG:3857"),
        (_point(_mercator(*HONOLULU)), WEB_MERCATOR),
        (_point(_mercator(*HONOLULU), coordRefSys=WEB_MERCATOR), None),
        (_point([HONOLULU[1], HONOLULU[0]]), "EPSG:4326"),
        (_point([HONOLULU[1], HONOLULU[0]], coordRefSys=WGS84_LATITUDE_FIRST), None),
        (_point(list(HONOLULU)), "CRS84"),
        (_point(list(HONOLULU)), None),
        (_point(_mercator(*HONOLULU), coordRefSys=CRS84), "EPSG:3857"),
    ],
    ids=["code", "uri", "member", "latitude-first", "latitude-first-member", "crs84", "default", "argument-wins"],
)
async def test_a_geometry_is_stored_at_the_right_place(operation: str, feature: dict[str, Any], crs: str | None) -> None:
    server, async_server = _ItemServer(), _ItemServer()
    arguments = (feature,) if operation == "create" else (1, feature)
    with HonuaClient("http://example.test", transport=httpx.MockTransport(server)) as client:
        written = getattr(client.ogc_features().collection("piers"), f"{operation}_item")(*arguments, crs=crs)
    async with AsyncHonuaClient("http://example.test", transport=httpx.MockTransport(async_server)) as async_client:
        piers = async_client.ogc_features().collection("piers")
        async_written = await getattr(piers, f"{operation}_item")(*arguments, crs=crs)

    assert server.stored == pytest.approx(HONOLULU)
    assert async_server.stored == pytest.approx(HONOLULU)
    assert written == async_written
    (request,) = server.requests
    assert "crs" not in request.url.params


def test_an_item_that_was_written_can_be_written_again() -> None:
    server = _ItemServer()
    with HonuaClient("http://example.test", transport=httpx.MockTransport(server)) as client:
        piers = client.ogc_features().collection("piers")
        created = piers.create_item(_point(_mercator(*HONOLULU)), crs="EPSG:3857")
        server.stored = None
        piers.replace_item(1, created)
    assert server.stored == pytest.approx(HONOLULU)


def test_a_header_of_the_caller_comes_before_the_member_of_the_feature() -> None:
    server = _ItemServer()
    feature = _point(_mercator(*HONOLULU), coordRefSys=CRS84)
    with HonuaClient("http://example.test", transport=httpx.MockTransport(server)) as client:
        client.ogc_features().create_item("piers", feature, extra_headers={"content-crs": f"<{WEB_MERCATOR}>"})
    assert server.stored == pytest.approx(HONOLULU)


@pytest.mark.parametrize("reference", [{"type": "Reference", "href": WEB_MERCATOR}, "  "])
def test_a_coordinate_system_that_is_not_named_is_refused(reference: object) -> None:
    server = _ItemServer()
    feature = _point([0.0, 0.0], coordRefSys=reference)
    with HonuaClient("http://example.test", transport=httpx.MockTransport(server)) as client:
        with pytest.raises(ValueError, match="crs"):
            client.ogc_features().create_item("piers", feature)
    assert server.requests == []


@pytest.mark.parametrize("operation", ["create", "replace", "patch"])
async def test_the_argument_replaces_a_header_of_the_caller_in_any_spelling(operation: str) -> None:
    feature = _point(_mercator(*HONOLULU))
    headers = {"content-crs": f"<{CRS84}>", "CONTENT-CRS": f"<{WGS84_LATITUDE_FIRST}>", "X-Trace": "7"}
    arguments = (feature,) if operation == "create" else (1, feature)
    server, async_server = _ItemServer(), _ItemServer()
    with HonuaClient("http://example.test", transport=httpx.MockTransport(server)) as client:
        piers = client.ogc_features().collection("piers")
        getattr(piers, f"{operation}_item")(*arguments, crs="EPSG:3857", extra_headers=headers)
    async with AsyncHonuaClient("http://example.test", transport=httpx.MockTransport(async_server)) as async_client:
        async_piers = async_client.ogc_features().collection("piers")
        await getattr(async_piers, f"{operation}_item")(*arguments, crs="EPSG:3857", extra_headers=headers)

    for (request,) in (server.requests, async_server.requests):
        assert request.headers.get_list("Content-Crs") == [f"<{WEB_MERCATOR}>"]
        assert request.headers["X-Trace"] == "7"


@pytest.mark.parametrize(
    "stated",
    [{"crs": ""}, {"crs": "<>"}, {"crs": " < > "}, {"extra_headers": {"content-crs": ""}}, {"extra_headers": {"Content-Crs": "<>"}}],
    ids=["empty", "brackets", "blank-brackets", "empty-header", "header-brackets"],
)
def test_an_empty_coordinate_system_is_never_sent(stated: dict[str, Any]) -> None:
    server = _ItemServer()
    with HonuaClient("http://example.test", transport=httpx.MockTransport(server)) as client:
        with pytest.raises(ValueError, match="crs"):
            client.ogc_features().create_item("piers", _point([0.0, 0.0]), **stated)
    assert server.requests == []
