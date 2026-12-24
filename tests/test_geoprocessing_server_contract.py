"""What the geoprocessing clients send to a server that refuses what the pinned server refuses."""

from __future__ import annotations

import base64
from collections.abc import Callable
from typing import Any

import pytest

from _gp_server import FEATURES, POINT, STREAM, UTM_4N, WEB_MERCATOR, GpServer, Run, in_crs, layer_output, runner, srid_of
from honua_sdk.geoprocessing import (
    GeoprocessingJob,
    GeoprocessingJobError,
    GeoprocessingTimeoutError,
    LayerReference,
    LayerSelection,
    SpatialJoinOptions,
    WaitOptions,
)
from scripts.process_contract import ProcessRejectedError, check_execution


ROADS = LayerReference.from_catalog_layer(7)
_NO_FEATURES = LayerReference.from_geojson({"type": "FeatureCollection", "features": []}, crs=WEB_MERCATOR)


class _Array:
    """Stands for a NumPy array."""

    def __init__(self, items: list[Any]) -> None:
        self._items = items

    def tolist(self) -> list[Any]:
        return self._items


@pytest.fixture(params=["sync", "async"])
def run(request: pytest.FixtureRequest) -> Run:
    return runner(request.param)


# The filter of a join layer


@pytest.mark.parametrize(
    "case",
    [
        ("kind = 'park'", None, "kind = 'park'"),
        ("kind = 'park'", "acres > 5", "kind = 'park' AND acres > 5"),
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
        ("geometry.project", {"toSrid": WEB_MERCATOR}, POINT),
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


def test_a_spatial_join_refuses_a_join_filter_with_or(run: Run) -> None:
    server = GpServer()
    parks = LayerReference.from_catalog_layer(2, selection=LayerSelection(where="kind = 'park' OR kind = 'lake'"))
    with pytest.raises(ValueError, match="joined by AND only"):
        run(server, lambda gp: gp.spatial_join(1, parks, SpatialJoinOptions(join_where="acres > 5")))
    assert server.sent == []


def test_a_geodataframe_in_crs84_is_longitude_and_latitude(run: Run) -> None:
    geopandas = pytest.importorskip("geopandas")
    from shapely.geometry import Point

    frame = geopandas.GeoDataFrame(geometry=[Point(-157.8, 21.3)], crs="OGC:CRS84")
    server = GpServer(answers={"geometry.centroid": layer_output({"value": POINT})})
    result = run(server, lambda gp: gp.execute_dataframe("geometry.centroid", frame))
    run(server, lambda gp: gp.execute_dataframe("overlay.clip", frame, parameters={"clip": FEATURES}))
    assert server.sent[0][1]["srid"] == "4326" and srid_of(server.sent[1][1]["input"]) == 4326
    assert result.crs == frame.crs


def test_a_geodataframe_needs_a_crs_with_an_epsg_code(run: Run) -> None:
    geopandas = pytest.importorskip("geopandas")
    from shapely.geometry import Point

    albers = "+proj=aea +lat_1=20 +lat_2=23 +lat_0=3 +lon_0=-157 +x_0=0 +y_0=0 +datum=WGS84 +units=m"
    frame = geopandas.GeoDataFrame(geometry=[Point(1, 2)], crs=albers)
    server = GpServer()
    with pytest.raises(ValueError, match=r"no EPSG code.*to_crs"):
        run(server, lambda gp: gp.execute_dataframe("geometry.simplify", frame, parameters={"tolerance": 10}))
    assert server.sent == []


def test_a_geodataframe_without_a_crs_is_refused(run: Run) -> None:
    geopandas = pytest.importorskip("geopandas")
    from shapely.geometry import Point

    server = GpServer()
    with pytest.raises(ValueError, match="does not say which coordinate system"):
        run(server, lambda gp: gp.execute_dataframe("geometry.centroid", geopandas.GeoDataFrame(geometry=[Point(1, 2)])))
    assert server.sent == []


@pytest.mark.parametrize("rows", ["none", "empty-answer"])
def test_a_geodataframe_without_result_geometries_has_the_requested_crs(run: Run, rows: str) -> None:
    geopandas = pytest.importorskip("geopandas")
    from shapely.geometry import Point

    points = [Point(-157.8, 21.3)] if rows == "empty-answer" else []
    frame = geopandas.GeoDataFrame({"name": ["a"] * len(points)}, geometry=points, crs="EPSG:4326")
    empty = {"type": "FeatureCollection", "features": []}
    server = GpServer(answers={"geometry.project": layer_output({"value": empty})})
    result = run(server, lambda gp: gp.execute_dataframe("geometry.project", frame, parameters={"toSrid": 3857}))
    assert result.crs.to_epsg() == 3857
    assert result.geometry.isna().tolist() == [True] * len(points)


def test_an_empty_answer_of_a_layer_process_keeps_the_crs_of_the_frame(run: Run) -> None:
    geopandas = pytest.importorskip("geopandas")
    from shapely.geometry import Point

    frame = geopandas.GeoDataFrame(geometry=[Point(1, 2)], crs="EPSG:3857")
    unknown = {"schemaVersion": "honua.feature-crs/v1", "state": "unknown"}
    empty = {"type": "FeatureCollection", "features": [], "honua:spatialReference": unknown}
    server = GpServer(answers={"overlay.clip": layer_output({"value": empty})})
    result = run(server, lambda gp: gp.execute_dataframe("overlay.clip", frame, parameters={"clip": in_crs(3857)}))
    assert len(result) == 0 and result.crs.to_epsg() == 3857


@pytest.mark.parametrize(("timeout", "requests"), [(60.0, 2), (5.0, 1), (None, 2)])
def test_a_long_row_becomes_a_job_that_the_timeout_applies_to(run: Run, timeout: float | None, requests: int) -> None:
    geopandas = pytest.importorskip("geopandas")
    from shapely.geometry import Point

    frame = geopandas.GeoDataFrame(geometry=[Point(1, 2)], crs="EPSG:32604")
    server = GpServer(answers={"geometry.centroid": layer_output({"value": POINT})}, is_slow=True)
    result = run(server, lambda gp: gp.execute_dataframe("geometry.centroid", frame, timeout=timeout))
    assert result.geometry.iloc[0].equals(Point(1, 2))
    assert len(server.sent) == requests


def test_a_failing_row_raises_the_error_of_its_job(run: Run) -> None:
    geopandas = pytest.importorskip("geopandas")
    from shapely.geometry import Point

    frame = geopandas.GeoDataFrame(geometry=[Point(1, 2)], crs="EPSG:32604")
    server = GpServer(failing="geometry.centroid")
    with pytest.raises(GeoprocessingJobError, match=r"Bad ring\."):
        run(server, lambda gp: gp.execute_dataframe("geometry.centroid", frame))


def test_features_in_an_unknown_crs_do_not_fit_a_geometry_process(run: Run) -> None:
    unknown = {**FEATURES, "honua:spatialReference": {"schemaVersion": "honua.feature-crs/v1", "state": "unknown"}}
    server = GpServer()
    with pytest.raises(ValueError, match="coordinate system is unknown"):
        run(server, lambda gp: gp.execute("geometry.centroid", LayerReference.from_geojson(unknown)))
    assert server.sent == []


# Parameters


def test_group_keys_are_sent_as_a_json_list(run: Run) -> None:
    server = GpServer()
    pair = LayerReference.from_geojson({"type": "FeatureCollection", "features": [POINT, POINT]})
    run(server, lambda gp: gp.execute("geometry.dissolve", pair, parameters={"groupKeys": ["x", "y"]}))
    assert server.sent[0][1]["groupKeys"] == ["x", "y"]


def test_group_keys_for_a_feature_without_a_geometry_are_refused(run: Run) -> None:
    bare = {**POINT, "geometry": None}
    pair = LayerReference.from_geojson({"type": "FeatureCollection", "features": [POINT, bare]})
    with pytest.raises(ValueError, match="2 keys for 1 geometries"):
        run(GpServer(), lambda gp: gp.execute("geometry.dissolve", pair, parameters={"groupKeys": ["x", "y"]}))


@pytest.mark.parametrize(
    ("process", "inputs"),
    [
        ("geometry.buffer", {"wkb": "AQ==", "srid": "4326", "distance": "NaN"}),
        ("geometry.buffer", {"wkb": "AQ==", "srid": "4326", "distance": -1}),
        ("geometry.dissolve", {"wkbs": ["AQ=="], "srid": "4326", "groupKeys": "x,y"}),
        ("honua-geoprocessing", {"plan": {"steps": [{"processId": "surface.slope", "inputs": {"layerId": "1"}}]}}),
    ],
    ids=["not-a-number", "negative-distance", "group-keys-text", "plan-without-id"],
)
def test_the_offline_contract_refuses_what_the_server_refuses(process: str, inputs: dict[str, Any]) -> None:
    with pytest.raises(ProcessRejectedError):
        check_execution(process, inputs)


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


@pytest.mark.parametrize(
    ("value", "sent"),
    [([True, False], "true,false"), ({"zone"}, "zone"), ([WEB_MERCATOR], "3857"), (_Array(["a", "b"]), "a,b")],
    ids=["booleans", "set", "crs", "array"],
)
def test_every_kind_of_list_is_written_as_text(run: Run, value: Any, sent: str) -> None:
    server = GpServer()
    parameters = {"distance": 5, "groupByFields": value}
    layer = LayerReference.from_catalog_layer(3)
    run(server, lambda gp: gp.execute("analytics.buffer-aggregate", layer, parameters=parameters))
    assert server.sent[0][1]["groupByFields"] == sent


@pytest.mark.parametrize("value", [[], (), set(), _Array([])], ids=["list", "tuple", "set", "array"])
def test_an_empty_list_does_not_become_a_missing_filter(run: Run, value: Any) -> None:
    server = GpServer()
    layer = LayerReference.from_catalog_layer(3)
    with pytest.raises(ValueError, match="objectIds is empty"):
        run(server, lambda gp: gp.execute("generalization.simplify-layer", layer, parameters={"objectIds": value}))
    assert server.sent == []


def test_a_list_of_statistics_is_written_as_the_server_splits_it(run: Run) -> None:
    server = GpServer()
    parameters = {"statistics": ["population:sum", "area:mean"]}
    run(server, lambda gp: gp.execute("statistics.summarize", _NO_FEATURES, parameters=parameters))
    assert server.sent[0][1]["statistics"] == "population:sum;area:mean"


def test_a_list_of_field_pairs_is_written_as_the_server_splits_it(run: Run) -> None:
    server = GpServer()
    parameters = {"append": _NO_FEATURES, "fieldMap": ["c:a", "d:b"]}
    run(server, lambda gp: gp.execute("data-management.append", _NO_FEATURES, parameters=parameters))
    assert server.sent[0][1]["fieldMap"] == "c:a;d:b"


@pytest.mark.parametrize("value", [{"a": 1}, [["a", "b"]], [{"a": 1}]], ids=["object", "lists", "objects"])
def test_an_object_for_a_text_parameter_is_refused(run: Run, value: Any) -> None:
    server = GpServer()
    with pytest.raises(ValueError, match="caseFields takes text"):
        run(server, lambda gp: gp.execute("statistics.summarize", _NO_FEATURES, parameters={"caseFields": value}))
    assert server.sent == []


def test_a_list_with_a_missing_item_is_refused(run: Run) -> None:
    parameters = {"distance": 5, "groupByFields": ["zone", None]}
    layer = LayerReference.from_catalog_layer(3)
    with pytest.raises(ValueError, match="groupByFields has an item that is None"):
        run(GpServer(), lambda gp: gp.execute("analytics.buffer-aggregate", layer, parameters=parameters))


def test_a_parameter_does_not_replace_the_selection_of_the_layer(run: Run) -> None:
    server = GpServer()
    layer = LayerReference.from_catalog_layer(3, selection=LayerSelection(where="zone = 1"))
    parameters = {"distance": 5, "where": "objectid > 0"}
    with pytest.raises(ValueError, match="the layer and the parameters set where"):
        run(server, lambda gp: gp.execute("analytics.buffer-aggregate", layer, parameters=parameters))
    assert server.sent == []


def test_statistic_definitions_stay_objects(run: Run) -> None:
    server = GpServer()
    definitions = [{"statisticType": "sum", "onStatisticField": "acres", "outStatisticFieldName": "total"}]
    layer = LayerReference.from_catalog_layer(3)
    parameters = {"joinLayerId": 4, "outStatistics": definitions}
    run(server, lambda gp: gp.execute("analytics.spatial-join", layer, parameters=parameters))
    assert server.sent[0][1]["outStatistics"] == definitions


@pytest.mark.parametrize("join_where", ["(acres > 5", "acres > 5)", "acres > 5) AND (acres < 9", "name = 'Hill"])
def test_a_join_filter_with_an_unpaired_bracket_or_quotation_mark_is_refused(run: Run, join_where: str) -> None:
    server = GpServer()
    with pytest.raises(ValueError, match="without its pair"):
        run(server, lambda gp: gp.spatial_join(1, 2, SpatialJoinOptions(join_where=join_where)))
    assert server.sent == []


@pytest.mark.parametrize(
    ("join_where", "sent"),
    [
        ("(acres > 5)", "acres > 5"),
        ("((acres > 5 AND kind IN ('a', 'b')))", "acres > 5 AND kind IN ('a', 'b')"),
        ("kind IN ('a', 'b')", "kind IN ('a', 'b')"),
        ("name = 'Hill (north'", "name = 'Hill (north'"),
        ('"OR" = 1', '"OR" = 1'),
    ],
)
def test_a_join_filter_is_sent_without_the_brackets_around_it(run: Run, join_where: str, sent: str) -> None:
    server = GpServer()
    run(server, lambda gp: gp.spatial_join(1, 2, SpatialJoinOptions(join_where=join_where)))
    assert server.sent[0][1]["joinWhere"] == sent


@pytest.mark.parametrize("join_where", ["(kind = 'park' OR kind = 'lake')", "kind = 'park'OR kind = 'lake'"])
def test_a_join_filter_with_or_is_refused_wherever_the_or_is(run: Run, join_where: str) -> None:
    server = GpServer()
    with pytest.raises(ValueError, match="joined by AND only"):
        run(server, lambda gp: gp.spatial_join(1, 2, SpatialJoinOptions(join_where=join_where)))
    assert server.sent == []


# The coordinate system of an answer without a label


@pytest.mark.parametrize(
    "case",
    [
        ("transform.clip", LayerReference.from_geojson(FEATURES, crs=UTM_4N), {"bbox": "0,0,5,5"}, 32604),
        ("conversion.feature-project", ROADS, {"targetSrid": 3857}, 3857),
        (
            "transform.reproject",
            LayerReference.from_geojson(FEATURES, crs=UTM_4N),
            {"fromSrid": 32604, "toSrid": 3857},
            3857,
        ),
    ],
)
def test_an_answer_without_a_label_is_named_by_the_request(
    run: Run, case: tuple[str, LayerReference, dict[str, Any], int]
) -> None:
    process, layer, parameters, srid = case
    server = GpServer(answers={process: layer_output({"value": FEATURES})})
    result = run(server, lambda gp: gp.execute(process, layer, parameters=parameters))
    assert result["outputFeatureLayer"]["value"]["honua:spatialReference"]["srid"] == srid


def test_an_answer_that_names_its_system_keeps_it(run: Run) -> None:
    server = GpServer(answers={"conversion.feature-project": layer_output({"value": in_crs(2263)})})
    result = run(server, lambda gp: gp.execute("conversion.feature-project", ROADS, parameters={"targetSrid": 3857}))
    assert result["outputFeatureLayer"]["value"]["honua:spatialReference"]["srid"] == 2263


# A job the server does not start


def test_a_wait_that_ends_says_whether_the_server_started_the_job() -> None:
    queued, running = (
        str(GeoprocessingTimeoutError(GeoprocessingJob(job_id="job-1", status=status, message="Phase 1")))
        for status in ("accepted", "running")
    )
    assert "'accepted', Phase 1" in queued and "did not start it" in queued
    assert "'running', Phase 1" in running and "did not start it" not in running
