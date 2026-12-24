"""A FlatGeobuf file stores every attribute value as it is, and every reader returns the same rows."""

from __future__ import annotations

import json
import struct
import sys
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from honua_sdk.io import FlatGeobufReadOptions, FlatGeobufWriteOptions, read_flatgeobuf, write_flatgeobuf
from honua_sdk.models import QueryFeature

pytest.importorskip("geopandas")
pytest.importorskip("pyarrow")
np = pytest.importorskip("numpy")
pyogrio = pytest.importorskip("pyogrio")

LARGE = 9_007_199_254_740_993
backends = pytest.mark.parametrize("backend", ["pyogrio", "fiona"])


def _rows(name: str, values: list[Any]) -> list[QueryFeature]:
    return [
        QueryFeature(id=index, properties={name: value}, geometry={"type": "Point", "coordinates": [index, 0.0]})
        for index, value in enumerate(values)
    ]


def _column_from_gdal(path: Path) -> list[Any]:
    _, table = pyogrio.read_arrow(path)
    points = [value[5:13] for value in table.column("wkb_geometry").to_pylist()]
    order = sorted(range(len(points)), key=lambda row: struct.unpack("<d", points[row])[0])
    values = table.column("value").to_pylist()
    return [values[row] for row in order]


@backends
@pytest.mark.parametrize(
    "column",
    [
        ([LARGE, None], [LARGE, None]),
        ([True, None, False], [True, None, False]),
        ([5, None], [5, None]),
        ([1, 2.5], [1.0, 2.5]),
        ([2.75, 4, 9.9], [2.75, 4.0, 9.9]),
        ([None, 19, 19.2, float("nan")], [None, 19.0, 19.2, None]),
        ([Decimal("1.05"), Decimal(2)], [1.05, 2.0]),
        ([Decimal("0.12345678901234567890"), None], ["0.12345678901234567890", None]),
        ([LARGE, 0.5], [str(LARGE), "0.5"]),
        ([2**64 + 1, 1], [str(2**64 + 1), "1"]),
        ([1, "x"], ["1", "x"]),
        ([{"a": 1}, None], ['{"a": 1}', None]),
        ([None, None], [None, None]),
        ([np.datetime64("2020-01-02T03:04:05", "ns"), np.datetime64("NaT")], [datetime(2020, 1, 2, 3, 4, 5), None]),
        ([np.timedelta64(90, "s").astype("m8[ns]"), None], ["0:01:30", None]),
        ([datetime(2020, 1, 2, 3, 4, 5, 123000), None], [datetime(2020, 1, 2, 3, 4, 5, 123000), None]),
        ([datetime(2020, 1, 2, 3, 4, 5, 123456), None], ["2020-01-02T03:04:05.123456", None]),
        ([np.datetime64("2020-01-02T03:04:05.123456789", "ns")], ["2020-01-02T03:04:05.123456789"]),
        ([b"\x00\xff", None, bytearray(b"a")], [b"\x00\xff", None, b"a"]),
    ],
)
def test_a_column_is_stored_without_a_change(
    backend: str, column: tuple[list[Any], list[Any]], tmp_path: Path
) -> None:
    pytest.importorskip(backend)
    values, stored = column
    path = tmp_path / "out.fgb"
    options = FlatGeobufWriteOptions(backend=backend, spatial_index=False)  # type: ignore[arg-type]

    assert write_flatgeobuf(_rows("value", values), path, options=options) == len(values)

    read_back = _column_from_gdal(path)
    assert read_back == stored
    assert [type(value) for value in read_back] == [type(value) for value in stored]


@backends
def test_a_property_called_geometry_does_not_replace_the_shape(backend: str, tmp_path: Path) -> None:
    pytest.importorskip(backend)
    path = tmp_path / "out.fgb"

    write_flatgeobuf(_rows("geometry", ["round"]), path, options=FlatGeobufWriteOptions(backend=backend))  # type: ignore[arg-type]

    frame = pyogrio.read_info(path)
    assert (list(frame["fields"]), frame["geometry_type"]) == (["geometry"], "Point")


@pytest.fixture
def parcels(tmp_path: Path) -> Path:
    pa = pytest.importorskip("pyarrow")
    shapely = pytest.importorskip("shapely")
    path = tmp_path / "parcels.fgb"
    columns = {
        "number": pa.array([10, None, 30, 40, 50], pa.int64()),
        "vacant": pa.array([True, None, False, True, None], pa.bool_()),
        "area": pa.array([1.5, None, 3.0, 4.5, None], pa.float64()),
        "owner": pa.array(["a", None, "c", "d", "e"], pa.string()),
        "geometry": pa.array([shapely.to_wkb(shapely.Point(x, 0)) for x in range(5)], pa.binary()),
    }
    pyogrio.write_arrow(
        pa.table(columns), path, driver="FlatGeobuf", geometry_name="geometry", geometry_type="Point", crs="EPSG:4326"
    )
    return path


@backends
def test_a_missing_value_is_none_and_leaves_its_column_as_it_is(backend: str, parcels: Path) -> None:
    pytest.importorskip(backend)
    result = read_flatgeobuf(parcels, options=FlatGeobufReadOptions(backend=backend))  # type: ignore[arg-type]
    rows = sorted((feature for feature in result.features), key=lambda feature: feature.geometry["coordinates"][0])

    assert [row.properties["number"] for row in rows] == [10, None, 30, 40, 50]
    assert [row.properties["vacant"] for row in rows] == [True, None, False, True, None]
    assert [row.properties["area"] for row in rows] == [1.5, None, 3.0, 4.5, None]
    assert [row.properties["owner"] for row in rows] == ["a", None, "c", "d", "e"]
    assert type(rows[0].properties["number"]) is int
    assert type(rows[0].properties["vacant"]) is bool
    json.dumps([dict(row.properties) for row in rows], allow_nan=False)


def test_a_feature_has_one_id_in_every_read(parcels: Path) -> None:
    pytest.importorskip("fiona")

    def ids(**options: Any) -> dict[Any, Any]:
        result = read_flatgeobuf(parcels, options=FlatGeobufReadOptions(**options))
        return {feature.geometry["coordinates"][0]: feature.id for feature in result.features}

    everything = ids(backend="pyogrio")
    assert sorted(everything.values()) == [0, 1, 2, 3, 4]
    for backend in ("pyogrio", "fiona"):
        for box in ((-1, -1, 1.5, 1), (2.5, -1, 9, 1)):
            part = ids(backend=backend, bbox=box)
            assert part == {x: everything[x] for x in part}
            assert part


@backends
def test_an_id_stays_when_large_integers_are_read_exactly(backend: str, tmp_path: Path) -> None:
    pytest.importorskip("fiona")
    path = tmp_path / "large.fgb"
    write_flatgeobuf(_rows("value", [LARGE, None, LARGE + 2, 1]), path)
    whole = read_flatgeobuf(path, options=FlatGeobufReadOptions(backend="fiona"))
    expected = {feature.properties["value"]: feature.id for feature in whole.features}

    for box in ((-0.5, -1, 1.5, 1), (0.5, -1, 9, 1)):
        part = read_flatgeobuf(path, options=FlatGeobufReadOptions(backend=backend, bbox=box))  # type: ignore[arg-type]
        assert {f.properties["value"]: f.id for f in part.features}.items() <= expected.items()
        assert part.features


def _geometry(kind: str, *height: float) -> dict[str, Any]:
    ring = [[0.0, 0.0, *height], [1.0, 0.0, *height], [1.0, 1.0, *height], [0.0, 0.0, *height]]
    coordinates = {"Point": [1.0, 2.0, *height], "Polygon": [ring], "MultiPolygon": [[ring]]}
    return {"type": kind, "coordinates": coordinates[kind]}


@backends
@pytest.mark.parametrize(
    "geometries",
    [
        [_geometry("Point"), _geometry("Polygon"), _geometry("MultiPolygon")],
        [_geometry("Point", 3.0)],
        [_geometry("MultiPolygon", 3.0)],
    ],
    ids=["several types", "point with height", "polygons with heights"],
)
def test_geometries_are_kept(backend: str, geometries: list[dict[str, Any]], tmp_path: Path) -> None:
    pytest.importorskip(backend)
    rows = [QueryFeature(id=1, properties={"value": 1}, geometry=geometry) for geometry in geometries]
    write_flatgeobuf(rows, tmp_path / "out.fgb", options=FlatGeobufWriteOptions(backend=backend))  # type: ignore[arg-type]
    read = read_flatgeobuf(tmp_path / "out.fgb").features
    assert sorted(str(row.geometry_shape) for row in read) == sorted(str(row.geometry_shape) for row in rows)


@backends
@pytest.mark.parametrize("other", [_geometry("Point"), _geometry("Polygon", 3.0)], ids=["no height", "other type"])
def test_heights_that_the_file_would_drop_are_refused(backend: str, other: dict[str, Any], tmp_path: Path) -> None:
    pytest.importorskip(backend)
    rows = [QueryFeature(id=1, properties={}, geometry=shape) for shape in (_geometry("Point", 3.0), other)]
    with pytest.raises(ValueError, match="same type"):
        write_flatgeobuf(rows, tmp_path / "out.fgb", options=FlatGeobufWriteOptions(backend=backend))  # type: ignore[arg-type]


@backends
def test_a_signaling_nan_is_a_missing_value(backend: str, tmp_path: Path) -> None:
    pytest.importorskip(backend)
    write_flatgeobuf(_rows("value", [Decimal("sNaN"), 1]), tmp_path / "out.fgb", options=FlatGeobufWriteOptions(backend=backend))  # type: ignore[arg-type]
    assert _column_from_gdal(tmp_path / "out.fgb") == [None, 1]


@pytest.mark.parametrize(
    "options",
    [{"backend": name, "spatial_index": is_indexed} for name in ("pyogrio", "fiona") for is_indexed in (True, False)],
    ids=["pyogrio, index", "pyogrio", "fiona, index", "fiona"],
)
@pytest.mark.parametrize("missing", [None, {"type": "Polygon", "coordinates": []}], ids=["none", "empty"])
def test_a_feature_without_a_shape_is_kept(
    options: dict[str, Any], missing: dict[str, Any] | None, tmp_path: Path
) -> None:
    pytest.importorskip("fiona")
    shapes = [_geometry("Polygon"), missing]
    rows = [QueryFeature(id=n, properties={"value": None if n else LARGE}, geometry=shape) for n, shape in enumerate(shapes)]

    write_flatgeobuf(rows, tmp_path / "out.fgb", options=FlatGeobufWriteOptions(**options))

    for reader in ("pyogrio", "fiona"):
        read = read_flatgeobuf(tmp_path / "out.fgb", options=FlatGeobufReadOptions(backend=reader)).features  # type: ignore[arg-type]
        assert [(row.properties["value"], row.geometry is None) for row in read] == [(LARGE, False), (None, True)]


@backends
def test_a_property_called_geometry_is_read(backend: str, tmp_path: Path) -> None:
    pytest.importorskip(backend)
    path = tmp_path / "out.fgb"
    shapes = [{"type": "Point", "coordinates": [x, 0.0]} for x in (0.0, 1.0, 2.0)]
    rows = [QueryFeature(id=1, properties={"geometry": LARGE + x, "name": "a"}, geometry=shape) for x, shape in enumerate(shapes)]
    rows.append(QueryFeature(id=1, properties={"geometry": None, "name": "b"}, geometry=None))
    write_flatgeobuf(rows, path)

    def read(**options: Any) -> list[tuple[dict[str, Any], float | None]]:
        found = read_flatgeobuf(path, options=FlatGeobufReadOptions(backend=backend, **options)).features  # type: ignore[arg-type]
        return [(dict(row.properties), row.geometry and row.geometry["coordinates"][0]) for row in found]

    assert [(row["geometry"], x) for row, x in read()] == [(LARGE, 0.0), (LARGE + 1, 1.0), (LARGE + 2, 2.0), (None, None)]
    assert read(bbox=(1.5, -1, 9, 1)) == [({"geometry": LARGE + 2, "name": "a"}, 2.0)]
    assert read(bbox=(1.5, -1, 9, 1), columns=("name",)) == [({"name": "a"}, 2.0)]
    assert read(bbox=(50, 50, 51, 51)) == []


def test_bytes_need_pyarrow_with_pyogrio(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setitem(sys.modules, "pyarrow", None)
    with pytest.raises(ImportError, match="honua-sdk\\[arrow\\]"):
        write_flatgeobuf(_rows("value", [b"a"]), tmp_path / "out.fgb", options=FlatGeobufWriteOptions(backend="pyogrio"))
