"""Reads and edits of a filtered, selected layer on a real server stay inside its filter and selection."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass

import pytest

import honua_gp
from honua_gp.management import GetCount, MakeFeatureLayer, SelectLayerByAttribute

LAYER_URI = "honua://services/test_service/0"
KINDS = ("pipe", "pipe", "pipe", "valve", "valve")


@dataclass(frozen=True, slots=True)
class ScratchRows:
    """The rows of one test, by object id. Their marker keeps them apart from every other row."""

    marker: str
    ids: tuple[int, ...]

    @property
    def pipes(self) -> tuple[int, ...]:
        return self.ids[: KINDS.count("pipe")]

    def statuses(self) -> dict[int, str]:
        with honua_gp.da.SearchCursor(LAYER_URI, ["OID@", "status"], f"name LIKE '{self.marker}%'") as cursor:
            return dict(cursor)


def _read_ids(layer: str) -> list[int]:
    with honua_gp.da.SearchCursor(layer, ["OID@"]) as cursor:
        return [object_id for (object_id,) in cursor]


def _delete_every_row(layer: str) -> None:
    with honua_gp.da.UpdateCursor(layer, ["OID@"]) as cursor:
        for _ in cursor:
            cursor.deleteRow()


@pytest.fixture
def rows() -> Iterator[ScratchRows]:
    seeded_count = GetCount(LAYER_URI)
    marker = f"gp-live-{uuid.uuid4().hex}"
    with honua_gp.da.InsertCursor(LAYER_URI, ["name", "status", "SHAPE@XY"]) as cursor:
        for number, kind in enumerate(KINDS):
            cursor.insertRow([f"{marker} {kind} {number}", "active", (-122.45, 37.75)])
    MakeFeatureLayer(LAYER_URI, "scratch", f"name LIKE '{marker}%'")
    try:
        yield ScratchRows(marker, tuple(sorted(_read_ids("scratch"))))
    finally:
        SelectLayerByAttribute("scratch", "CLEAR_SELECTION")
        _delete_every_row("scratch")
        assert GetCount(LAYER_URI) == seeded_count


@pytest.fixture
def pipes(rows: ScratchRows) -> str:
    MakeFeatureLayer(LAYER_URI, "pipes", f"name LIKE '{rows.marker} pipe%'")
    return "pipes"


def test_a_delete_stays_inside_the_filter_and_the_selection(rows: ScratchRows, pipes: str) -> None:
    first, *others = rows.pipes
    SelectLayerByAttribute(pipes, "NEW_SELECTION", f"objectid <> {first}")
    assert (GetCount(pipes), sorted(_read_ids(pipes))) == (len(others), others)
    _delete_every_row(pipes)
    assert rows.statuses() == {object_id: "active" for object_id in rows.ids if object_id not in others}


def test_an_update_stays_inside_the_filter_and_the_selection(rows: ScratchRows, pipes: str) -> None:
    selected = rows.pipes[0]
    SelectLayerByAttribute(pipes, "NEW_SELECTION", f"objectid = {selected}")
    with honua_gp.da.UpdateCursor(pipes, ["status"]) as cursor:
        for _ in cursor:
            cursor.updateRow(["closed"])
    assert rows.statuses() == {object_id: "closed" if object_id == selected else "active" for object_id in rows.ids}


@pytest.mark.parametrize("edit", ["update", "delete"])
def test_an_empty_selection_edits_no_row(edit: str, rows: ScratchRows, pipes: str) -> None:
    outside_the_filter = rows.ids[-1]
    assert SelectLayerByAttribute(pipes, "NEW_SELECTION", f"objectid = {outside_the_filter}").object_ids == ()
    assert (GetCount(pipes), _read_ids(pipes)) == (0, [])
    with honua_gp.da.UpdateCursor(pipes, ["status"]) as cursor:
        for _ in cursor:
            cursor.updateRow(["closed"]) if edit == "update" else cursor.deleteRow()
    assert rows.statuses() == dict.fromkeys(rows.ids, "active")


def test_a_tool_applies_the_filter_of_its_layer_and_its_own_together(rows: ScratchRows) -> None:
    MakeFeatureLayer("scratch", "pipes_too", f"name LIKE '{rows.marker} pipe%'")

    result = honua_gp.analysis.Buffer("pipes_too", "buffered", "5 Meters", where_clause=f"objectid <> {rows.pipes[0]}")

    assert result.outputs is not None
    assert len(result.outputs["outputFeatureLayer"]["value"]["features"]) == len(rows.pipes) - 1
