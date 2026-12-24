"""Join filters the server can read, and answers that name their coordinate system or say why there is none."""

from __future__ import annotations

from typing import Any

import pytest

from _gp_server import FEATURES, UTM_4N, GpServer, Run, in_crs, layer_output, runner
from honua_sdk import HonuaError
from honua_sdk.geoprocessing import (
    ClusterOptions,
    GeoprocessingJob,
    GeoprocessingTimeoutError,
    LayerReference,
    SpatialJoinOptions,
    StorageLayerId,
)

ROADS = LayerReference.from_catalog_layer(StorageLayerId(7))


@pytest.fixture(params=["sync", "async"])
def run(request: pytest.FixtureRequest) -> Run:
    return runner(request.param)


@pytest.mark.parametrize("join_where", ["(acres > 5", "acres > 5)", "acres > 5) AND (acres < 9", "name = 'Hill"])
def test_a_join_filter_with_an_unpaired_bracket_or_quotation_mark_is_refused(run: Run, join_where: str) -> None:
    server = GpServer()
    with pytest.raises(ValueError, match="without its pair"):
        run(server, lambda gp: gp.spatial_join(StorageLayerId(1), StorageLayerId(2), SpatialJoinOptions(join_where=join_where)))
    assert server.sent == []


@pytest.mark.parametrize(
    ("join_where", "sent"),
    [
        ("(acres > 5)", "acres > 5"),
        ("((acres > 5 AND kind IN ('a', 'b')))", "acres > 5 AND kind IN ('a', 'b')"),
        ("kind IN ('a', 'b')", "kind IN ('a', 'b')"),
        ("name = 'Hill (north'", "name = 'Hill (north'"),
        ('"OR" = 1', '"OR" = 1'),
        ("(acres > 5) AND (kind = 'park')", "acres > 5 AND kind = 'park'"),
        ("acres > 5 AND(kind = 'a (AND')", "acres > 5 AND kind = 'a (AND'"),
        ("NOT (acres > 5 AND acres < 9)", "NOT (acres > 5 AND acres < 9)"),
        ("UPPER(kind) IN (('A'), ('B'))", "UPPER(kind) IN (('A'), ('B'))"),
    ],
)
def test_a_join_filter_is_sent_without_the_brackets_around_it(run: Run, join_where: str, sent: str) -> None:
    server = GpServer()
    run(server, lambda gp: gp.spatial_join(StorageLayerId(1), StorageLayerId(2), SpatialJoinOptions(join_where=join_where)))
    assert server.sent[0][1]["joinWhere"] == sent


@pytest.mark.parametrize("join_where", ["(kind = 'park' OR kind = 'lake')", "kind = 'park'OR kind = 'lake'"])
def test_a_join_filter_with_or_is_refused_wherever_the_or_is(run: Run, join_where: str) -> None:
    server = GpServer()
    with pytest.raises(ValueError, match="joined by AND only"):
        run(server, lambda gp: gp.spatial_join(StorageLayerId(1), StorageLayerId(2), SpatialJoinOptions(join_where=join_where)))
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


@pytest.mark.parametrize(
    "call",
    [
        lambda gp: gp.execute("generalization.simplify-layer", ROADS, parameters={"tolerance": 1}),
        lambda gp: gp.buffer(StorageLayerId(7), 5),
        lambda gp: gp.spatial_join(StorageLayerId(7), StorageLayerId(8)),
        lambda gp: gp.chain(StorageLayerId(7)).buffer(5).run(),
    ],
    ids=["execute", "buffer", "join", "chain"],
)
def test_the_answer_of_a_catalog_layer_without_a_label_is_refused(run: Run, call: Any) -> None:
    unlabelled = layer_output({"value": FEATURES})
    processes = ("generalization.simplify-layer", "analytics.buffer-aggregate", "analytics.spatial-join")
    with pytest.raises(HonuaError, match="did not say which coordinate system"):
        run(GpServer(answers=dict.fromkeys(processes, unlabelled)), call)


def test_rows_of_a_catalog_layer_without_geometry_need_no_label(run: Run) -> None:
    rows = {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {"n": 1}, "geometry": None}]}
    server = GpServer(answers={"generalization.dissolve": layer_output({"value": rows})})

    assert run(server, lambda gp: gp.dissolve(StorageLayerId(7))) == layer_output({"value": rows})


# The number of a layer in its service


@pytest.mark.parametrize(
    "call",
    [
        lambda gp: gp.buffer(0, 5),
        lambda gp: gp.chain(0),
        lambda gp: gp.cluster(0, ClusterOptions(algorithm="dbscan", eps=1, min_points=2)),
        lambda gp: gp.spatial_join(StorageLayerId(7), 0),
        lambda gp: LayerReference.from_catalog_layer(0),
        lambda gp: LayerReference(kind="catalogLayer", storage_layer_id=0),
    ],
    ids=["buffer", "chain", "cluster", "join layer", "reference", "constructor"],
)
def test_a_plain_number_does_not_name_a_catalog_layer(run: Run, call: Any) -> None:
    server = GpServer()
    with pytest.raises(TypeError, match="storage ID.*its service.*StorageLayerId"):
        run(server, call)
    assert server.sent == []


@pytest.mark.parametrize("value", [-1, True, "7", 1.0, None])
def test_a_storage_layer_id_is_a_non_negative_integer(value: Any) -> None:
    with pytest.raises(ValueError, match="non-negative integer"):
        StorageLayerId(value)


# A job the server does not start


def test_a_wait_that_ends_says_whether_the_server_started_the_job() -> None:
    queued, running = (
        str(GeoprocessingTimeoutError(GeoprocessingJob(job_id="job-1", status=status, message="Phase 1")))
        for status in ("accepted", "running")
    )
    assert "'accepted', Phase 1" in queued and "did not start it" in queued
    assert "'running', Phase 1" in running and "did not start it" not in running
