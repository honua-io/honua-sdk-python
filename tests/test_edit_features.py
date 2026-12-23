"""Every feature shape a caller can hold is written the same way, and nothing else is sent."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient, HonuaInvalidFeatureError
from honua_sdk.models import Feature, FeatureSet, QueryFeature

pytestmark = pytest.mark.anyio

WGS84 = {"wkid": 4326}
ATTRIBUTES = {"name": "Hydrant"}


class _EditRecorder:
    def __init__(self) -> None:
        self.bodies: list[dict[str, Any]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.bodies.append(body)
        results = {
            name: [{"objectId": index + 1, "success": True} for index in range(len(body.get(edits, [])))]
            for name, edits in (("addResults", "adds"), ("updateResults", "updates"))
        }
        return httpx.Response(200, json={name: items for name, items in results.items() if items})

    def features(self, operation: str = "adds") -> list[dict[str, Any]]:
        return [feature for body in self.bodies for feature in body.get(operation, [])]


def _client(recorder: Callable[[httpx.Request], httpx.Response]) -> HonuaClient:
    return HonuaClient("http://example.test", transport=httpx.MockTransport(recorder))


_POINT = {"type": "Point", "coordinates": [-157.8, 21.3]}
_LABELLED_POINT = {"x": -157.8, "y": 21.3, "spatialReference": WGS84}

FEATURES: dict[str, tuple[Any, dict[str, Any]]] = {
    "wire": ({"attributes": ATTRIBUTES, "geometry": {"x": 1.0, "y": 2.0}}, {"x": 1.0, "y": 2.0}),
    "wire with an empty reference": (
        {"attributes": ATTRIBUTES, "geometry": {"x": 1.0, "y": 2.0, "spatialReference": None}},
        {"x": 1.0, "y": 2.0},
    ),
    "wire with GeoJSON geometry": ({"attributes": ATTRIBUTES, "geometry": _POINT}, _LABELLED_POINT),
    "GeoJSON": ({"type": "Feature", "id": 7, "properties": ATTRIBUTES, "geometry": _POINT}, _LABELLED_POINT),
    "Feature": (Feature(ATTRIBUTES, {"x": 1.0, "y": 2.0, "z": 3.0}, has_z=True), {"x": 1.0, "y": 2.0, "z": 3.0, "hasZ": True}),
    "FeatureServer QueryFeature": (
        QueryFeature(id=7, properties=ATTRIBUTES, geometry={"x": 1.0, "y": 2.0}, protocol="geoservices-feature-service"),
        {"x": 1.0, "y": 2.0},
    ),
    "OGC QueryFeature": (
        QueryFeature(id="a.7", properties=ATTRIBUTES, geometry=_POINT, protocol="ogc-features"),
        _LABELLED_POINT,
    ),
    "gRPC QueryFeature": (QueryFeature(id=7, properties=ATTRIBUTES, geometry=_POINT, protocol="grpc"), {"x": -157.8, "y": 21.3}),
}


@pytest.mark.parametrize("name", FEATURES)
async def test_every_feature_shape_becomes_one_wire_feature(name: str) -> None:
    feature, geometry = FEATURES[name]
    recorder = _EditRecorder()
    with _client(recorder) as client:
        client.apply_edits("parcels", 0, adds=[feature])
        source = client.layer("parcels", 0)
        source.apply_edits(adds=[feature])
        with source.insert_cursor() as cursor:
            cursor.insert_row(feature)
        with source.insert_cursor() as cursor:
            cursor.insert_rows([feature])
    async with AsyncHonuaClient("http://example.test", transport=httpx.MockTransport(recorder)) as async_client:
        await async_client.apply_edits("parcels", 0, adds=[feature])
        async with async_client.layer("parcels", 0).insert_cursor() as async_cursor:
            async_cursor.insert_row(feature)
            async_cursor.insert_rows([feature])
    assert recorder.features() == [{"attributes": ATTRIBUTES, "geometry": geometry}] * 7


@pytest.mark.parametrize(
    "features",
    [
        ["a", "b"],
        "features",
        {"attributes": ATTRIBUTES},
        7,
        [ATTRIBUTES],
        [{}],
        [None],
        [{"attributes": ["name"]}],
        [{"attributes": None}],
        [{"attributes": ATTRIBUTES, "geometri": _POINT}],
        [{"type": "FeatureCollection", "features": []}],
        [{"type": "Feature", "properties": "name", "geometry": None}],
        [{"type": "Feature", "properties": {}, "geometry": "POINT (1 2)"}],
        [{"attributes": ATTRIBUTES, "geometry": "POINT (1 2)"}],
        [{"attributes": ATTRIBUTES, "geometry": {"lon": 1, "lat": 2}}],
        [{"attributes": ATTRIBUTES, "geometry": {"xmin": 0, "ymin": 0, "xmax": 1, "ymax": 1}}],
        [{"attributes": ATTRIBUTES, "geometry": {"x": 1, "y": 2, "spatialReference": {"wkid": "4326"}}}],
        [{"attributes": ATTRIBUTES, "geometry": {"x": 1, "y": 2, "spatialReference": 4326}}],
        [{"attributes": ATTRIBUTES, "geometry": {"x": 1, "y": 2, "spatialReference": 0}}],
        [{"attributes": ATTRIBUTES, "geometry": {"x": 1, "y": 2, "spatialReference": {"wkt": " "}}}],
        [{"attributes": ATTRIBUTES, "geometry": {"type": "Point", "coordinates": []}}],
        [{"attributes": ATTRIBUTES, "geometry": {"type": "GeometryCollection", "geometries": []}}],
    ],
)
def test_anything_else_is_refused_before_a_request(features: Any) -> None:
    recorder = _EditRecorder()
    with _client(recorder) as client:
        source = client.layer("parcels", 0)
        for operation in ("adds", "updates"):
            with pytest.raises(HonuaInvalidFeatureError):
                client.apply_edits("parcels", 0, **{operation: features})
            with pytest.raises(HonuaInvalidFeatureError):
                source.apply_edits(**{operation: features})
        with source.insert_cursor() as cursor, pytest.raises(HonuaInvalidFeatureError):
            cursor.insert_rows(features)
    assert recorder.bodies == []


@pytest.mark.parametrize("row", ["name", ["a"], None])
def test_insert_row_refuses_a_value_that_is_not_a_row(row: Any) -> None:
    with _client(_EditRecorder()) as client, client.layer("parcels", 0).insert_cursor() as cursor:
        with pytest.raises(HonuaInvalidFeatureError):
            cursor.insert_row(row)
        with pytest.raises(HonuaInvalidFeatureError, match="geometry"):
            cursor.insert_row({"attributes": {}}, {"x": 1, "y": 2})


def test_an_update_names_its_feature() -> None:
    recorder = _EditRecorder()
    read = FeatureSet.from_dict(
        {"objectIdFieldName": "station_id", "features": [{"attributes": {"station_id": 4, "name": "old"}}]}
    )
    updates: list[Any] = [
        *read.features,
        {"type": "Feature", "id": 5, "properties": {"name": "b"}, "geometry": None},
        {"id": 6, "attributes": {"name": "c"}},
        {"attributes": {"objectid": 7, "name": "d"}, "geometry": None},
    ]
    with _client(recorder) as client:
        client.apply_edits("parcels", 0, updates=updates)
    assert recorder.features("updates") == [
        {"attributes": {"station_id": 4, "name": "old"}},
        {"attributes": {"name": "b", "OBJECTID": 5}},
        {"attributes": {"name": "c", "OBJECTID": 6}},
        {"attributes": {"objectid": 7, "name": "d"}, "geometry": None},
    ]


def test_polygon_rings_are_oriented_for_the_server() -> None:
    recorder = _EditRecorder()
    outer = [[0, 0], [4, 0], [4, 4], [0, 4], [0, 0]]
    hole = [[1, 1], [1, 2], [2, 2], [2, 1], [1, 1]]
    with _client(recorder) as client:
        polygon = {"type": "Polygon", "coordinates": [outer, hole]}
        client.apply_edits("parcels", 0, adds=[{"attributes": {}, "geometry": polygon}])
    (feature,) = recorder.features()
    assert feature["geometry"]["rings"] == [outer[::-1], hole[::-1]]


class _WebMercatorLayer:
    """A layer in EPSG:3857 that projects each written geometry from the reference it states."""

    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        from pyproj import Transformer

        if not request.url.path.endswith("/applyEdits"):
            features = [
                {**row, "attributes": {"OBJECTID": index + 1, **row["attributes"]}} for index, row in enumerate(self.rows)
            ]
            reference = {"wkid": 102100, "latestWkid": 3857}
            return httpx.Response(
                200, json={"objectIdFieldName": "OBJECTID", "spatialReference": reference, "features": features}
            )
        adds = json.loads(request.content)["adds"]
        for add in adds:
            unknown = set(add["attributes"]) - {"name", "depth"}
            assert not unknown, f"the layer has no field {unknown}"
            x, y = add["geometry"]["x"], add["geometry"]["y"]
            wkid = add["geometry"].get("spatialReference", {}).get("wkid", 3857)
            x, y = Transformer.from_crs(wkid, 3857, always_xy=True).transform(x, y)
            self.rows.append({"attributes": add["attributes"], "geometry": {"x": x, "y": y}})
        return httpx.Response(200, json={"addResults": [{"objectId": i + 1, "success": True} for i in range(len(adds))]})


@pytest.mark.parametrize("writer", ["apply_edits", "insert_rows"])
def test_a_wgs84_frame_reads_back_from_a_web_mercator_layer(writer: str) -> None:
    gpd = pytest.importorskip("geopandas")
    from shapely.geometry import Point

    from honua_sdk.geopandas import result_to_geodataframe

    frame = gpd.GeoDataFrame(
        {"name": ["A", "B"], "depth": [1.5, float("nan")]},
        geometry=[Point(-157.8583, 21.3069), Point(-155.09, 19.72)],
        crs="EPSG:4326",
    )
    layer, copy = _WebMercatorLayer(), _WebMercatorLayer()
    with _client(layer) as client:
        source = client.layer("wells", 0)
        if writer == "apply_edits":
            assert source.apply_edits(adds=frame).all_succeeded
        else:
            with source.insert_cursor() as cursor:
                cursor.insert_rows(frame)
        read = result_to_geodataframe(source.query()).drop(columns="OBJECTID")
    assert list(read["name"]) == ["A", "B"]
    assert layer.rows[1]["attributes"]["depth"] is None
    for original, returned in zip(frame.geometry, read.to_crs("EPSG:4326").geometry, strict=True):
        assert returned.distance(original) < 1e-9

    assert "id" in read.columns
    with _client(copy) as client:
        client.apply_edits("copy", 0, adds=read[read["name"] == "B"].to_crs("EPSG:4326"))
    assert [row["attributes"]["name"] for row in copy.rows] == ["B"]
    assert copy.rows[0]["geometry"]["x"] == pytest.approx(layer.rows[1]["geometry"]["x"])


def test_a_frame_keeps_an_id_field_that_belongs_to_the_layer() -> None:
    gpd = pytest.importorskip("geopandas")
    from shapely.geometry import Point

    from honua_sdk.geopandas import ogc_features_to_geodataframe

    own = gpd.GeoDataFrame({"id": [9]}, geometry=[Point(1, 2)], crs="EPSG:4326")
    read = ogc_features_to_geodataframe(
        {"features": [{"type": "Feature", "id": 1, "properties": {"id": 9}, "geometry": _POINT}]}
    )
    added = ogc_features_to_geodataframe(
        {"features": [{"type": "Feature", "id": 3, "properties": {"name": "x"}, "geometry": _POINT}]}
    )
    recorder = _EditRecorder()
    with _client(recorder) as client:
        for frame in (own, read, added):
            client.apply_edits("parcels", 0, adds=frame)
        client.apply_edits("parcels", 0, updates=added)
    assert [feature["attributes"] for feature in recorder.features()] == [{"id": 9}, {"id": 9}, {"name": "x"}]
    assert [feature["attributes"] for feature in recorder.features("updates")] == [{"name": "x", "OBJECTID": 3}]


@pytest.mark.parametrize("column", ["id", "OBJECTID"])
def test_a_frame_row_without_an_id_leaves_the_other_object_ids_whole(column: str) -> None:
    gpd = pytest.importorskip("geopandas")
    import pandas as pd
    from shapely.geometry import Point

    from honua_sdk.geopandas import ogc_features_to_geodataframe

    if column == "id":
        frame = ogc_features_to_geodataframe(
            {"features": [{"type": "Feature", "id": 3, "properties": {"name": "x"}, "geometry": _POINT}]}
        )
    else:
        frame = gpd.GeoDataFrame({"OBJECTID": [3], "name": ["x"]}, geometry=[Point(1, 2)], crs="EPSG:4326")
    attributes = dict(frame.attrs)
    frame = pd.concat([frame, gpd.GeoDataFrame({"name": ["y"]}, geometry=[Point(3, 4)], crs="EPSG:4326")])
    frame[column] = frame[column].astype("float64")
    frame.attrs = attributes
    recorder = _EditRecorder()
    with _client(recorder) as client:
        client.apply_edits("parcels", 0, updates=frame)
    first, second = recorder.features("updates")
    assert first["attributes"] == {"name": "x", "OBJECTID": 3}
    assert isinstance(first["attributes"]["OBJECTID"], int)
    assert second["attributes"].get("OBJECTID") is None


def test_an_update_with_two_object_id_fields_is_refused() -> None:
    recorder = _EditRecorder()
    ambiguous = {"id": 1, "attributes": {"OBJECTID": 1, "objectid": 2}}
    with _client(recorder) as client, pytest.raises(HonuaInvalidFeatureError, match="Ambiguous"):
        client.apply_edits("parcels", 0, updates=[ambiguous])
    assert recorder.bodies == []


def test_a_frame_states_where_its_coordinates_are_or_is_refused() -> None:
    gpd = pytest.importorskip("geopandas")
    from shapely.geometry import GeometryCollection, Point

    def frame(crs: str | None, *coordinates: float) -> Any:
        return gpd.GeoDataFrame({"name": ["x"]}, geometry=[Point(*coordinates)], crs=crs)

    collection = gpd.GeoDataFrame({"name": ["x"]}, geometry=[GeometryCollection([Point(1, 2)])], crs="EPSG:4326")
    recorder = _EditRecorder()
    with _client(recorder) as client:
        for accepted in (frame("OGC:CRS84", 1, 2), frame("ESRI:102003", 1, 2), frame(None, 1, 2), frame("EPSG:4326")):
            client.apply_edits("parcels", 0, adds=accepted)
        for refused in (frame("+proj=laea +lat_0=12 +lon_0=34", 1, 2), gpd.GeoDataFrame({"name": ["x"]}), collection):
            with pytest.raises(HonuaInvalidFeatureError):
                client.apply_edits("parcels", 0, adds=refused)
    geometries = [feature.get("geometry") for feature in recorder.features()]
    assert geometries == [
        {"x": 1.0, "y": 2.0, "spatialReference": WGS84},
        {"x": 1.0, "y": 2.0, "spatialReference": {"wkid": 102003}},
        {"x": 1.0, "y": 2.0},
        None,
    ]


def test_cursors_take_shapely_geometries_in_layer_coordinates() -> None:
    shapely_geometry = pytest.importorskip("shapely.geometry")
    recorder = _EditRecorder()
    with _client(recorder) as client, client.layer("parcels", 0).insert_cursor() as cursor:
        cursor.insert_row(ATTRIBUTES, shapely_geometry.Point(5, 6, 7))
        cursor.insert_row(ATTRIBUTES, shapely_geometry.Point())
        cursor.insert_row(ATTRIBUTES, _POINT)
    assert [feature["geometry"] for feature in recorder.features()] == [
        {"x": 5.0, "y": 6.0, "z": 7.0, "hasZ": True},
        None,
        _LABELLED_POINT,
    ]
