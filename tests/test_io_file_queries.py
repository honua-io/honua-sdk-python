"""A filter, box, time range and order apply to the rows of a local file."""

from __future__ import annotations

import struct
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from functools import partial
from pathlib import Path
from typing import Any

import pytest

from honua_sdk.io import (
    FlatGeobufReadOptions,
    FlatGeobufWriteOptions,
    GeoParquetReadOptions,
    read_flatgeobuf,
    read_geoparquet,
    write_flatgeobuf,
)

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
        ({"where": "objectid LIKE 1"}, "LIKE needs text"),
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


@pytest.mark.parametrize(
    ("where", "expected"),
    [
        ("price = 0.1", [1]),
        ("price IN (0.2)", [2]),
        ("price >= 0.1", [1, 2, 3]),
        ("price < 0.1", []),
        ("price BETWEEN 0.1 AND 0.3", [1, 2, 3]),
        ("price = 3e-1", [3]),
        ("price > 0", [1, 2, 3]),
        ("price = weight", [1, 2]),
    ],
)
def test_a_decimal_column_compares_exactly(where: str, expected: list[int]) -> None:
    prices = pa.array([Decimal("0.10"), Decimal("0.20"), Decimal("0.30")], pa.decimal128(10, 2))
    sink = pa.BufferOutputStream()
    pq.write_table(pa.table({"objectid": [1, 2, 3], "price": prices, "weight": [0.1, 0.2, 0.4]}), sink)

    assert _ids(read_geoparquet(sink.getvalue().to_pybytes(), options=GeoParquetReadOptions(where=where))) == expected


@pytest.mark.parametrize(
    "options_and_ids",
    [
        ({"where": "seen = '2026-01-01T03:00:00Z'"}, [1]),
        ({"where": "seen >= '2026-01-01T03:00:00Z'"}, [1]),
        ({"where": "seen < '2026-01-01 04:00:00'"}, [1, 2]),
        ({"order_by": "seen"}, [2, 1]),
    ],
)
@pytest.mark.parametrize("backend", ["fiona", "pyogrio"])
def test_times_compare_as_times_in_every_backend(
    backend: Any, options_and_ids: tuple[dict[str, Any], list[int]], tmp_path: Path
) -> None:
    options, expected = options_and_ids
    fiona = pytest.importorskip("fiona")
    pytest.importorskip(backend)
    path = tmp_path / "times.fgb"
    schema = {"geometry": "Point", "properties": {"objectid": "int", "seen": "datetime"}}
    rows = [
        {"objectid": 1, "seen": "2026-01-01T03:00:00+00:00"},
        {"objectid": 2, "seen": "2026-01-01T07:00:00+05:00"},
    ]
    with fiona.open(str(path), "w", driver="FlatGeobuf", crs="EPSG:4326", schema=schema, SPATIAL_INDEX="NO") as target:
        for row in rows:
            target.write({"geometry": {"type": "Point", "coordinates": (0.0, 0.0)}, "properties": row})

    assert _ids(read_flatgeobuf(path, options=FlatGeobufReadOptions(backend=backend, **options))) == expected


def test_times_read_with_fiona_can_be_written_again(tmp_path: Path) -> None:
    rows = _read("fiona", tmp_path)
    copy = tmp_path / "copy.fgb"

    write_flatgeobuf(rows, copy, options=FlatGeobufWriteOptions(backend="fiona", spatial_index=False))

    copied = read_flatgeobuf(copy, options=FlatGeobufReadOptions(backend="fiona"))
    assert [row.properties for row in copied.features] == [row.properties for row in rows.features]
    assert copied.features[0].properties["seen"] == ROWS[0]["seen"]


@pytest.mark.parametrize(
    ("geo", "crs"),
    [
        ("", "EPSG:4326"),
        (',"crs":null', None),
        (',"crs":{"id":{"authority":"EPSG","code":26904}}', "EPSG:26904"),
    ],
)
def test_geoparquet_states_the_reference_system_of_its_box(geo: str, crs: Any) -> None:
    table = pa.table({"objectid": [1], "geometry": pa.array([_point(1.0)], pa.binary())})
    metadata = '{"version":"1.1.0","primary_column":"geometry","columns":{"geometry":{"encoding":"WKB"' + geo + "}}}"
    sink = pa.BufferOutputStream()
    pq.write_table(table.replace_schema_metadata({"geo": metadata}), sink)

    assert read_geoparquet(sink.getvalue().to_pybytes()).raw == {"format": "geoparquet", "crs": crs}


@pytest.mark.parametrize("backend", ["fiona", "pyogrio"])
def test_a_large_integer_beside_a_null_keeps_every_digit(tmp_path: Path, backend: str) -> None:
    fiona = pytest.importorskip("fiona")
    pytest.importorskip(backend)
    path = tmp_path / "ids.fgb"
    schema = {"geometry": "Point", "properties": {"asset": "int64"}}
    with fiona.open(str(path), "w", driver="FlatGeobuf", crs="EPSG:4326", schema=schema, SPATIAL_INDEX="NO") as target:
        for asset in (9007199254740993, None):
            point = {"type": "Point", "coordinates": (1.0, 2.0)}
            target.write({"geometry": point, "properties": {"asset": asset}})

    selected = read_flatgeobuf(path, options=FlatGeobufReadOptions(where="asset = 9007199254740993", backend=backend))
    nulls = read_flatgeobuf(path, options=FlatGeobufReadOptions(where="asset IS NULL", backend=backend))

    assert [feature.properties["asset"] for feature in selected.features] == [9007199254740993]
    assert len(nulls.features) == 1


PLACES = {"Fiji east": (178.4, -18.1), "Fiji west": (-179.5, -17.9), "London": (-0.1, -18.0)}


@pytest.fixture(params=["geoparquet", "fiona", "pyogrio"])
def read_places(request: pytest.FixtureRequest, tmp_path: Path) -> Callable[..., list[str]]:
    def read_names(**options: Any) -> list[str]:
        if request.param == "geoparquet":
            points = pa.array([struct.pack("<BIdd", 1, 1, *point) for point in PLACES.values()], pa.binary())
            sink = pa.BufferOutputStream()
            pq.write_table(pa.table({"name": list(PLACES), "geometry": points}), sink)
            result = read_geoparquet(sink.getvalue().to_pybytes(), options=GeoParquetReadOptions(**options))
        else:
            fiona = pytest.importorskip("fiona")
            pytest.importorskip(request.param)
            path = tmp_path / "places.fgb"
            schema = {"geometry": "Point", "properties": {"name": "str"}}
            with fiona.open(str(path), "w", driver="FlatGeobuf", crs="EPSG:4326", schema=schema) as target:
                for name, point in PLACES.items():
                    target.write({"geometry": {"type": "Point", "coordinates": point}, "properties": {"name": name}})
            result = read_flatgeobuf(path, options=FlatGeobufReadOptions(backend=request.param, **options))
        return sorted(feature.properties["name"] for feature in result.features)

    return read_names


def test_a_box_over_the_antimeridian_selects_both_of_its_sides(read_places: Callable[..., list[str]]) -> None:
    assert read_places(bbox=(177.0, -20.0, -178.0, -16.0)) == ["Fiji east", "Fiji west"]
    assert read_places(bbox=(-1.0, -20.0, 1.0, -16.0)) == ["London"]


@pytest.mark.parametrize(
    ("options", "message"),
    [
        ({"bbox": (-1.0, -16.0, 1.0, -20.0)}, "lower bounds must not exceed"),
        ({"bbox": (3.0, 0.0, 1.0, 2.0)}, "lower bounds must not exceed"),
        ({"bbox": (500000.0, 0.0, -500000.0, 1.0)}, "longitudes"),
        ({"bbox": (0.0, 0.0, 1.0)}, "must contain 4 values"),
        ({"max_features": -1}, "max_features"),
    ],
)
@pytest.mark.parametrize("options_type", [GeoParquetReadOptions, FlatGeobufReadOptions])
def test_options_that_no_file_can_answer_are_refused(options_type: Any, options: dict[str, Any], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        options_type(**options)


def test_a_requested_column_that_the_file_does_not_have_is_refused(read: Callable[..., Any]) -> None:
    with pytest.raises(ValueError, match="no column 'colour'"):
        read(columns=("objectid", "colour"))


@pytest.mark.parametrize("bbox", [(50.0, 50.0, 51.0, 51.0), (170.0, 50.0, -170.0, 51.0)])
@pytest.mark.parametrize("backend", ["fiona", "pyogrio"])
def test_a_box_without_rows_selects_nothing_in_an_indexed_file(
    tmp_path: Path, backend: str, bbox: tuple[float, float, float, float]
) -> None:
    fiona = pytest.importorskip("fiona")
    pytest.importorskip(backend)
    path = tmp_path / "indexed.fgb"
    schema = {"geometry": "Point", "properties": {"asset": "int64"}}
    with fiona.open(str(path), "w", driver="FlatGeobuf", crs="EPSG:4326", schema=schema, SPATIAL_INDEX="YES") as target:
        for asset in (9007199254740993, None):
            point = {"type": "Point", "coordinates": (1.0, 2.0)}
            target.write({"geometry": point, "properties": {"asset": asset}})

    result = read_flatgeobuf(path, options=FlatGeobufReadOptions(bbox=bbox, backend=backend))

    assert (result.features, result.total_count) == ((), 0)
