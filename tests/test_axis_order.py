"""Coordinates of a CRS that puts north first are turned to x, y before they are labelled."""

from __future__ import annotations

import json
import sys
from typing import Any

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient, SourceDescriptor
from honua_sdk._axis_order import _puts_north_first, x_first
from honua_sdk.arrow import result_to_arrow

pytest.importorskip("geopandas")

from honua_sdk.geopandas import ogc_features_to_geodataframe, to_geodataframe

pytestmark = pytest.mark.anyio

EPSG = "http://www.opengis.net/def/crs/EPSG/0/"
CRS84 = "http://www.opengis.net/def/crs/OGC/1.3/CRS84"
WELLINGTON = (1_749_000.0, 5_428_000.0)

NORTH_FIRST = [f"{EPSG}2193", f"{EPSG}4326", f"{EPSG}3035", f"{EPSG}32661", "urn:ogc:def:crs:EPSG::2193"]
EAST_FIRST = [CRS84, f"{EPSG}3857", f"{EPSG}32760", f"{EPSG}3031", f"{EPSG}3413", f"{EPSG}2046"]

DESCRIPTOR = SourceDescriptor.from_dict(
    {"id": "roads", "protocol": "ogc-features", "locator": {"collection_id": "roads"}, "capabilities": ["query"]}
)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _feature(geometry: dict[str, Any] | None, feature_id: int = 1) -> dict[str, Any]:
    return {"type": "Feature", "id": feature_id, "properties": {"name": "a"}, "geometry": geometry}


def _serve(content_crs: str, *geometries: dict[str, Any] | None) -> httpx.MockTransport:
    rows = [_feature(geometry, index) for index, geometry in enumerate(geometries)]
    page = {"type": "FeatureCollection", "features": rows, "numberMatched": len(rows)}
    return httpx.MockTransport(
        lambda request: httpx.Response(200, json=page, headers={"Content-Crs": f"<{content_crs}>"})
    )


def _point(first: float, second: float) -> dict[str, Any]:
    return {"type": "Point", "coordinates": [first, second]}


@pytest.mark.parametrize(
    ("content_crs", "sent"),
    [*((crs, WELLINGTON[::-1]) for crs in NORTH_FIRST), *((crs, WELLINGTON) for crs in EAST_FIRST)],
)
async def test_every_frame_holds_x_then_y(content_crs: str, sent: tuple[float, float]) -> None:
    transport = _serve(content_crs, _point(*sent))
    with HonuaClient("https://example.test", transport=transport) as client:
        source = client.source(DESCRIPTOR)
        frames = [
            source.query().to_geodataframe(),
            source.to_geodataframe(),
            to_geodataframe(source.query()),
            to_geodataframe(client.query("roads", protocol="ogc-features")),
            ogc_features_to_geodataframe(client.ogc_features().items("roads")),
        ]
    async with AsyncHonuaClient("https://example.test", transport=transport) as async_client:
        frames.append(await async_client.source(DESCRIPTOR).to_geodataframe())
    assert [(frame.geometry[0].x, frame.geometry[0].y) for frame in frames] == [WELLINGTON] * len(frames)
    assert all(frame.crs is not None for frame in frames)


def test_reprojection_of_a_north_first_result_lands_on_the_place() -> None:
    x, y = WELLINGTON
    with HonuaClient("https://example.test", transport=_serve(f"{EPSG}2193", _point(y, x))) as client:
        frame = client.source(DESCRIPTOR).query(crs=2193).to_geodataframe().to_crs(4326)
    assert (frame.geometry[0].x, frame.geometry[0].y) == pytest.approx((174.78, -41.29), abs=0.05)


def test_every_geometry_type_is_turned_and_keeps_its_height() -> None:
    line = [[10.0, 1.0], [20.0, 2.0]]
    ring = [[10.0, 1.0], [10.0, 2.0], [20.0, 2.0], [10.0, 1.0]]
    geometries: list[dict[str, Any] | None] = [
        {"type": "Point", "coordinates": [10.0, 1.0, 7.0]},
        {"type": "LineString", "coordinates": line},
        {"type": "MultiPolygon", "coordinates": [[ring]]},
        {"type": "GeometryCollection", "geometries": [_point(10.0, 1.0), {"type": "LineString", "coordinates": line}]},
        None,
    ]
    with HonuaClient("https://example.test", transport=_serve(f"{EPSG}2193", *geometries)) as client:
        frame = client.source(DESCRIPTOR).query().to_geodataframe()
    assert frame.geometry[0].coords[0] == (1.0, 10.0, 7.0)
    assert [frame.geometry[index].bounds for index in (1, 2, 3)] == [(1.0, 10.0, 2.0, 20.0)] * 3
    assert frame.geometry[4] is None


def test_arrow_tables_hold_x_then_y() -> None:
    pytest.importorskip("pyarrow")
    x, y = WELLINGTON
    with HonuaClient("https://example.test", transport=_serve(f"{EPSG}2193", _point(y, x))) as client:
        tables = [
            client.source(DESCRIPTOR).to_arrow(),
            result_to_arrow(client.query("roads", protocol="ogc-features")),
        ]
    for frame in map(to_geodataframe, tables):
        assert (frame.geometry[0].x, frame.geometry[0].y) == WELLINGTON
        assert frame.crs.to_epsg() == 2193


def test_arrow_text_geometry_holds_x_then_y_without_shapely(monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("pyarrow")
    x, y = WELLINGTON
    with HonuaClient("https://example.test", transport=_serve(f"{EPSG}2193", _point(y, x))) as client:
        result = client.source(DESCRIPTOR).query()
    monkeypatch.setitem(sys.modules, "shapely", None)
    text = result_to_arrow(result).column("geometry")[0].as_py()
    assert json.loads(text) == _point(x, y)


@pytest.fixture
def without_geometry_libraries(monkeypatch: pytest.MonkeyPatch) -> None:
    _puts_north_first.cache_clear()
    for module in ("pyproj", "shapely"):
        monkeypatch.setitem(sys.modules, module, None)


@pytest.mark.usefixtures("without_geometry_libraries")
@pytest.mark.parametrize(("code", "sent"), [(3857, _point(3.0, 4.0)), (4326, _point(4.0, 3.0))])
def test_arrow_needs_no_axis_lookup_for_a_common_crs(code: int, sent: dict[str, Any]) -> None:
    pytest.importorskip("pyarrow")
    with HonuaClient("https://example.test", transport=_serve(f"{EPSG}{code}", sent)) as client:
        table = result_to_arrow(client.source(DESCRIPTOR).query())
    assert json.loads(table.column("geometry")[0].as_py()) == _point(3.0, 4.0)


@pytest.mark.usefixtures("without_geometry_libraries")
def test_arrow_needs_no_axis_lookup_without_a_geometry() -> None:
    pytest.importorskip("pyarrow")
    with HonuaClient("https://example.test", transport=_serve(f"{EPSG}2193", None)) as client:
        assert result_to_arrow(client.source(DESCRIPTOR).query()).num_rows == 1


def test_bounds_of_a_geometry_turn_with_its_coordinates() -> None:
    line = {"type": "LineString", "coordinates": [[1.0, 10.0, 5.0], [2.0, 20.0, 6.0]]}
    turned = x_first({**line, "bbox": [1.0, 10.0, 5.0, 2.0, 20.0, 6.0]}, f"{EPSG}2193")
    assert turned["coordinates"] == [[10.0, 1.0, 5.0], [20.0, 2.0, 6.0]]
    assert turned["bbox"] == [10.0, 1.0, 5.0, 20.0, 2.0, 6.0]


def test_features_keep_the_order_the_server_sent() -> None:
    x, y = WELLINGTON
    with HonuaClient("https://example.test", transport=_serve(f"{EPSG}2193", _point(y, x))) as client:
        feature = client.source(DESCRIPTOR).query().features[0]
    assert feature.geometry == _point(y, x)


def test_legacy_geojson_crs_member_does_not_change_the_order() -> None:
    x, y = WELLINGTON
    named = {"type": "name", "properties": {"name": "urn:ogc:def:crs:EPSG::2193"}}
    frame = ogc_features_to_geodataframe({"type": "FeatureCollection", "crs": named, "features": [_feature(_point(x, y))]})
    assert (frame.geometry[0].x, frame.geometry[0].y) == WELLINGTON
    assert frame.crs.to_epsg() == 2193


def test_response_crs_wins_over_a_legacy_crs_member() -> None:
    x, y = WELLINGTON
    page = {"type": "FeatureCollection", "features": [_feature(_point(y, x))], "coordRefSys": f"{EPSG}2193"}
    frame = ogc_features_to_geodataframe({**page, "crs": "EPSG:3857"})
    assert (frame.geometry[0].x, frame.geometry[0].y) == WELLINGTON
    assert frame.crs.to_epsg() == 2193


def test_empty_geometry_stays_empty() -> None:
    empty = {"type": "Polygon", "coordinates": []}
    with HonuaClient("https://example.test", transport=_serve(f"{EPSG}2193", empty)) as client:
        frame = client.source(DESCRIPTOR).query().to_geodataframe()
    assert frame.geometry[0].is_empty


def test_geoservices_results_are_already_x_then_y() -> None:
    x, y = WELLINGTON
    reply = {"spatialReference": {"wkid": 2193}, "features": [{"attributes": {"OBJECTID": 1}, "geometry": {"x": x, "y": y}}]}
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=reply))
    with HonuaClient("https://example.test", transport=transport) as client:
        frames = [
            client.layer("roads", 0).query(crs=2193).to_geodataframe(),
            to_geodataframe(client.query("roads", extra_params={"outSR": 2193})),
        ]
    for frame in frames:
        assert (frame.geometry[0].x, frame.geometry[0].y) == WELLINGTON
        assert frame.crs.to_epsg() == 2193
