"""A layer's filter and its selection are separate, and every read and edit stays inside both."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from _layer_server import LAYER_URI, LayerServer, connect, mark_rows, read_ids

import honua_gp
from honua_gp.management import GetCount, MakeFeatureLayer, SelectLayerByAttribute, SelectLayerByLocation

_PIPES = "kind = 'pipe'"
_PIPE_IDS = {1, 2, 3, 4}
_PROCESS_CONTRACT = Path(__file__).resolve().parents[3] / "conformance" / "process-contract.json"


@pytest.fixture
def server() -> LayerServer:
    rows = [(oid, "pipe" if oid in _PIPE_IDS else "valve", "open" if oid % 2 else "closed") for oid in range(1, 9)]
    server = LayerServer(rows)
    connect(server)
    return server


def _assert_layer_is(server: LayerServer, layer: str, expected: set[int]) -> None:
    assert GetCount(layer) == len(expected)
    assert set(read_ids(layer)) == expected
    mark = f"seen {layer} {sorted(expected)}"
    mark_rows(layer, mark)
    assert server.ids(f"state = '{mark}'") == expected


def test_every_count_and_edit_stays_inside_the_layer_filter(server: LayerServer) -> None:
    MakeFeatureLayer(LAYER_URI, "pipes", _PIPES)

    assert SelectLayerByAttribute("pipes", "NEW_SELECTION", "OBJECTID > 2").count == 2
    _assert_layer_is(server, "pipes", {3, 4})

    cleared = SelectLayerByAttribute("pipes", "CLEAR_SELECTION")
    assert (cleared.count, cleared.object_ids) == (4, None)
    _assert_layer_is(server, "pipes", _PIPE_IDS)

    MakeFeatureLayer("pipes", "late_pipes", "OBJECTID > 3")
    _assert_layer_is(server, "late_pipes", {4})


@pytest.mark.parametrize(
    ("selection_type", "expected"),
    [
        ("NEW_SELECTION", ({3, 4}, {3, 4})),
        ("ADD_TO_SELECTION", ({3, 4}, {2, 3, 4})),
        ("REMOVE_FROM_SELECTION", (set(), {2})),
        ("SUBSET_SELECTION", ({3, 4}, {3})),
    ],
)
def test_selection_types_are_set_operations(
    server: LayerServer, selection_type: str, expected: tuple[set[int], set[int]]
) -> None:
    without_selection, with_selection = expected
    MakeFeatureLayer(LAYER_URI, "fresh", _PIPES)
    assert SelectLayerByAttribute("fresh", selection_type, "OBJECTID > 2").object_ids == tuple(without_selection)
    _assert_layer_is(server, "fresh", without_selection)

    MakeFeatureLayer(LAYER_URI, "selected", _PIPES)
    SelectLayerByAttribute("selected", "NEW_SELECTION", "OBJECTID IN (2, 3)")
    assert SelectLayerByAttribute("selected", selection_type, "OBJECTID > 2").object_ids == tuple(with_selection)
    _assert_layer_is(server, "selected", with_selection)


def test_selecting_by_location_stays_inside_the_layer_filter(server: LayerServer) -> None:
    MakeFeatureLayer(LAYER_URI, "pipes", _PIPES)
    valve = {"type": "Point", "coordinates": [6, 0]}
    pipe = {"type": "Point", "coordinates": [2, 0]}

    assert SelectLayerByLocation("pipes", "INTERSECT", valve).object_ids == ()
    _assert_layer_is(server, "pipes", set())
    assert SelectLayerByLocation("pipes", "INTERSECT", pipe, invert_spatial_relationship=True).object_ids == (1, 3, 4)
    _assert_layer_is(server, "pipes", {1, 3, 4})


def test_selecting_without_a_filter_selects_the_whole_layer(server: LayerServer) -> None:
    MakeFeatureLayer(LAYER_URI, "pipes", _PIPES)

    assert SelectLayerByAttribute("pipes").object_ids == (1, 2, 3, 4)
    with pytest.raises(honua_gp.HonuaGpConfigurationError, match="needs a where_clause"):
        SelectLayerByAttribute("pipes", "NEW_SELECTION", invert_where_clause=True)


def test_a_layer_made_from_a_selection_keeps_those_features(server: LayerServer) -> None:
    MakeFeatureLayer(LAYER_URI, "pipes", _PIPES)
    SelectLayerByAttribute("pipes", "NEW_SELECTION", "OBJECTID > 2")
    MakeFeatureLayer("pipes", "picked", workspace="honua://services/other")
    SelectLayerByAttribute("pipes", "CLEAR_SELECTION")

    SelectLayerByAttribute("picked", "NEW_SELECTION", "OBJECTID < 4")
    _assert_layer_is(server, "picked", {3})
    SelectLayerByAttribute("picked", "CLEAR_SELECTION")
    _assert_layer_is(server, "picked", {3, 4})
    _assert_layer_is(server, "pipes", _PIPE_IDS)


def test_a_cursor_filter_narrows_the_selection(server: LayerServer) -> None:
    MakeFeatureLayer(LAYER_URI, "pipes", _PIPES)
    SelectLayerByAttribute("pipes", "NEW_SELECTION", "OBJECTID > 1")

    assert read_ids("pipes", where_clause="OBJECTID <> 3", sql_clause=(None, "ORDER BY OBJECTID DESC")) == [4, 2]


def test_tools_receive_the_filter_and_the_selection_in_the_inputs_the_server_declares(server: LayerServer) -> None:
    submitted: list[tuple[str, dict[str, Any]]] = []
    empty = {"outputFeatureLayer": {"value": {"type": "FeatureCollection", "featureCount": 0, "features": []}}}

    class _Processes:
        def execute(self, process_id: str, payload: dict[str, Any]) -> dict[str, Any]:
            submitted.append((process_id, payload["inputs"]))
            return {"jobID": "job-1", "status": "successful"}

        def job(self, _job_id: str) -> dict[str, Any]:
            return {"jobID": "job-1", "status": "successful"}

        def job_results(self, _job_id: str) -> dict[str, Any]:
            return empty

    honua_gp.configure(processes_client=_Processes())
    MakeFeatureLayer(LAYER_URI, "pipes", _PIPES)
    SelectLayerByAttribute("pipes", "NEW_SELECTION", "OBJECTID > 2")

    honua_gp.analysis.Buffer("pipes", "buffered", "5 Meters", where_clause="OBJECTID <> 3")
    honua_gp.management.Dissolve("pipes", "dissolved")
    honua_gp.analysis.SpatialJoin("pipes", LAYER_URI, "joined")
    honua_gp.management.Merge(["pipes", LAYER_URI], "merged")

    layer_processes = submitted[:3]
    assert [process for process, _ in layer_processes] == [
        "analytics.buffer-aggregate", "generalization.dissolve", "analytics.spatial-join",
    ]
    contract = json.loads(_PROCESS_CONTRACT.read_text(encoding="utf-8"))
    for process, _ in layer_processes:
        assert {"where", "objectIds"} <= contract[process]["inputs"].keys()
    assert [(inputs.get("where"), inputs.get("objectIds")) for _, inputs in layer_processes] == [
        (f"({_PIPES}) AND (OBJECTID <> 3)", "3,4"), (_PIPES, "3,4"), (_PIPES, "3,4"),
    ]
    merged = [feature["properties"]["OBJECTID"] for feature in submitted[3][1]["input"]["features"]]
    assert merged == [3, 4]


_LAYER_TOOLS = [
    pytest.param(lambda: honua_gp.analysis.Buffer("pipes", "out", "5 Meters"), id="buffer"),
    pytest.param(lambda: honua_gp.management.Dissolve("pipes", "out"), id="dissolve"),
    pytest.param(lambda: honua_gp.analysis.SpatialJoin("pipes", LAYER_URI, "out"), id="spatial-join"),
]


@pytest.mark.parametrize("call", _LAYER_TOOLS)
def test_an_empty_selection_never_runs_on_every_feature(server: LayerServer, call: Any) -> None:
    processes = Mock()
    honua_gp.configure(processes_client=processes)
    MakeFeatureLayer(LAYER_URI, "pipes", _PIPES)
    SelectLayerByAttribute("pipes", "NEW_SELECTION", "OBJECTID > 99")

    with pytest.raises(honua_gp.HonuaGpConfigurationError, match="no selected features"):
        call()

    processes.execute.assert_not_called()


@pytest.mark.parametrize(
    "call",
    [
        pytest.param(lambda: honua_gp.analysis.SpatialJoin(LAYER_URI, "picked", "out"), id="join-features"),
        pytest.param(lambda: honua_gp.management.Project("picked", "out", 3857), id="project"),
    ],
)
def test_a_selection_a_process_cannot_apply_is_refused(server: LayerServer, call: Any) -> None:
    MakeFeatureLayer(LAYER_URI, "picked")
    SelectLayerByAttribute("picked", "REMOVE_FROM_SELECTION", "OBJECTID > 2")

    with pytest.raises(honua_gp.HonuaGpConfigurationError, match="has a selection"):
        call()


def test_a_failed_selection_leaves_the_previous_one(server: LayerServer) -> None:
    MakeFeatureLayer(LAYER_URI, "pipes", _PIPES)
    SelectLayerByAttribute("pipes", "NEW_SELECTION", "OBJECTID > 2")

    with pytest.raises(honua_gp.ExecuteError):
        SelectLayerByAttribute("pipes", "NEW_SELECTION", "OBJECTID > " + "1" * 4000)

    assert set(read_ids("pipes")) == {3, 4}
