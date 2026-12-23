"""Check that the installed wheel reads every row of a layer that spans many server pages."""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Callable, Iterable
from itertools import product
from typing import Any

import pytest

from honua_sdk import Query
from live_layers import LARGE_LAYER, PROTOCOLS, ask_server, open_layer, server_count, with_both_clients
from scripts._conformance import ConformanceTarget

pytestmark = [pytest.mark.integration, pytest.mark.conformance]

SERVER_PAGE_LIMIT = 400
ROWS_WITHOUT_GEOMETRY = 2_500
ROWS_WITH_A_HOLE = 2_500
ROWS_WITHOUT_A_NOTE = 10_000


@pytest.fixture(scope="module")
def server_ids(conformance_target: ConformanceTarget) -> set[int]:
    ids = {int(value) for value in ask_server(conformance_target, LARGE_LAYER, {"returnIdsOnly": "true"})["objectIds"]}
    assert len(ids) == server_count(conformance_target) == 50_000
    return ids


def test_the_server_never_returns_more_rows_than_its_page_limit(conformance_target: ConformanceTarget) -> None:
    page = ask_server(conformance_target, LARGE_LAYER, {"resultRecordCount": 20_000, "returnGeometry": "false"})
    assert (len(page["features"]), page["exceededTransferLimit"]) == (SERVER_PAGE_LIMIT, True)


def _id_column(names: Iterable[str]) -> str:
    """The column that identifies a row: a table names it as its protocol does."""
    return next(name for name in names if name.casefold() in ("objectid", "id"))


def _feature_ids(features: Iterable[Any]) -> list[int]:
    return [int(feature.id) for feature in features]


def _frame_ids(frame: Any) -> list[int]:
    return [int(value) for value in frame[_id_column(frame.columns)]]


def _arrow_ids(table: Any) -> list[int]:
    return [int(value) for value in table[_id_column(table.column_names)].to_pylist()]


Reader = tuple[str, dict[str, str], Callable[[Any], list[int]]]
EVERY_PROTOCOL_READERS: dict[str, Reader] = {
    "rows": ("query_all", {}, _feature_ids),
    "query": ("query", {}, lambda result: _feature_ids(result.features)),
    "stream": ("stream", {}, _feature_ids),
    "table": ("to_arrow", {}, _arrow_ids),
    "frame": ("to_geodataframe", {}, _frame_ids),
}
COLUMNAR_READERS: dict[str, Reader] = {
    "polars": ("to_polars", {}, lambda frame: frame["objectid"].to_list()),
    "duckdb": ("to_duckdb", {}, lambda relation: [row[0] for row in relation.project("objectid").fetchall()]),
    "frame-arrow": ("to_geodataframe", {"format": "arrow"}, _frame_ids),
    "frame-parquet": ("to_geodataframe", {"format": "parquet"}, _frame_ids),
}


READS = [
    (protocol, reader, page_size)
    for protocol in PROTOCOLS
    for reader, page_size in (*product(EVERY_PROTOCOL_READERS, ["1000"]), ("query", "20000"))
]


def _assert_every_row(ids: list[int], server_ids: set[int]) -> None:
    assert (len(ids), len(set(ids))) == (len(server_ids), len(server_ids))
    assert set(ids) == server_ids


@pytest.mark.parametrize("read", READS, ids="-".join)
def test_reader_returns_every_row(
    read: tuple[str, str, str], conformance_target: ConformanceTarget, server_ids: set[int]
) -> None:
    protocol, reader, page_size = read
    method, options, ids_of = EVERY_PROTOCOL_READERS[reader]
    for answer in with_both_clients(
        conformance_target,
        lambda client: getattr(open_layer(client, protocol), method)(page_size=int(page_size), **options),
    ):
        _assert_every_row(ids_of(answer), server_ids)


@pytest.mark.parametrize("reader", COLUMNAR_READERS)
def test_columnar_reader_returns_every_row(
    reader: str, conformance_target: ConformanceTarget, server_ids: set[int]
) -> None:
    method, options, ids_of = COLUMNAR_READERS[reader]
    for answer in with_both_clients(
        conformance_target,
        lambda client: getattr(client.layer(LARGE_LAYER.service_id, 0), method)(**options),
    ):
        _assert_every_row(ids_of(answer), server_ids)


@pytest.mark.parametrize("protocol", PROTOCOLS)
def test_count_is_the_server_count(protocol: str, conformance_target: ConformanceTarget) -> None:
    count = Query(aggregation={"return_count_only": True})
    for result in with_both_clients(
        conformance_target, lambda client: open_layer(client, protocol).query(count)
    ):
        assert (result.total_count, result.features) == (server_count(conformance_target), ())


@pytest.mark.parametrize("protocol", PROTOCOLS)
def test_a_limited_read_says_that_rows_remain(protocol: str, conformance_target: ConformanceTarget) -> None:
    for result in with_both_clients(
        conformance_target, lambda client: open_layer(client, protocol).query(limit=5_000)
    ):
        assert len({feature.id for feature in result.features}) == len(result.features) == 5_000
        assert result.exceeded_transfer_limit is True


def _hole_count(shape: Any) -> int:
    return sum(len(part.interiors) for part in getattr(shape, "geoms", [shape]))


@pytest.mark.parametrize("protocol", PROTOCOLS)
def test_nulls_and_holes_survive_every_page(protocol: str, conformance_target: ConformanceTarget) -> None:
    for features in with_both_clients(
        conformance_target, lambda client: open_layer(client, protocol).query_all()
    ):
        shapes = [feature.to_shapely() for feature in features]
        holes = Counter(_hole_count(shape) for shape in shapes if shape is not None)
        assert sum(shape is None for shape in shapes) == ROWS_WITHOUT_GEOMETRY
        assert holes == {0: len(shapes) - ROWS_WITHOUT_GEOMETRY - ROWS_WITH_A_HOLE, 1: ROWS_WITH_A_HOLE}
        assert sum(feature.properties["note"] is None for feature in features) == ROWS_WITHOUT_A_NOTE


def test_statistics_over_arrow_return_every_group(conformance_target: ConformanceTarget, server_ids: set[int]) -> None:
    count = {"statisticType": "count", "onStatisticField": "objectid", "outStatisticFieldName": "rows"}
    options = {"extra_params": {"outStatistics": json.dumps([count]), "groupByFieldsForStatistics": "objectid"}}
    for table in with_both_clients(
        conformance_target, lambda client: client.layer(LARGE_LAYER.service_id, 0).to_arrow(**options)
    ):
        assert table.num_rows == len(server_ids)
        assert set(table["objectid"].to_pylist()) == server_ids
        assert set(table["rows"].to_pylist()) == {1}
