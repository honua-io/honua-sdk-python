"""A selection of any size is read by object id, never by a long filter."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from unittest.mock import Mock

import pytest
from _layer_server import LAYER_URI, LayerServer, connect, mark_rows, read_ids

import honua_gp
from honua_gp.management import GetCount, MakeFeatureLayer, SelectLayerByAttribute, SelectLayerByLocation

_SELECTED = 5000
_WHERE_LIMIT = 4000


@pytest.fixture
def server() -> LayerServer:
    server = LayerServer([(oid, "pipe", "open") for oid in range(1, _SELECTED + 501)])
    connect(server)
    MakeFeatureLayer(LAYER_URI, "assets_lyr")
    return server


def _select_5000() -> None:
    selection = SelectLayerByAttribute("assets_lyr", "NEW_SELECTION", f"OBJECTID <= {_SELECTED}")
    assert selection.count == _SELECTED


def _select_5000_by_location() -> None:
    area = {"xmin": 0, "ymin": 0, "xmax": _SELECTED, "ymax": 1}
    assert SelectLayerByLocation("assets_lyr", "INTERSECT", area).count == _SELECTED


@pytest.mark.parametrize("select", [_select_5000, _select_5000_by_location])
def test_a_5000_feature_selection_is_counted_read_and_edited_exactly(
    server: LayerServer, select: Callable[[], None]
) -> None:
    select()
    expected = set(range(1, _SELECTED + 1))

    assert GetCount("assets_lyr") == _SELECTED
    assert set(read_ids("assets_lyr")) == expected
    mark_rows("assets_lyr", "marked")

    assert server.ids("state = 'marked'") == expected
    assert max(len(query.get("where", "")) for query in server.queries) < 100
    assert max(query.get("objectIds", "").count(",") for query in server.queries) < 200


def test_selection_changes_are_set_operations_on_ids(server: LayerServer) -> None:
    _select_5000()

    added = SelectLayerByAttribute("assets_lyr", "ADD_TO_SELECTION", "OBJECTID > 4900")
    assert added.object_ids == tuple(range(1, 5501))
    removed = SelectLayerByAttribute("assets_lyr", "REMOVE_FROM_SELECTION", "OBJECTID <= 100")
    assert removed.object_ids == tuple(range(101, 5501))
    narrowed = SelectLayerByAttribute("assets_lyr", "SUBSET_SELECTION", "OBJECTID <= 300")
    assert narrowed.object_ids == tuple(range(101, 301))
    assert GetCount("assets_lyr") == 200


def test_selecting_everything_except_one_place(server: LayerServer) -> None:
    selection = SelectLayerByLocation(
        "assets_lyr", "INTERSECT", {"type": "Point", "coordinates": [7, 0]}, invert_spatial_relationship=True
    )

    assert selection.count == 5499
    assert 7 not in read_ids("assets_lyr")


def test_a_large_selection_is_read_in_the_requested_order(server: LayerServer) -> None:
    _select_5000()

    assert read_ids("assets_lyr", sql_clause=(None, "ORDER BY OBJECTID DESC")) == list(range(_SELECTED, 0, -1))


_LAYER_TOOLS: dict[str, Callable[[], Any]] = {
    "Buffer": lambda: honua_gp.analysis.Buffer("assets_lyr", "out", "5 Meters"),
    "SpatialJoin": lambda: honua_gp.analysis.SpatialJoin("assets_lyr", "honua://services/assets/0", "out"),
    "Dissolve": lambda: honua_gp.management.Dissolve("assets_lyr", "out"),
}


@pytest.mark.parametrize("call", _LAYER_TOOLS.values(), ids=_LAYER_TOOLS)
def test_a_process_receives_every_id_of_a_large_selection(server: LayerServer, call: Callable[[], Any]) -> None:
    submitted: list[dict[str, Any]] = []
    processes = Mock()
    processes.execute.side_effect = lambda _process, payload: submitted.append(payload["inputs"])
    honua_gp.configure(processes_client=processes)
    _select_5000()

    with pytest.raises(honua_gp.ExecuteError):
        call()

    (inputs,) = submitted
    assert inputs["objectIds"] == ",".join(str(oid) for oid in range(1, _SELECTED + 1))
    assert "where" not in inputs


def _filter_of_length(length: int) -> str:
    return "kind <> '" + "x" * (length - len("kind <> ''")) + "'"


def test_a_process_tool_refuses_a_layer_filter_over_the_server_limit(server: LayerServer) -> None:
    MakeFeatureLayer(LAYER_URI, "long_lyr", _filter_of_length(_WHERE_LIMIT + 1))

    with pytest.raises(honua_gp.HonuaGpConfigurationError, match="a filter of 4,001 characters.*at most 4,000"):
        honua_gp.analysis.Buffer("long_lyr", "out", "5 Meters")


def test_the_longest_filter_the_server_accepts_is_sent(server: LayerServer) -> None:
    submitted: list[str] = []
    processes = Mock()
    processes.execute.side_effect = lambda _process, payload: submitted.append(payload["inputs"]["where"])
    honua_gp.configure(processes_client=processes)
    MakeFeatureLayer(LAYER_URI, "pipes_lyr", "kind = 'pipe'")
    longest = _WHERE_LIMIT - len("kind = 'pipe' AND ")

    with pytest.raises(honua_gp.ExecuteError):
        honua_gp.analysis.Buffer("pipes_lyr", "out", "5 Meters", where_clause=_filter_of_length(longest))
    with pytest.raises(honua_gp.HonuaGpConfigurationError, match="accepts at most"):
        honua_gp.analysis.Buffer("pipes_lyr", "out", "5 Meters", where_clause=_filter_of_length(longest + 1))

    assert [len(where) for where in submitted] == [_WHERE_LIMIT]
