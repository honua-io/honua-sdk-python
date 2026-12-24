"""A feature that was read in one coordinate system is written with that system, or not at all."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace
from typing import Any

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient, HonuaInvalidFeatureError, SourceDescriptor
from honua_sdk.io import read_csv_features
from honua_sdk.models import Feature, QueryFeature

pytestmark = pytest.mark.anyio

WEB_MERCATOR = {"wkid": 102100, "latestWkid": 3857}
EPSG = "http://www.opengis.net/def/crs/EPSG/0/"
CRS84 = "http://www.opengis.net/def/crs/OGC/1.3/CRS84"
POINT = {"type": "Point", "coordinates": [1.0, 2.0]}


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


class _Server:
    """Answers each query with one feature, and keeps every edit."""

    def __init__(self, spatial_reference: dict[str, Any] | None) -> None:
        self.page: dict[str, Any] = {
            "objectIdFieldName": "OBJECTID",
            "features": [{"attributes": {"OBJECTID": 7, "name": "a"}, "geometry": {"x": 1.0, "y": 2.0}}],
        }
        if spatial_reference is not None:
            self.page["spatialReference"] = spatial_reference
        self.edits: list[dict[str, Any]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if not request.url.path.endswith("/applyEdits"):
            return httpx.Response(200, json=self.page)
        self.edits.append(json.loads(request.content))
        results = [{"objectId": 7, "success": True} for _ in self.edits[-1].get("updates", ())]
        return httpx.Response(200, json={"updateResults": results})

    @property
    def references(self) -> list[Any]:
        return [body["updates"][0]["geometry"].get("spatialReference") for body in self.edits]


def _client(server: Callable[[httpx.Request], httpx.Response]) -> HonuaClient:
    return HonuaClient("https://example.test", transport=httpx.MockTransport(server))


@pytest.mark.parametrize("stated", [WEB_MERCATOR, {"wkid": 2227}])
async def test_every_form_of_a_read_feature_is_written_in_its_system(stated: dict[str, Any]) -> None:
    server = _Server(stated)
    with _client(server) as client:
        layer = client.layer("parcels", 0)
        typed = client.query_feature_set("parcels", 0, extra_params={"outSR": 3857}).features
        for features in (layer.query(crs=3857).features, list(layer.stream(crs=3857)), typed):
            layer.apply_edits(updates=features)
    async with AsyncHonuaClient("https://example.test", transport=httpx.MockTransport(server)) as client:
        await client.layer("parcels", 0).apply_edits(updates=(await client.layer("parcels", 0).query()).features)
    assert server.references == [stated] * 4


def test_a_feature_in_an_unstated_system_is_refused() -> None:
    server = _Server(None)
    with _client(server) as client:
        layer = client.layer("parcels", 0)
        typed = client.query_feature_set("parcels", 0, extra_params={"outSR": 3857}).features
        paged = client.query_features_all("parcels", 0, extra_params={"outSR": 3857})
        for features in (layer.query(crs=3857).features, list(layer.stream(crs=3857)), typed, paged):
            with pytest.raises(HonuaInvalidFeatureError, match="unknown"):
                layer.apply_edits(updates=features)
        named = replace(layer.query(crs=3857).features[0], spatial_reference={"wkid": 3857})
        layer.apply_edits(updates=[named])
        layer.apply_edits(updates=layer.query().features)
    assert server.references == [{"wkid": 3857}, None]


def test_a_frame_of_an_unstated_system_is_refused_until_it_is_named() -> None:
    pytest.importorskip("geopandas")
    server = _Server(None)
    with _client(server) as client:
        layer = client.layer("parcels", 0)
        frame = layer.query(crs=3857).to_geodataframe()
        with pytest.raises(HonuaInvalidFeatureError, match="set_crs"):
            layer.apply_edits(updates=frame)
        layer.apply_edits(updates=frame.set_crs(2227))
        layer.apply_edits(updates=layer.query().to_geodataframe())
    assert server.references == [{"wkid": 2227}, None]


def test_a_merged_frame_of_an_unstated_system_is_refused_too() -> None:
    pd = pytest.importorskip("pandas")
    pytest.importorskip("geopandas")
    server = _Server(None)
    with _client(server) as client:
        layer = client.layer("parcels", 0)
        frame = layer.query(crs=3857).to_geodataframe()
        notes = pd.DataFrame({"OBJECTID": frame["OBJECTID"], "note": "checked"})
        for merged in (frame.merge(notes, on="OBJECTID"), frame.join(notes[["note"]]), frame.set_geometry(frame.translate(1))):
            with pytest.raises(HonuaInvalidFeatureError, match="set_crs"):
                layer.apply_edits(updates=merged)
        layer.apply_edits(updates=frame.merge(notes, on="OBJECTID").set_crs(2227))
        layer.apply_edits(updates=layer.query().to_geodataframe().merge(notes, on="OBJECTID"))
    assert server.references == [{"wkid": 2227}, None]


def test_features_of_local_files_and_ogc_are_written_as_x_y_in_their_system() -> None:
    pytest.importorskip("pyproj")
    north_first = QueryFeature(id=7, properties={}, geometry=POINT, spatial_reference={"uri": f"{EPSG}2193"})
    projected = QueryFeature(
        id=7, properties={}, geometry=POINT, protocol="local-flatgeobuf", spatial_reference={"wkid": 32610}
    )
    plain = Feature(attributes={"OBJECTID": 7}, geometry=POINT)
    old_style = {**POINT, "crs": {"type": "name", "properties": {"name": "urn:ogc:def:crs:EPSG::3857"}}}
    named = {"type": "Feature", "id": 7, "properties": {}, "geometry": old_style}
    server = _Server(None)
    with _client(server) as client:
        for feature in (north_first, projected, plain, named):
            client.apply_edits("parcels", 0, updates=[feature])
    assert [body["updates"][0]["geometry"] for body in server.edits] == [
        {"x": 2.0, "y": 1.0, "spatialReference": {"wkid": 2193}},
        {"x": 1.0, "y": 2.0, "spatialReference": {"wkid": 32610}},
        {"x": 1.0, "y": 2.0, "spatialReference": {"wkid": 4326}},
        {"x": 1.0, "y": 2.0, "spatialReference": {"wkid": 3857}},
    ]


def test_a_file_that_states_no_system_is_not_written_as_longitude_and_latitude(tmp_path: Any) -> None:
    path = tmp_path / "in.csv"
    path.write_text("x,y\n500000,4200000\n")
    server = _Server(None)
    with _client(server) as client, pytest.raises(HonuaInvalidFeatureError, match="unknown"):
        client.apply_edits("parcels", 0, adds=read_csv_features(path).features)
    assert server.edits == []


@pytest.mark.parametrize("shape", ["shapely", "geoservices"])
def test_a_cursor_writes_a_new_shape_in_the_system_of_the_row(shape: str) -> None:
    pytest.importorskip("shapely")
    server = _Server(WEB_MERCATOR)
    with _client(server) as client, client.layer("parcels", 0).update_cursor(crs=3857) as cursor:
        for row in cursor:
            cursor.update_row(row, geometry=row.geometry if shape == "shapely" else {"x": 5.0, "y": 6.0})
            cursor.update_row(row, geometry=POINT)
    updates = server.edits[0]["updates"]
    assert [update["geometry"]["spatialReference"] for update in updates] == [WEB_MERCATOR, {"wkid": 4326}]


def test_a_feature_is_a_spatial_filter_in_its_system() -> None:
    asked: list[httpx.QueryParams] = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.params)
        return httpx.Response(200, json=_Server(WEB_MERCATOR).page)

    unknown = QueryFeature(id=1, properties={}, geometry=POINT, spatial_reference={"state": "unknown"})
    with _client(answer) as client:
        layer = client.layer("parcels", 0)
        (feature,) = layer.query(crs=3857).features
        layer.query(spatial_filter={"geometry": feature})
        with pytest.raises(ValueError, match="unknown"):
            layer.query(spatial_filter={"geometry": unknown})
        with pytest.raises(ValueError, match="in_sr"):
            layer.query(spatial_filter={"geometry": {**POINT, "crs": {"type": "name", "properties": {"name": "?"}}}})
        with pytest.raises(ValueError, match="in_sr"):
            layer.query(spatial_filter={"geometry": {**POINT, "crs": None}})
        layer.query(spatial_filter={"geometry": unknown, "in_sr": 2227})
    assert [params["inSR"] for params in asked[1:]] == ["102100", "2227"]
    assert json.loads(asked[-1]["geometry"]) == {"x": 1.0, "y": 2.0}


@pytest.mark.parametrize("stated", [WEB_MERCATOR, {"wkid": 4326}, None])
def test_geojson_in_place_of_a_geoservices_geometry_names_its_system_or_is_refused(stated: dict[str, Any] | None) -> None:
    server = _Server(stated)
    with _client(server) as client:
        layer = client.layer("parcels", 0)
        reads = [
            *layer.query().features,
            *layer.stream(),
            *client.query_feature_set("parcels", 0).features,
            *client.query("parcels").features,
            *client.iter_query("parcels"),
        ]
        for feature in reads:
            changed = replace(feature, geometry=POINT)
            if stated is WEB_MERCATOR:
                with pytest.raises(HonuaInvalidFeatureError, match="spatialReference of the geometry"):
                    layer.apply_edits(updates=[changed])
                changed = replace(feature, geometry={**POINT, "spatialReference": {"wkid": 4326}})
            layer.apply_edits(updates=[changed])
    assert server.references == [{"wkid": 4326}] * 5


@pytest.mark.parametrize(
    ("reference", "label"),
    [
        ({"wkt": "+proj=utm +zone=10 +datum=WGS84 +units=m +type=crs"}, {"wkid": 32610}),
        ({"wkt": "+proj=tmerc +lon_0=-122.5 +datum=WGS84 +units=m +type=crs"}, None),
        ({"uri": "https://example.com/my/crs"}, None),
        ({"wkid": 0}, None),
        ({"wkid": {"a": 1}}, None),
    ],
    ids=["definition with a code", "definition without a code", "private uri", "zero", "mapping"],
)
def test_a_label_is_a_code_because_a_server_ignores_other_ones(
    reference: dict[str, Any], label: dict[str, Any] | None
) -> None:
    pytest.importorskip("pyproj")
    server = _Server(None)
    shape = {"x": 1.0, "y": 2.0}
    feature = QueryFeature(id=7, properties={}, geometry=shape, spatial_reference=reference)
    raw = {"attributes": {"OBJECTID": 7}, "geometry": {**shape, "spatialReference": reference}}
    with _client(server) as client:
        for edit in (feature, raw):
            if label is None:
                with pytest.raises(HonuaInvalidFeatureError, match="EPSG or ESRI code"):
                    client.apply_edits("parcels", 0, updates=[edit])
            else:
                client.apply_edits("parcels", 0, updates=[edit])
    assert [sent["wkid"] for sent in server.references] == ([] if label is None else [label["wkid"]] * 2)


class _OgcServer:
    def __init__(self, content_crs: str | None) -> None:
        self._headers = {} if content_crs is None else {"Content-Crs": f"<{content_crs}>"}
        self.content_crs: list[str | None] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        item = {"type": "Feature", "id": 7, "properties": {}, "geometry": POINT}
        if request.method != "GET":
            self.content_crs.append(request.headers.get("Content-Crs"))
            return httpx.Response(200, json=item)
        is_item = request.url.path.endswith("/7")
        body = item if is_item else {"type": "FeatureCollection", "features": [item]}
        return httpx.Response(200, json=body, headers=self._headers)


def _ogc_reads(client: HonuaClient, crs: str | None) -> list[dict[str, Any]]:
    collection = client.ogc_features().collection("parcels")
    descriptor = SourceDescriptor.from_dict(
        {"id": "parcels", "protocol": "ogc-features", "locator": {"collection_id": "parcels"}}
    )
    return [
        collection.item(7, crs=crs),
        collection.items(crs=crs)["features"][0],
        *collection.iter_items(crs=crs),
        *(dict(feature.raw) for feature in client.source(descriptor).query(crs=crs).features),
        *(dict(feature.raw) for feature in client.source(descriptor).stream(crs=crs)),
    ]


def test_every_ogc_item_is_written_back_in_the_system_it_was_read_in() -> None:
    server = _OgcServer(f"{EPSG}2193")
    with _client(server) as client:
        collection = client.ogc_features().collection("parcels")
        items = _ogc_reads(client, f"{EPSG}2193")
        for item in items:
            collection.replace_item(7, item)
            collection.create_item(item)
            collection.patch_item(7, item)
    assert server.content_crs == [f"<{EPSG}2193>"] * 3 * len(items)


def test_an_ogc_item_in_an_unstated_system_is_refused() -> None:
    server = _OgcServer(None)
    with _client(server) as client:
        collection = client.ogc_features().collection("parcels")
        items = _ogc_reads(client, f"{EPSG}2193")
        for item in items:
            for write in (lambda body: collection.replace_item(7, body), collection.create_item):
                with pytest.raises(ValueError, match="Name the coordinate system"):
                    write(item)
        collection.replace_item(7, items[0], crs=f"{EPSG}2193")
        collection.replace_item(7, _ogc_reads(client, CRS84)[0])
        collection.patch_item(7, {**items[0], "geometry": None})
    assert server.content_crs == [f"<{EPSG}2193>", None, None]


@pytest.mark.parametrize(("name", "sent"), [("EPSG:3857", f"<{EPSG}3857>"), ("EPSG:4326", None), ("EPSG:2193", "")])
def test_an_item_that_names_its_system_in_a_crs_member(name: str, sent: str | None) -> None:
    if name == "EPSG:2193":
        pytest.importorskip("pyproj")
    item = {
        "type": "Feature",
        "properties": {},
        "geometry": POINT,
        "crs": {"type": "name", "properties": {"name": name}},
    }
    server = _OgcServer(None)
    with _client(server) as client:
        collection = client.ogc_features().collection("parcels")
        if sent == "":
            with pytest.raises(ValueError, match="axis order"):
                collection.create_item(item)
        else:
            collection.create_item(item)
            assert server.content_crs == [sent]


@pytest.mark.parametrize("crs", ["2193", "garbage", "é:1", "EPSG:2193\r\nX: 1", 'PROJCRS["Mine",ID["EPSG",1]]'])
def test_text_that_is_no_identifier_is_not_sent_as_the_system_of_an_item(crs: str) -> None:
    server = _OgcServer(None)
    with _client(server) as client, pytest.raises(ValueError, match="not an identifier"):
        client.ogc_features().collection("parcels").replace_item(7, {"type": "Feature", "geometry": POINT}, crs=crs)
    assert server.content_crs == []


@pytest.mark.parametrize(
    "named",
    [{"spatialReference": {"wkid": 3857}}, {"crs": {"type": "name", "properties": {"name": "EPSG:3857"}}}],
    ids=["spatialReference", "crs"],
)
def test_a_new_geometry_of_an_item_is_written_in_the_system_that_it_names(named: dict[str, Any]) -> None:
    server = _OgcServer(f"{EPSG}2193")
    with _client(server) as client:
        collection = client.ogc_features().collection("parcels")
        item = collection.item(7, crs=f"{EPSG}2193")
        collection.replace_item(7, {**item, "geometry": {**POINT, **named}})
        collection.replace_item(7, {**item, "geometry": {**POINT, "spatialReference": {"wkid": 4326}}})
    assert server.content_crs == [f"<{EPSG}3857>", None]
