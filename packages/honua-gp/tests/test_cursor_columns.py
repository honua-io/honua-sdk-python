"""Cursors expand ``*``, read the layer's shape field and change only the shapes a script changed."""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from _promoted_fakes import NumberedLayersClient, ScriptedProcesses, fc_result

import honua_gp
from honua_gp import da
from honua_sdk import HonuaHttpError

ROADS = "honua://services/city/0"
FIELDS = (
    {"name": "objectid", "type": "esriFieldTypeOID"},
    {"name": "name", "type": "esriFieldTypeString"},
    {"name": "Shape", "type": "esriFieldTypeGeometry"},
    {"name": "lanes", "type": "esriFieldTypeInteger"},
)
SQUARE = {"rings": [[[0, 0], [0, 4], [4, 4], [4, 0], [0, 0]]]}


class RoadSource:
    """Three roads: a point, one without a shape, and an area."""

    def __init__(self, fields: Any = FIELDS) -> None:
        self._fields = fields
        self.queries: list[dict[str, Any]] = []
        self.edits: list[dict[str, Any]] = []

    def schema(self) -> Any:
        return SimpleNamespace(fields=self._fields)

    def iter_features(self, **query: Any) -> Iterator[dict[str, Any]]:
        self.queries.append(query)
        shapes = ({"x": 1, "y": 2}, None, {"rings": [[list(point) for point in SQUARE["rings"][0]]]})
        for object_id, shape in enumerate(shapes, start=1):
            yield {"attributes": {"objectid": object_id, "name": f"road {object_id}", "lanes": 2}, "geometry": shape}

    def apply_edits(self, **edits: Any) -> dict[str, Any]:
        self.edits.append(edits)
        return {
            "addResults": [{"success": True} for _ in edits.get("adds", ())],
            "updateResults": [
                {"success": True, "objectId": update["attributes"]["objectid"]} for update in edits.get("updates", ())
            ],
        }


@pytest.fixture
def roads() -> RoadSource:
    return _configure(RoadSource())


def _configure(source: RoadSource) -> RoadSource:
    class Client(NumberedLayersClient):
        def source(self, descriptor: Any) -> RoadSource:
            return source

    honua_gp.configure(client=Client())
    return source


ALL_FIELDS = ("objectid", "name", "Shape", "lanes")


@pytest.mark.parametrize("requested", ["*", ["*"], ["*", "name"]])
def test_a_search_cursor_reads_every_field_for_a_star(roads: RoadSource, requested: Any) -> None:
    with da.SearchCursor(ROADS, requested) as cursor:
        assert cursor.fields == ALL_FIELDS
        rows = list(cursor)
    assert rows == [(1, "road 1", (1, 2), 2), (2, "road 2", None, 2), (3, "road 3", (2, 2), 2)]
    assert roads.queries[0]["include_geometry"] is True


def test_a_star_keeps_the_columns_named_beside_it(roads: RoadSource) -> None:
    with da.SearchCursor(ROADS, ["OID@", "*", "SHAPE@X"]) as cursor:
        assert cursor.fields == ("OID@", *ALL_FIELDS, "SHAPE@X")
        assert next(cursor) == (1, 1, "road 1", (1, 2), 2, 1)


def test_the_shape_field_by_its_own_name_is_the_coordinate_pair(roads: RoadSource) -> None:
    with da.SearchCursor(ROADS, ["shape"]) as cursor:
        assert list(cursor) == [((1, 2),), (None,), ((2, 2),)]


def test_a_star_on_a_layer_without_a_field_list_is_refused() -> None:
    _configure(RoadSource(fields=()))
    with pytest.raises(honua_gp.HonuaGpConfigurationError, match="Name the fields"), da.SearchCursor(ROADS, "*"):
        pass


def test_a_star_on_a_job_result_reads_every_property(roads: RoadSource) -> None:
    result = fc_result([{"type": "Feature", "geometry": None, "properties": {"COUNT": 4, "zone": "a"}}])
    honua_gp.configure(client=NumberedLayersClient(), processes_client=ScriptedProcesses(result))
    honua_gp.analysis.Buffer(ROADS, "buffers", "10 Meters")
    with da.SearchCursor("buffers", "*") as cursor:
        assert cursor.fields == ("COUNT", "zone")
        assert list(cursor) == [(4, "a")]


def test_a_star_on_a_job_result_without_features_reads_no_rows(roads: RoadSource) -> None:
    honua_gp.configure(client=NumberedLayersClient(), processes_client=ScriptedProcesses(fc_result([])))
    honua_gp.analysis.Buffer(ROADS, "buffers", "10 Meters")
    with da.SearchCursor("buffers", "*") as cursor:
        assert list(cursor) == []


def _update_first(columns: Any, change: Any, *, skip: int = 0) -> None:
    with da.UpdateCursor(ROADS, columns) as cursor:
        for _ in range(skip):
            next(cursor)
        row = next(cursor)
        cursor.updateRow(change(row) or row)


def test_an_update_through_a_star_changes_the_attribute_and_leaves_the_shape(roads: RoadSource) -> None:
    _update_first("*", lambda row: [*row[:3], 4], skip=2)
    attributes = {"objectid": 3, "name": "road 3", "lanes": 4}
    assert roads.edits == [{"updates": [{"attributes": attributes}]}]


def test_an_insert_through_a_star_takes_the_layers_field_order(roads: RoadSource) -> None:
    with da.InsertCursor(ROADS, "*") as cursor:
        cursor.insertRow([None, "new", (5, 6), 1])
        cursor.insertRow([None, "no shape", None, 1])
    assert roads.edits == [
        {
            "adds": [
                {"attributes": {"objectid": None, "name": "new", "lanes": 1}, "geometry": {"x": 5, "y": 6}},
                {"attributes": {"objectid": None, "name": "no shape", "lanes": 1}},
            ]
        }
    ]


@pytest.mark.parametrize("token", ["SHAPE@", "SHAPE@JSON", "SHAPE@XY", "Shape"])
@pytest.mark.parametrize("skip", [0, 1, 2])
def test_an_attribute_edit_works_with_any_shape_column_on_any_row(roads: RoadSource, token: str, skip: int) -> None:
    _update_first(["name", token], lambda row: ["renamed", row[1]], skip=skip)
    assert roads.edits == [{"updates": [{"attributes": {"name": "renamed", "objectid": skip + 1}}]}]


def test_paired_coordinate_columns_work_on_a_row_without_a_shape(roads: RoadSource) -> None:
    _update_first(["name", "SHAPE@X", "SHAPE@Y"], lambda row: ["renamed", *row[1:]], skip=1)
    _update_first(["SHAPE@X", "SHAPE@Y"], lambda row: [row[0], 9])
    assert roads.edits[0] == {"updates": [{"attributes": {"name": "renamed", "objectid": 2}}]}
    assert roads.edits[1]["updates"][0]["geometry"] == {"x": 1, "y": 9}


def test_a_shape_changed_in_place_is_written(roads: RoadSource) -> None:
    def move(row: list[Any]) -> None:
        row[0]["x"] = 7

    _update_first(["SHAPE@"], move)
    assert roads.edits[0]["updates"][0]["geometry"] == {"x": 7, "y": 2}


def test_a_coordinate_pair_given_back_as_a_list_is_not_a_change(roads: RoadSource) -> None:
    _update_first(["name", "SHAPE@XY"], lambda row: ["renamed", list(row[1])])
    assert "geometry" not in roads.edits[0]["updates"][0]


def test_a_star_beside_the_shape_token_keeps_an_attribute_edit_working(roads: RoadSource) -> None:
    def rename(row: list[Any]) -> None:
        row[1] = "renamed"

    _update_first(["*", "SHAPE@XY"], rename)
    assert roads.edits[0]["updates"][0]["attributes"]["name"] == "renamed"
    assert "geometry" not in roads.edits[0]["updates"][0]


def test_a_star_beside_the_shape_token_accepts_the_pair_as_a_list(roads: RoadSource) -> None:
    _update_first(["*", "SHAPE@XY"], lambda row: [row[0], "renamed", *row[2:-1], list(row[-1])])
    assert "geometry" not in roads.edits[0]["updates"][0]


def test_two_columns_that_give_the_shape_differently_are_refused(roads: RoadSource) -> None:
    with pytest.raises(honua_gp.HonuaGpConfigurationError, match="give SHAPE@XY differently"):
        _update_first(["*", "SHAPE@XY"], lambda row: [*row[:-1], (8, 9)])
    assert roads.edits == []


def test_a_shape_put_back_by_a_second_update_of_the_row_is_written(roads: RoadSource) -> None:
    with da.UpdateCursor(ROADS, ["SHAPE@XY"]) as cursor:
        next(cursor)
        cursor.updateRow([(8, 9)])
        cursor.updateRow([(1, 2)])
    assert [update["geometry"] for update in roads.edits[0]["updates"]] == [{"x": 8, "y": 9}, {"x": 1, "y": 2}]


def test_removing_a_shape_that_an_earlier_update_of_the_row_gave_is_refused(roads: RoadSource) -> None:
    with da.UpdateCursor(ROADS, ["SHAPE@XY"], "name = 'road 2'") as cursor:
        next(cursor)
        next(cursor)
        cursor.updateRow([(8, 9)])
        with pytest.raises(honua_gp.HonuaGpConfigurationError, match="cannot be set to None"):
            cursor.updateRow([None])


def test_removing_a_shape_as_json_text_is_refused(roads: RoadSource) -> None:
    with pytest.raises(honua_gp.HonuaGpConfigurationError, match="cannot be set to None"):
        _update_first(["SHAPE@JSON"], lambda _row: ["null"])
    assert roads.edits == []


@pytest.mark.parametrize("columns", [["SHAPE@"], ["SHAPE@JSON"], ["SHAPE@XY"], ["SHAPE@X", "SHAPE@Y"], ["Shape"]])
def test_removing_a_shape_is_refused_because_the_server_keeps_it(roads: RoadSource, columns: list[str]) -> None:
    with pytest.raises(honua_gp.HonuaGpConfigurationError, match="cannot be set to None"):
        _update_first(columns, lambda _row: [None] * len(columns))
    assert roads.edits == []


def test_a_reset_sends_the_buffered_edits_before_it_reads_the_rows_again(roads: RoadSource) -> None:
    with da.UpdateCursor(ROADS, ["SHAPE@XY"]) as cursor:
        next(cursor)
        cursor.updateRow([(8, 9)])
        cursor.reset()
        assert len(roads.queries) == 1 and len(roads.edits) == 1
        next(cursor)
        cursor.updateRow([(5, 6)])
    assert [edit["updates"][0]["geometry"] for edit in roads.edits] == [{"x": 8, "y": 9}, {"x": 5, "y": 6}]


def test_a_star_says_why_the_list_of_fields_could_not_be_read(roads: RoadSource) -> None:
    cause = HonuaHttpError(status_code=403, message="No access to the layer.")

    def refuse() -> Any:
        raise cause

    roads.schema = refuse  # type: ignore[method-assign]
    with pytest.raises(honua_gp.HonuaGpConfigurationError, match="No access to the layer") as refused:
        da.SearchCursor(ROADS, "*").__enter__()
    assert refused.value.__cause__ is cause
