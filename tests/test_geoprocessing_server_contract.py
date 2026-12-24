"""What the geoprocessing clients send to a server that refuses what the pinned server refuses."""

from __future__ import annotations

import base64
from collections.abc import Callable
from typing import Any

import pytest

from _gp_server import FEATURES, POINT, STREAM, UTM_4N, WEB_MERCATOR, GpServer, Run, in_crs, layer_output, runner
from honua_sdk.geoprocessing import LayerReference, LayerSelection, SpatialJoinOptions


@pytest.fixture(params=["sync", "async"])
def run(request: pytest.FixtureRequest) -> Run:
    return runner(request.param)


# The filter of a join layer


@pytest.mark.parametrize(
    "case",
    [
        ("kind = 'park'", None, "kind = 'park'"),
        ("kind = 'park'", "acres > 5", "kind = 'park' AND acres > 5"),
        ("kind = 'park' OR kind = 'lake'", "acres > 5", "(kind = 'park' OR kind = 'lake') AND acres > 5"),
        ("name = 'Hill OR Dale'", "acres > 5", "name = 'Hill OR Dale' AND acres > 5"),
        (None, "acres > 5", "acres > 5"),
    ],
)
def test_a_spatial_join_filters_its_join_layer(run: Run, case: tuple[str | None, str | None, str]) -> None:
    selected, join_where, sent = case
    server = GpServer()
    selection = LayerSelection(where=selected) if selected else None
    parks = LayerReference.from_catalog_layer(2, selection=selection)
    run(server, lambda gp: gp.spatial_join(1, parks, SpatialJoinOptions(join_where=join_where)))
    run(server, lambda gp: gp.chain(1).spatial_join(parks, SpatialJoinOptions(join_where=join_where)).run())
    assert [inputs["joinWhere"] for _process, inputs in server.sent] == [sent, sent]


@pytest.mark.parametrize("selection", [LayerSelection(object_ids=[1, 2]), LayerSelection(bbox=[0, 0, 1, 1])])
def test_a_join_layer_selection_the_server_cannot_apply_is_refused(run: Run, selection: LayerSelection) -> None:
    server = GpServer()
    parks = LayerReference.from_catalog_layer(2, selection=selection)
    with pytest.raises(ValueError, match="filters the join layer of a spatial join by SQL only"):
        run(server, lambda gp: gp.spatial_join(1, parks))
    assert server.sent == []


# The selection of a catalog layer


_SELECTED = LayerReference.from_catalog_layer(
    7, selection=LayerSelection(bbox=[-158, 21, -157, 22], spatial_rel="esriSpatialRelContains")
)


@pytest.mark.parametrize(
    "call",
    [
        lambda gp: gp.buffer(_SELECTED, 10),
        lambda gp: gp.dissolve(_SELECTED, fields=["zone"]),
        lambda gp: gp.spatial_join(_SELECTED, 2),
        lambda gp: gp.chain(_SELECTED).buffer(10).run(),
        lambda gp: gp.execute("analytics.buffer-aggregate", _SELECTED, parameters={"distance": 10}),
    ],
    ids=["buffer", "dissolve", "spatial_join", "chain", "execute"],
)
def test_a_box_reaches_the_server_with_its_crs_and_relation(run: Run, call: Callable[[Any], Any]) -> None:
    server = GpServer()
    run(server, call)
    sent = server.sent[0][1]
    spatial = {name: sent.get(name) for name in ("geometry", "geometryType", "inSR", "spatialRel")}
    assert spatial == {
        "geometry": "-158,21,-157,22",
        "geometryType": "esriGeometryEnvelope",
        "inSR": "4326",
        "spatialRel": "esriSpatialRelContains",
    }


def test_a_single_process_refuses_to_return_a_layer_in_another_crs(run: Run) -> None:
    server = GpServer()
    layer = LayerReference.from_catalog_layer(7, output_crs=WEB_MERCATOR)
    with pytest.raises(ValueError, match=r"Run it as gp\.chain"):
        run(server, lambda gp: gp.buffer(layer, 10))
    assert server.sent == []


# Geometry processes


def test_a_geometry_process_gets_the_geometry_of_its_layer(run: Run) -> None:
    server = GpServer(answers={"geometry.buffer": layer_output({"value": in_crs(3857, POINT)})})
    layer = LayerReference.from_geojson(FEATURES, crs=WEB_MERCATOR)
    run(server, lambda gp: gp.execute("geometry.buffer", layer, parameters={"distance": 5}))
    process, inputs = server.sent[0]
    assert process == "geometry.buffer" and inputs["srid"] == "3857" and inputs["distance"] == "5"
    assert base64.b64decode(inputs["wkb"])[1:5] == b"\x01\x00\x00\x00"


def test_several_features_do_not_fit_a_process_for_one_geometry(run: Run) -> None:
    layer = LayerReference.from_geojson({**FEATURES, "features": [POINT, POINT]})
    with pytest.raises(ValueError, match=r"works on one geometry, but the layer has 2.*execute_dataframe"):
        run(GpServer(), lambda gp: gp.execute("geometry.buffer", layer, parameters={"distance": 5}))


def test_a_stored_artifact_does_not_fit_a_geometry_process(run: Run) -> None:
    layer = LayerReference.from_artifact(STREAM)
    with pytest.raises(ValueError, match="needs inline features"):
        run(GpServer(), lambda gp: gp.execute("geometry.buffer", layer, parameters={"distance": 5}))


def test_a_geodataframe_goes_through_a_geometry_process_row_by_row(run: Run) -> None:
    geopandas = pytest.importorskip("geopandas")
    from shapely.geometry import Point

    frame = geopandas.GeoDataFrame(
        {"name": ["a", "b", "c"]}, geometry=[Point(1, 2), None, Point(3, 4)], index=[10, 20, 30], crs="EPSG:32604"
    )
    server = GpServer(answers={"geometry.centroid": layer_output({"value": POINT})})
    result = run(server, lambda gp: gp.execute_dataframe("geometry.centroid", frame))
    assert [(process, inputs["srid"]) for process, inputs in server.sent] == [("geometry.centroid", "32604")] * 2
    assert list(result.index) == [10, 20, 30] and list(result["name"]) == ["a", "b", "c"]
    assert result.geometry.isna().tolist() == [False, True, False]
    assert result.crs == frame.crs


@pytest.mark.parametrize(
    "case",
    [
        ("geometry.project", {"toSrid": 3857}, POINT),
        ("transform.reproject", {"fromSrid": 4326, "toSrid": 3857}, in_crs(3857)),
    ],
)
def test_a_geodataframe_comes_back_in_the_requested_crs(run: Run, case: tuple[str, dict[str, Any], Any]) -> None:
    geopandas = pytest.importorskip("geopandas")
    from shapely.geometry import Point

    process, parameters, answer = case
    frame = geopandas.GeoDataFrame({"name": ["a"]}, geometry=[Point(-157.8, 21.3)], crs="EPSG:4326")
    server = GpServer(answers={process: layer_output({"value": answer})})
    result = run(server, lambda gp: gp.execute_dataframe(process, frame, parameters=parameters))
    assert result.crs.to_epsg() == 3857
    assert (result.geometry.iloc[0].x, result.geometry.iloc[0].y) == (1.0, 2.0)


# Parameters


def test_parameters_are_written_as_the_server_reads_them(run: Run) -> None:
    server = GpServer()
    parameters = {
        "distance": 5,
        "dissolve": True,
        "groupByFields": ["zone", "county"],
        "unit": None,
    }
    layer = LayerReference.from_catalog_layer(3)
    run(server, lambda gp: gp.execute("analytics.buffer-aggregate", layer, parameters=parameters))
    assert server.sent[0][1] == {
        "layerId": "3",
        "distance": "5",
        "dissolve": "true",
        "groupByFields": "zone,county",
    }


def test_statistic_definitions_stay_objects(run: Run) -> None:
    server = GpServer()
    definitions = [{"statisticType": "sum", "onStatisticField": "acres", "outStatisticFieldName": "total"}]
    layer = LayerReference.from_catalog_layer(3)
    parameters = {"joinLayerId": 4, "outStatistics": definitions}
    run(server, lambda gp: gp.execute("analytics.spatial-join", layer, parameters=parameters))
    assert server.sent[0][1]["outStatistics"] == definitions
