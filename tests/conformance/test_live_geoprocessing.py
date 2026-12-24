"""Run the documented geoprocessing examples unchanged against the pinned server, and check their results.

The expected shapes are computed here from the source points, which are read without the SDK.
"""

from __future__ import annotations

import asyncio
import math
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

import honua_sdk
from _doc_examples import python_blocks
from examples.geoprocessing_vector_chain import VectorChainConfig, run_vector_chain, run_vector_chain_async
from honua_sdk._feature_crs import collection_in_data_uri
from honua_sdk.errors import HonuaCapabilityNotSupportedError
from honua_sdk.geoprocessing import (
    ArtifactReference,
    LayerDestination,
    LayerReference,
    LayerSelection,
    SpatialJoinOptions,
    StorageLayerId,
)
from live_layers import SCRATCH_LAYER, LiveLayer, ask_server, client_options, server_count, with_both_clients
from scripts._conformance import ConformanceTarget
from scripts.process_contract import contract, published_contract

pytestmark = [pytest.mark.integration, pytest.mark.conformance]

_DOCS = Path(__file__).resolve().parents[2] / "docs"
_ZONES = LiveLayer("test_service", 1, 1)
_BUFFER_METERS = 100.0
#: Cuts the buffer of the first zone in half, holds the second, and leaves out the third.
_STUDY_AREA = (-122.49, 37.70, -122.43, 37.74)
#: A buffer is a polygon with few corners, which is smaller than the circle that it stands for.
_SHARE_OF_CIRCLE = 0.02


def _study_area() -> dict[str, Any]:
    from shapely.geometry import box, mapping

    feature = {"type": "Feature", "properties": {}, "geometry": mapping(box(*_STUDY_AREA))}
    return {"type": "FeatureCollection", "features": [feature]}


def _example(page: str, marker: str) -> str:
    """The one block of *page* that contains *marker*."""
    (code,) = [block for _line, block in python_blocks((_DOCS / page).read_text(encoding="utf-8")) if marker in block]
    return code


def _run(target: ConformanceTarget, code: str, names: dict[str, Any]) -> dict[str, Any]:
    """Run *code* unchanged, except that its client is pointed at the pinned server."""
    connect = honua_sdk.HonuaClient
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(honua_sdk, "HonuaClient", lambda *_, **__: connect(target.base_url, **client_options(target)))
        exec(code, names)  # noqa: S102 -- runs the documentation of this repository
    return names


def _circle(longitude: float, latitude: float) -> Any:
    """The ground circle around a point, in longitude and latitude."""
    from pyproj import Geod
    from shapely.geometry import Polygon

    geod = Geod(ellps="WGS84")
    corners = [geod.fwd(longitude, latitude, bearing, _BUFFER_METERS)[:2] for bearing in range(0, 360, 2)]
    return Polygon(corners)


def _expected_zones(target: ConformanceTarget, project: Callable[[Any], Any]) -> dict[str, Any]:
    from shapely.geometry import box

    rows = ask_server(target, _ZONES, {"outFields": "zone", "outSR": 4326})["features"]
    clipped = {
        row["attributes"]["zone"]: _circle(row["geometry"]["x"], row["geometry"]["y"]).intersection(box(*_STUDY_AREA))
        for row in rows
    }
    return {zone: project(shape) for zone, shape in clipped.items() if not shape.is_empty}


def _to_web_mercator(shape: Any) -> Any:
    import geopandas

    return geopandas.GeoSeries([shape], crs=4326).to_crs(3857).iloc[0]


def _assert_same_zones(features: list[dict[str, Any]], expected: dict[str, Any]) -> None:
    from shapely.geometry import shape

    returned = {feature["properties"]["zone"]: shape(feature["geometry"]) for feature in features}
    assert returned.keys() == expected.keys() and len(features) == len(returned) == 2
    for zone, polygon in returned.items():
        assert polygon.symmetric_difference(expected[zone]).area < _SHARE_OF_CIRCLE * expected[zone].area


def _attributes(results: dict[str, Any]) -> list[dict[str, Any]]:
    """The attributes of the features that a job returned inline."""
    collection = collection_in_data_uri(ArtifactReference.from_results(results).uri)
    assert collection is not None
    return [feature["properties"] for feature in collection["features"]]


def test_the_offline_process_contract_is_the_one_of_the_server(conformance_target: ConformanceTarget) -> None:
    """After a new server pin, run ``python -m scripts.process_contract --refresh``."""
    with honua_sdk.HonuaClient(conformance_target.base_url, **client_options(conformance_target)) as client:
        assert published_contract(client) == contract()


def test_the_documented_buffer_example(conformance_target: ConformanceTarget) -> None:
    import geopandas
    from shapely.geometry import Point

    points = [Point(-122.49, 37.71), None, Point(-122.40, 37.77)]
    frame = geopandas.GeoDataFrame({"name": ["a", "b", "c"]}, geometry=points, index=[4, 5, 6], crs="EPSG:4326")
    example = _example("protocol-examples.md", '"geometry.buffer", gdf')
    names = _run(conformance_target, example, {"gdf": frame, "SERVER": ""})
    buffered = names["out_gdf"]
    assert buffered.crs == frame.crs and buffered["name"].to_dict() == {4: "a", 5: "b", 6: "c"}
    assert buffered.geometry.loc[5] is None
    for row in (4, 6):
        circle = _circle(frame.geometry.loc[row].x, frame.geometry.loc[row].y)
        difference = buffered.geometry.loc[row].symmetric_difference(circle).area
        assert difference < _SHARE_OF_CIRCLE * circle.area


def test_the_documented_chain_example(conformance_target: ConformanceTarget) -> None:
    example = _example("geoprocessing-job-lifecycle.md", "gp.chain(StorageLayerId(1)")
    names = _run(conformance_target, example, {"study_area_geojson": _study_area()})
    assert names["zones"]["honua:spatialReference"]["srid"] == 3857
    _assert_same_zones(names["zones"]["features"], _expected_zones(conformance_target, _to_web_mercator))


@pytest.mark.parametrize("mode", ["sync", "async"])
def test_the_vector_chain_script(conformance_target: ConformanceTarget, mode: str) -> None:
    config = VectorChainConfig(
        base_url=conformance_target.base_url,
        api_key=conformance_target.api_key,
        storage_layer_id=StorageLayerId(_ZONES.number),
        clip_aoi=_study_area(),
        buffer_distance=_BUFFER_METERS,
    )
    summary = asyncio.run(run_vector_chain_async(config)) if mode == "async" else run_vector_chain(config)
    assert summary.dissolved_features is not None
    _assert_same_zones(summary.dissolved_features["features"], _expected_zones(conformance_target, lambda shape: shape))


def test_a_box_selects_the_same_rows_as_a_query(conformance_target: ConformanceTarget) -> None:
    layer = LayerReference.from_catalog_layer(StorageLayerId(SCRATCH_LAYER.number), selection=LayerSelection(bbox=_STUDY_AREA))
    box_filter = {"geometry": ",".join(map(str, _STUDY_AREA)), "geometryType": "esriGeometryEnvelope", "inSR": 4326}
    rows = ask_server(conformance_target, SCRATCH_LAYER, {**box_filter, "returnIdsOnly": "true"})["objectIds"]
    assert 0 < len(rows) < server_count(conformance_target, SCRATCH_LAYER)
    for results in with_both_clients(conformance_target, lambda client: client.geoprocessing().buffer(layer, 5)):
        assert sorted(row["objectid"] for row in _attributes(results)) == sorted(rows)


def test_a_spatial_join_uses_only_the_selected_rows_of_the_join_layer(conformance_target: ConformanceTarget) -> None:
    from pyproj import Geod

    reach = 5000.0
    selected = LayerReference.from_catalog_layer(StorageLayerId(_ZONES.number), selection=LayerSelection(where="zone = 'zone-a'"))
    options = SpatialJoinOptions(predicate="dwithin", distance=reach)
    (zone,) = ask_server(conformance_target, _ZONES, {"where": "zone = 'zone-a'", "outSR": 4326})["features"]
    geod = Geod(ellps="WGS84")

    def is_near(row: dict[str, Any]) -> bool:
        place = row.get("geometry") or {"x": math.nan, "y": math.nan}
        distance = geod.inv(place["x"], place["y"], zone["geometry"]["x"], zone["geometry"]["y"])[2]
        return bool(distance <= reach)

    rows = ask_server(conformance_target, SCRATCH_LAYER, {"outFields": "objectid", "outSR": 4326})["features"]
    expected = {row["attributes"]["objectid"]: int(is_near(row)) for row in rows}
    assert set(expected.values()) == {0, 1}

    def join(client: Any) -> Any:
        return client.geoprocessing().spatial_join(StorageLayerId(SCRATCH_LAYER.number), selected, options)

    for results in with_both_clients(conformance_target, join):
        assert {row["objectid"]: row["JOIN_COUNT"] for row in _attributes(results)} == expected


def test_two_filters_of_a_join_layer_are_applied_together(conformance_target: ConformanceTarget) -> None:
    zones = StorageLayerId(_ZONES.number)
    one_zone = LayerReference.from_catalog_layer(zones, selection=LayerSelection(where="(zone >= 'zone-a')"))
    options = SpatialJoinOptions(join_where="((zone < 'zone-b') AND (zone <> 'x'))")
    alone = LayerReference.from_catalog_layer(zones, selection=LayerSelection(where="zone = 'zone-a'"))
    target = StorageLayerId(SCRATCH_LAYER.number)

    def join(client: Any) -> Any:
        gp = client.geoprocessing()
        return gp.spatial_join(target, one_zone, options)

    expected, _ = with_both_clients(conformance_target, lambda client: client.geoprocessing().spatial_join(target, alone))
    counts = {row["objectid"]: row["JOIN_COUNT"] for row in _attributes(expected)}
    assert set(counts.values()) == {0, 1}
    for results in with_both_clients(conformance_target, join):
        assert {row["objectid"]: row["JOIN_COUNT"] for row in _attributes(results)} == counts


def test_storing_a_result_says_that_the_server_offers_no_sink(conformance_target: ConformanceTarget) -> None:
    """When this fails, the server offers its sink to clients: document the call again and check what it stores."""
    destination = LayerDestination(layer="zones_out", target_srid=3857)
    with honua_sdk.HonuaClient(conformance_target.base_url, **client_options(conformance_target)) as client:
        gp = client.geoprocessing()
        with pytest.raises(HonuaCapabilityNotSupportedError):
            gp.chain(StorageLayerId(_ZONES.number)).buffer(_BUFFER_METERS).persist(destination).run()
        with pytest.raises(HonuaCapabilityNotSupportedError):
            gp.persist_layer(LayerReference.from_geojson(_study_area()), destination)
