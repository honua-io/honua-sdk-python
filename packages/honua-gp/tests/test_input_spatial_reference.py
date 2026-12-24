"""Features that a tool sends by value name their spatial reference, which the server otherwise takes as lon/lat."""

from __future__ import annotations

import base64
import json
from collections.abc import Callable
from typing import Any

import pytest
from _promoted_fakes import ROADS_URI, SAMPLE_LAYERS, STUDY_URI, fc_result, setup_session

import honua_gp

TOOLS: dict[str, tuple[Callable[[], Any], tuple[str, ...]]] = {
    "clip": (lambda: honua_gp.analysis.Clip(ROADS_URI, STUDY_URI, "out"), ("input", "clip")),
    "intersect": (lambda: honua_gp.analysis.Intersect([ROADS_URI, STUDY_URI], "out"), ("input", "overlay")),
    "union": (lambda: honua_gp.analysis.Union([ROADS_URI, STUDY_URI], "out"), ("input", "overlay")),
    "erase": (lambda: honua_gp.analysis.Erase(ROADS_URI, STUDY_URI, "out"), ("input", "erase")),
    "near": (lambda: honua_gp.analysis.Near(ROADS_URI, STUDY_URI), ("input", "near")),
    "merge": (lambda: honua_gp.management.Merge([ROADS_URI, STUDY_URI], "out"), ("input", "merge")),
    "append": (lambda: honua_gp.management.Append(ROADS_URI, STUDY_URI, "NO_TEST"), ("input", "append")),
    "calculate": (lambda: honua_gp.management.CalculateField(ROADS_URI, "twice", "!count! * 2"), ("input",)),
}


def _srid(collection: dict[str, Any]) -> int | None:
    return collection.get("honua:spatialReference", {}).get("srid")


@pytest.mark.parametrize("tool", TOOLS)
def test_every_input_layer_is_labelled(tool: str) -> None:
    _, processes = setup_session(SAMPLE_LAYERS, layer_srids={0: 26910, 1: 26910})
    call, inputs = TOOLS[tool]
    call()
    sent = processes.calls[0][1]["inputs"]
    assert {name: _srid(sent[name]) for name in inputs} == dict.fromkeys(inputs, 26910)


def test_a_result_keeps_the_label_the_server_gave_it() -> None:
    projected = fc_result([{"type": "Feature", "geometry": {"type": "Point", "coordinates": [5, 6]}, "properties": {}}])
    projected["outputFeatureLayer"]["value"]["honua:spatialReference"] = {
        "schemaVersion": "honua.feature-crs/v1", "state": "known", "srid": 3857,
    }
    _, processes = setup_session(SAMPLE_LAYERS, projected, layer_srids={0: 26910, 1: 3857})
    honua_gp.management.Project(ROADS_URI, "roads_3857", 3857)
    honua_gp.analysis.Clip("roads_3857", STUDY_URI, "clipped")
    assert _srid(processes.calls[1][1]["inputs"]["input"]) == 3857


def test_raster_zones_keep_the_coordinate_system_they_name() -> None:
    raster = honua_gp.RasterReference.from_layer_id("elevation")
    zones = {
        "type": "FeatureCollection", "features": [],
        "crs": {"type": "name", "properties": {"name": "EPSG:26910"}},
    }
    _, processes = setup_session(SAMPLE_LAYERS, {"outputTable": {"kind": "Table", "value": []}})
    honua_gp.sa.ZonalStatisticsAsTable(raster, zones)
    sent = processes.calls[0][1]["inputs"]["plan"]["steps"][0]["inputs"]["zones"]
    assert _srid(json.loads(base64.b64decode(sent))) == 26910


def test_a_projected_result_without_a_label_is_in_the_requested_system() -> None:
    point = {"type": "Feature", "geometry": {"type": "Point", "coordinates": [1, 2]}, "properties": {}}
    setup_session(SAMPLE_LAYERS, fc_result([point]))
    honua_gp.management.Project(ROADS_URI, "projected", 3857)
    alias = honua_gp.get_session().get_layer("projected")
    assert alias is not None and alias.output is not None
    assert alias.output.srid == 3857
