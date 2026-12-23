"""A filter, box, time range and order apply to the rows of a local file."""

from __future__ import annotations

import struct
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any

import pytest

from honua_sdk.io import FlatGeobufReadOptions, GeoParquetReadOptions, read_flatgeobuf, read_geoparquet

pa = pytest.importorskip("pyarrow")
pq = pytest.importorskip("pyarrow.parquet")
pytest.importorskip("shapely")

ROWS: list[dict[str, Any]] = [
    {"objectid": 1, "category": "red", "amount": 5.0, "seen": datetime(2026, 1, 1, tzinfo=UTC), "x": 1.0},
    {"objectid": 2, "category": "red", "amount": 5.0, "seen": datetime(2026, 2, 1, tzinfo=UTC), "x": 2.0},
    {"objectid": 3, "category": "blue", "amount": 1.0, "seen": datetime(2026, 3, 1, tzinfo=UTC), "x": 3.0},
    {"objectid": 4, "category": "red", "amount": 2.0, "seen": datetime(2026, 4, 1, tzinfo=UTC), "x": 4.0},
    {"objectid": 5, "category": "o'red", "amount": None, "seen": None, "x": 5.0},
    {"objectid": 6, "category": "red", "amount": 9.0, "seen": datetime(2026, 5, 1, tzinfo=UTC), "x": 60.0},
]


def _point(x: float) -> bytes:
    return struct.pack("<BIdd", 1, 1, x, 0.0)


def _geoparquet(folder: Path) -> Path:
    names = ("objectid", "category", "amount", "seen")
    columns = {name: [row[name] for row in ROWS] for name in names}
    table = pa.table({**columns, "geometry": pa.array([_point(row["x"]) for row in ROWS], pa.binary())})
    path = folder / "rows.parquet"
    geo = b'{"version":"1.1.0","primary_column":"geometry","columns":{"geometry":{"encoding":"WKB"}}}'
    pq.write_table(table.replace_schema_metadata({"geo": geo}), path)
    return path


def _flatgeobuf(folder: Path) -> Path:
    fiona = pytest.importorskip("fiona")
    path = folder / "rows.fgb"
    properties = {"objectid": "int", "category": "str", "amount": "float", "seen": "datetime"}
    schema = {"geometry": "Point", "properties": properties}
    with fiona.open(str(path), "w", driver="FlatGeobuf", crs="EPSG:4326", schema=schema, SPATIAL_INDEX="NO") as target:
        for row in ROWS:
            values = {name: row[name] for name in properties}
            values["seen"] = row["seen"].isoformat() if row["seen"] else None
            target.write({"geometry": {"type": "Point", "coordinates": (row["x"], 0.0)}, "properties": values})
    return path


def _read(kind: str, folder: Path, **options: Any) -> Any:
    if kind == "geoparquet":
        return read_geoparquet(_geoparquet(folder), options=GeoParquetReadOptions(**options))
    if kind == "pyogrio":
        pytest.importorskip("pyogrio")
        pytest.importorskip("geopandas")
    return read_flatgeobuf(_flatgeobuf(folder), options=FlatGeobufReadOptions(backend=kind, **options))


@pytest.fixture(params=["geoparquet", "fiona", "pyogrio"])
def read(request: pytest.FixtureRequest, tmp_path: Path) -> Callable[..., Any]:
    return partial(_read, request.param, tmp_path)


def _ids(result: Any) -> list[int]:
    return [int(feature.properties["objectid"]) for feature in result.features]


def test_every_option_applies_together(read: Callable[..., Any]) -> None:
    result = read(
        where="category = 'red'",
        bbox=(0.5, -1.0, 10.0, 1.0),
        time_field="seen",
        time_range=("2026-01-01T00:00:00Z", datetime(2026, 4, 1, tzinfo=UTC)),
        order_by="amount asc, objectid desc",
    )

    assert _ids(result) == [4, 2, 1]
    assert result.total_count == 3
    assert result.extent == {"xmin": 1.0, "ymin": 0.0, "xmax": 4.0, "ymax": 0.0}


@pytest.mark.parametrize(
    ("where", "expected"),
    [
        ("1=1", [1, 2, 3, 4, 5, 6]),
        ("category <> 'red'", [3, 5]),
        ("CATEGORY = 'o''red'", [5]),
        ("amount > 2 AND amount <= 5", [1, 2]),
        ("amount < 2 OR amount > 5", [3, 6]),
        ("NOT (amount = 5)", [3, 4, 6]),
        ("NOT amount = 5 AND category = 'red'", [4, 6]),
        ("amount IS NULL", [5]),
        ("amount is not null and objectid in (1, 5, 6)", [1, 6]),
        ("objectid NOT IN (1, 2, 3)", [4, 5, 6]),
        ("objectid not in (1, null)", []),
        ("objectid BETWEEN 2 AND 3", [2, 3]),
        ("objectid NOT BETWEEN 2 AND 5", [1, 6]),
        ("category LIKE '%re_'", [1, 2, 4, 5, 6]),
        ("category NOT LIKE 'r%'", [3, 5]),
        ("seen >= TIMESTAMP '2026-04-01 00:00:00'", [4, 6]),
        ("seen < DATE '2026-02-01'", [1]),
        ('"objectid" = -1 OR objectid = 2.0', [2]),
    ],
)
def test_a_filter_selects_rows(read: Callable[..., Any], where: str, expected: list[int]) -> None:
    assert _ids(read(where=where)) == expected


def test_columns_and_a_row_limit_apply_after_the_selection(read: Callable[..., Any]) -> None:
    options = {"where": "category = 'red'", "order_by": ("amount DESC", "objectid"), "max_features": 2}

    result = read(columns=("objectid",), **options)

    assert [feature.properties for feature in result.features] == [{"objectid": 6}, {"objectid": 1}]


def test_an_open_time_bound_leaves_rows_without_a_time_out(read: Callable[..., Any]) -> None:
    assert _ids(read(time_field="seen", time_range=("2026-03-01", None))) == [3, 4, 6]


@pytest.mark.parametrize(("order_by", "expected"), [("amount", 5), ("amount DESC", 5)])
def test_a_null_sorts_above_every_value(order_by: str, expected: int, tmp_path: Path) -> None:
    ids = _ids(_read("geoparquet", tmp_path, order_by=order_by))

    assert ids[0 if "DESC" in order_by else -1] == expected


@pytest.mark.parametrize(
    ("options", "message"),
    [
        ({"where": "colour = 'red'"}, "no column 'colour'"),
        ({"where": "category = "}, "Cannot read the filter"),
        ({"where": "category = 'red' amount"}, "Cannot read the filter"),
        ({"where": "UPPER(category) = 'RED'"}, "Cannot read the filter"),
        ({"where": "category > 3"}, "Cannot compare"),
        ({"order_by": "colour"}, "no column 'colour'"),
        ({"order_by": "amount sideways"}, "order"),
        ({"time_range": ("2026-01-01", None)}, "time_field"),
        ({"time_field": "category", "time_range": ("2026-01-01", None)}, "is not a time"),
    ],
)
def test_a_selection_that_cannot_apply_is_refused(
    read: Callable[..., Any], options: dict[str, Any], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        read(**options)


def test_geoparquet_bytes_and_a_file_read_the_same_rows(tmp_path: Path) -> None:
    path = _geoparquet(tmp_path)

    from_bytes = read_geoparquet(path.read_bytes())

    assert from_bytes.features[0].geometry == {"type": "Point", "coordinates": (1.0, 0.0)}
    assert [row.properties for row in from_bytes.features] == [row.properties for row in read_geoparquet(path).features]
    assert "geometry" not in from_bytes.features[0].properties


def test_a_missing_geometry_library_names_what_to_install(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    path = _geoparquet(tmp_path)
    monkeypatch.setitem(sys.modules, "shapely", None)

    with pytest.raises(ImportError, match="arrow,geometry"):
        read_geoparquet(path)


def test_a_table_without_geometry_reads_as_rows() -> None:
    sink = pa.BufferOutputStream()
    pq.write_table(pa.table({"objectid": [1, 2]}), sink)

    rows = read_geoparquet(sink.getvalue().to_pybytes(), options=GeoParquetReadOptions(where="objectid > 1")).features

    assert [(row.properties, row.geometry) for row in rows] == [({"objectid": 2}, None)]
