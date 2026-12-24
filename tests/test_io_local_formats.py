"""Unit tests for local geospatial CSV and FlatGeobuf I/O helpers."""

from __future__ import annotations

import importlib
import io
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any, ClassVar

import pytest

from honua_sdk.io import (
    CsvReadOptions,
    CsvWriteOptions,
    FlatGeobufReadOptions,
    FlatGeobufWriteOptions,
    read_csv_features,
    read_flatgeobuf,
    write_csv_features,
    write_flatgeobuf,
)
from honua_sdk.io._wkt import geojson_to_wkt, wkt_to_geojson
from honua_sdk.models import Feature, FeatureSet, QueryFeature


def test_wkt_geojson_round_trips_all_geometry_types() -> None:
    samples = [
        ("POINT (-157.8583 21.3069)", {"type": "Point", "coordinates": [-157.8583, 21.3069]}),
        ("SRID=4326;POINT Z (-157.85 21.3 10.5)", {"type": "Point", "coordinates": [-157.85, 21.3, 10.5]}),
        ("LINESTRING (0 0, 1 1, 2 0)", {"type": "LineString", "coordinates": [[0.0, 0.0], [1.0, 1.0], [2.0, 0.0]]}),
        (
            "POLYGON ((0 0, 10 0, 10 10, 0 10, 0 0), (2 2, 4 2, 4 4, 2 4, 2 2))",
            {
                "type": "Polygon",
                "coordinates": [
                    [[0.0, 0.0], [10.0, 0.0], [10.0, 10.0], [0.0, 10.0], [0.0, 0.0]],
                    [[2.0, 2.0], [4.0, 2.0], [4.0, 4.0], [2.0, 4.0], [2.0, 2.0]],
                ],
            },
        ),
        ("MULTIPOINT ((1 2), (3 4))", {"type": "MultiPoint", "coordinates": [[1.0, 2.0], [3.0, 4.0]]}),
        ("MULTIPOINT (1 2, 3 4)", {"type": "MultiPoint", "coordinates": [[1.0, 2.0], [3.0, 4.0]]}),
        (
            "MULTILINESTRING ((0 0, 1 1), (2 2, 3 3))",
            {"type": "MultiLineString", "coordinates": [[[0.0, 0.0], [1.0, 1.0]], [[2.0, 2.0], [3.0, 3.0]]]},
        ),
        (
            "MULTIPOLYGON (((0 0, 1 0, 1 1, 0 0)), ((2 2, 3 2, 3 3, 2 2)))",
            {
                "type": "MultiPolygon",
                "coordinates": [
                    [[[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 0.0]]],
                    [[[2.0, 2.0], [3.0, 2.0], [3.0, 3.0], [2.0, 2.0]]],
                ],
            },
        ),
        (
            "GEOMETRYCOLLECTION (POINT (1 2), LINESTRING (0 0, 1 1))",
            {
                "type": "GeometryCollection",
                "geometries": [
                    {"type": "Point", "coordinates": [1.0, 2.0]},
                    {"type": "LineString", "coordinates": [[0.0, 0.0], [1.0, 1.0]]},
                ],
            },
        ),
    ]
    for wkt_text, expected in samples:
        parsed = wkt_to_geojson(wkt_text)
        assert parsed == expected
        serialized = geojson_to_wkt(parsed)
        assert wkt_to_geojson(serialized) == expected

    assert wkt_to_geojson("POINT EMPTY") is None
    assert wkt_to_geojson("   ") is None
    assert wkt_to_geojson("POINT M (1 2 99)") == {"type": "Point", "coordinates": [1.0, 2.0]}
    assert wkt_to_geojson("POINT ZM (1 2 10 99)") == {"type": "Point", "coordinates": [1.0, 2.0, 10.0]}
    assert geojson_to_wkt(None) == ""
    with pytest.raises(ValueError, match="Unsupported or invalid WKT"):
        wkt_to_geojson("NOTAGEOM (1 2)")
    with pytest.raises(ValueError, match="Unbalanced parentheses"):
        wkt_to_geojson("POLYGON ((0 0, 1 0, 1 1)")
    with pytest.raises(ValueError, match="Unsupported GeoJSON geometry type"):
        geojson_to_wkt({"type": "Triangle", "coordinates": []})


def test_nested_geometry_collection_extent_and_csv_column_collisions(tmp_path: Path) -> None:
    nested_csv = io.StringIO('name,wkt\nN1,"GEOMETRYCOLLECTION (GEOMETRYCOLLECTION (POINT (12 34)))"\n')
    res = read_csv_features(nested_csv)
    assert res.extent == {"xmin": 12.0, "ymin": 34.0, "xmax": 12.0, "ymax": 34.0}

    colliding = [QueryFeature(id=1, properties={"wkt": "keep-me", "latitude": "keep-lat"}, geometry={"type": "Point", "coordinates": [1.0, 2.0]})]
    out_file = tmp_path / "should_not_exist.csv"
    with pytest.raises(ValueError, match="collide"):
        write_csv_features(colliding, out_file)
    assert not out_file.exists()

    with pytest.raises(ValueError, match="collide"):
        write_csv_features(colliding, io.StringIO(), options=CsvWriteOptions(geometry_mode="latlon"))


def test_csv_read_and_write_latlon_and_wkt(tmp_path: Path) -> None:
    csv_path = tmp_path / "stations.csv"
    csv_path.write_text(
        "station_id,name,lat,lon\n"
        "S1,Honolulu,21.3069,-157.8583\n"
        "S2,Hilo,19.7241,-155.0868\n"
        "S3,NoGeom,,\n",
        encoding="utf-8",
    )

    result = read_csv_features(csv_path, options=CsvReadOptions(id_column="station_id"))
    assert result.total_count == 3
    assert result.protocol == "local-csv"
    assert result.features[0].id == "S1"
    assert result.features[0].properties == {"station_id": "S1", "name": "Honolulu"}
    assert result.features[0].geometry == {"type": "Point", "coordinates": [-157.8583, 21.3069]}
    assert result.features[2].geometry is None
    assert result.extent == {"xmin": -157.8583, "ymin": 19.7241, "xmax": -155.0868, "ymax": 21.3069}

    # Round-trip to WKT CSV file
    wkt_path = tmp_path / "stations_wkt.csv"
    written = write_csv_features(result, wkt_path)
    assert written == 3
    reread = read_csv_features(wkt_path)
    assert reread.features[0].geometry == {"type": "Point", "coordinates": [-157.8583, 21.3069]}
    assert reread.features[2].geometry is None

    # Round-trip to lat/lon CSV stream
    stream = io.StringIO()
    written_ll = write_csv_features(
        result,
        stream,
        options=CsvWriteOptions(geometry_mode="latlon", lat_column="y", lon_column="x"),
    )
    assert written_ll == 3
    stream.seek(0)
    reread_ll = read_csv_features(stream)
    assert reread_ll.features[1].geometry == {"type": "Point", "coordinates": [-155.0868, 19.7241]}

    # Geometry mode "none"
    plain_stream = io.StringIO()
    assert write_csv_features(result, plain_stream, options=CsvWriteOptions(geometry_mode="none")) == 3
    assert "wkt" not in plain_stream.getvalue()


def test_csv_accepts_feature_set_and_geojson_feature_collection() -> None:
    feature_set = FeatureSet(
        features=(
            Feature(
                attributes={"OBJECTID": 1, "label": "Parcel A"},
                geometry={"x": -122.4, "y": 37.8},
            ),
        )
    )
    buf = io.StringIO()
    assert write_csv_features(feature_set, buf) == 1
    buf.seek(0)
    res = read_csv_features(buf)
    assert res.features[0].geometry == {"type": "Point", "coordinates": [-122.4, 37.8]}

    fc = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "id": "f1",
                "properties": {"city": "Kona"},
                "geometry": {"type": "Point", "coordinates": [-155.99, 19.64]},
            }
        ],
    }
    buf2 = io.StringIO()
    assert write_csv_features(fc, buf2, options=CsvWriteOptions(geometry_mode="latlon")) == 1
    buf2.seek(0)
    res2 = read_csv_features(buf2)
    assert res2.features[0].properties == {"city": "Kona"}
    assert res2.features[0].geometry == {"type": "Point", "coordinates": [-155.99, 19.64]}


def test_csv_validation_errors() -> None:
    with pytest.raises(ValueError, match="was not found"):
        read_csv_features(io.StringIO("a,b\n1,2\n"), options=CsvReadOptions(wkt_column="missing"))
    with pytest.raises(ValueError, match="Both lat_column and lon_column"):
        read_csv_features(io.StringIO("name,lat\nA,21.3\n"), options=CsvReadOptions(lat_column="lat"))
    with pytest.raises(TypeError, match="Unsupported feature collection"):
        write_csv_features(12345, io.StringIO())  # type: ignore[arg-type]


def test_flatgeobuf_missing_deps_raise_clear_install_hint(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    real_import = importlib.import_module

    def _block_fgb(name: str, package: str | None = None) -> Any:
        if name in {"pyogrio", "fiona"}:
            raise ImportError(f"No module named {name!r}")
        return real_import(name, package)

    monkeypatch.setattr(importlib, "import_module", _block_fgb)
    fgb_path = tmp_path / "parcels.fgb"

    with pytest.raises(ImportError, match="pip install pyogrio"):
        read_flatgeobuf(fgb_path)
    with pytest.raises(ImportError, match="pip install pyogrio"):
        read_flatgeobuf(fgb_path, options=FlatGeobufReadOptions(backend="pyogrio"))
    with pytest.raises(ImportError, match="pip install fiona"):
        read_flatgeobuf(fgb_path, options=FlatGeobufReadOptions(backend="fiona"))
    with pytest.raises(ImportError, match="pip install pyogrio"):
        write_flatgeobuf([], fgb_path)


class _FakeFionaCollection:
    crs_wkt = "EPSG:4326"

    def __init__(self, records: list[dict[str, Any]], open_calls: list[dict[str, Any]], written: list[dict[str, Any]]) -> None:
        self.schema = {"geometry": "Point", "properties": {}}
        self._records = records
        self._open_calls = open_calls
        self._written = written

    def __iter__(self) -> Any:
        return iter(self._records)

    def filter(self, *, bbox: Any) -> Any:
        self._open_calls.append({"bbox": bbox})
        return iter(self._records)

    def write(self, rec: dict[str, Any]) -> None:
        self._written.append(rec)


def _install_fake_fiona(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    written_records: list[dict[str, Any]] = []
    open_calls: list[dict[str, Any]] = []
    sample_records = [
        {"id": "1", "properties": {"name": "A", "score": 9.5, "extra": "drop"}, "geometry": {"type": "Point", "coordinates": [-157.8, 21.3]}},
        {"id": "2", "properties": {"name": "B", "score": 8.0, "extra": "drop"}, "geometry": {"type": "Point", "coordinates": [-155.1, 19.7]}},
    ]

    @contextmanager
    def _fake_open(path: str, mode: str = "r", **kwargs: Any) -> Any:
        open_calls.append({"path": path, "mode": mode, **kwargs})
        yield _FakeFionaCollection([] if mode == "w" else sample_records, open_calls, written_records)

    fake_fiona = SimpleNamespace(open=_fake_open)
    real_import = importlib.import_module

    def _import_fiona(name: str, package: str | None = None) -> Any:
        if name == "fiona":
            return fake_fiona
        if name == "pyogrio":
            raise ImportError("no pyogrio")
        return real_import(name, package)

    monkeypatch.setattr(importlib, "import_module", _import_fiona)
    return open_calls, written_records


def test_flatgeobuf_fiona_backend_read_and_write(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    open_calls, written_records = _install_fake_fiona(monkeypatch)
    fgb_path = tmp_path / "sample.fgb"

    result = read_flatgeobuf(
        fgb_path,
        options=FlatGeobufReadOptions(bbox=(-158.0, 19.0, -154.0, 22.0), columns=("name", "score"), max_features=1),
    )
    assert result.total_count == 1
    assert result.protocol == "local-flatgeobuf"
    assert result.features[0].properties == {"name": "A", "score": 9.5}
    assert result.extent == {"xmin": -157.8, "ymin": 21.3, "xmax": -157.8, "ymax": 21.3}

    count = write_flatgeobuf(
        [
            QueryFeature(
                id=1,
                properties={"name": "A", "active": True, "count": 4, "area": 12.5},
                geometry={"type": "Point", "coordinates": [-157.8, 21.3]},
            )
        ],
        fgb_path,
        options=FlatGeobufWriteOptions(backend="fiona", spatial_index=False),
    )
    assert count == 1
    assert len(written_records) == 1
    assert open_calls[-1]["SPATIAL_INDEX"] == "NO"
    assert open_calls[-1]["schema"]["properties"] == {"name": "str", "active": "bool", "count": "int", "area": "float"}


class _FakeGeom:
    @property
    def __geo_interface__(self) -> dict[str, Any]:
        return {"type": "Point", "coordinates": [-157.85, 21.31]}


class _FakeDataFrame:
    crs = "EPSG:4326"
    _geometry_column_name = "geometry"

    index = (0,)
    columns: ClassVar[dict[str, list[Any]]] = {"name": ["Oahu"], "geometry": [_FakeGeom()]}

    def __getitem__(self, name: str) -> list[Any]:
        return self.columns[name]

    def items(self) -> Any:
        return self.columns.items()


def test_flatgeobuf_pyogrio_backend_read_and_write(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    captured_write: dict[str, Any] = {}

    fake_pyogrio = SimpleNamespace(
        read_dataframe=lambda path, **kw: _FakeDataFrame(),
        read_info=lambda path: {"fields": ["name"], "dtypes": ["object"]},
        write_dataframe=lambda gdf, path, **kw: captured_write.update({"gdf": gdf, "path": path, **kw}),
    )
    fake_geopandas = SimpleNamespace(
        GeoDataFrame=lambda frame, geometry, crs: SimpleNamespace(frame=frame, geometry=geometry, crs=crs)
    )
    real_import = importlib.import_module

    def _import_pyogrio(name: str, package: str | None = None) -> Any:
        if name == "pyogrio":
            return fake_pyogrio
        if name == "geopandas":
            return fake_geopandas
        return real_import(name, package)

    monkeypatch.setattr(importlib, "import_module", _import_pyogrio)
    fgb_path = tmp_path / "pyogrio.fgb"

    result = read_flatgeobuf(
        fgb_path,
        options=FlatGeobufReadOptions(bbox=(-158.0, 21.0, -157.0, 22.0), columns=("name",), max_features=5, backend="pyogrio"),
    )
    assert result.total_count == 1
    assert result.features[0].properties == {"name": "Oahu"}
    assert result.features[0].geometry == {"type": "Point", "coordinates": [-157.85, 21.31]}

    # Missing geopandas when writing via pyogrio raises clear hint
    def _import_no_gpd(name: str, package: str | None = None) -> Any:
        if name == "pyogrio":
            return fake_pyogrio
        if name == "geopandas":
            raise ImportError("no geopandas")
        return real_import(name, package)

    monkeypatch.setattr(importlib, "import_module", _import_no_gpd)
    with pytest.raises(ImportError, match="honua-sdk\\[geopandas\\]"):
        write_flatgeobuf(result, fgb_path, options=FlatGeobufWriteOptions(backend="pyogrio"))

    pytest.importorskip("pandas")
    pytest.importorskip("shapely")
    monkeypatch.setattr(importlib, "import_module", _import_pyogrio)
    written = write_flatgeobuf(result, fgb_path, options=FlatGeobufWriteOptions(backend="pyogrio"))
    assert written == 1
    assert captured_write["gdf"].crs == "EPSG:4326"
    assert captured_write["driver"] == "FlatGeobuf"
    assert captured_write["layer_options"] == {"SPATIAL_INDEX": "YES"}
