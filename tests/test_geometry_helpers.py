"""Tests for optional honua_sdk.geometry helpers (bbox_of, transform_bbox, to_crs)."""

from __future__ import annotations

import importlib
import math
import types
from typing import Any

import pytest

from honua_sdk.geometry import bbox_of, to_crs, transform_bbox
from honua_sdk.models import Feature, QueryFeature


def _block_modules(monkeypatch: pytest.MonkeyPatch, blocked: set[str]) -> None:
    real_import_module = importlib.import_module

    def _fake_import_module(name: str, package: str | None = None) -> Any:
        if name.split(".", 1)[0] in blocked:
            raise ImportError(f"missing {name}")
        return real_import_module(name, package)

    monkeypatch.setattr(importlib, "import_module", _fake_import_module)


def test_geometry_helpers_raise_clear_import_error_when_deps_absent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _block_modules(monkeypatch, {"shapely"})
    with pytest.raises(ImportError, match=r"honua-sdk\[geometry\]"):
        bbox_of({"type": "Point", "coordinates": [1.0, 2.0]})
    with pytest.raises(ImportError, match=r"honua-sdk\[geometry\]"):
        to_crs({"type": "Point", "coordinates": [1.0, 2.0]}, 4326, 3857)

    _block_modules(monkeypatch, {"pyproj"})
    with pytest.raises(ImportError, match=r"honua-sdk\[geometry\]"):
        transform_bbox((-122.5, 37.7, -122.3, 37.8), 4326, 3857)


def test_geometry_helpers_work_with_fake_modules_without_optional_deps(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _FakeBaseGeom:
        def __init__(self, coords: list[tuple[float, ...]], *, is_empty: bool = False) -> None:
            self._coords = coords
            self.is_empty = is_empty
            self.has_z = bool(coords and len(coords[0]) >= 3)

        @property
        def bounds(self) -> tuple[float, float, float, float]:
            xs = [c[0] for c in self._coords]
            ys = [c[1] for c in self._coords]
            return (min(xs), min(ys), max(xs), max(ys))

    class _FakeCoords:
        def __init__(self, rows: list[tuple[float, ...]]) -> None:
            self._rows = rows
            self.shape = (len(rows), len(rows[0]) if rows else 0)

        def __getitem__(self, key: tuple[slice, int]) -> list[float]:
            _, col = key
            return [r[col] for r in self._rows]

    fake_shapely = types.ModuleType("shapely")
    fake_shapely_geom = types.ModuleType("shapely.geometry")
    fake_shapely_base = types.SimpleNamespace(BaseGeometry=_FakeBaseGeom)
    fake_shapely_geom.base = fake_shapely_base  # type: ignore[attr-defined]
    fake_shapely_geom.shape = lambda geo: _FakeBaseGeom([tuple(geo["coordinates"])])  # type: ignore[attr-defined]
    fake_shapely_geom.GeometryCollection = lambda parts: _FakeBaseGeom(  # type: ignore[attr-defined]
        [c for p in parts for c in p._coords], is_empty=not parts
    )
    fake_shapely.transform = lambda g, fn, include_z=False: _FakeBaseGeom(fn(_FakeCoords(g._coords)))  # type: ignore[attr-defined]

    fake_numpy = types.ModuleType("numpy")
    fake_numpy.column_stack = lambda cols: list(zip(*cols, strict=True))  # type: ignore[attr-defined]

    class _FakeCRS:
        def __init__(self, value: Any) -> None:
            self.value = str(value)

        @classmethod
        def from_user_input(cls, value: Any) -> _FakeCRS:
            return cls(value)

        def __eq__(self, other: object) -> bool:
            return isinstance(other, _FakeCRS) and self.value == other.value

        def __hash__(self) -> int:
            return hash(self.value)

    class _FakeTransformer:
        @classmethod
        def from_crs(cls, src: Any, dst: Any, *, always_xy: bool = False) -> _FakeTransformer:
            assert always_xy is True
            return cls()

        def transform_bounds(self, *bounds: float, direction: str = "FORWARD") -> tuple[float, float, float, float]:
            assert direction == "FORWARD"
            minx, miny, maxx, maxy = bounds
            return (minx * 2.0, miny * 2.0, maxx * 2.0, maxy * 2.0)

        def transform(self, *args: list[float], direction: str = "FORWARD") -> tuple[list[float], ...]:
            assert direction == "FORWARD"
            if len(args) == 3:
                return ([x * 2.0 for x in args[0]], [y * 2.0 for y in args[1]], list(args[2]))
            return ([x * 2.0 for x in args[0]], [y * 2.0 for y in args[1]])

    fake_pyproj = types.ModuleType("pyproj")
    fake_pyproj.CRS = _FakeCRS  # type: ignore[attr-defined]
    fake_pyproj.Transformer = _FakeTransformer  # type: ignore[attr-defined]

    real_import_module = importlib.import_module
    fakes = {
        "shapely": fake_shapely,
        "shapely.geometry": fake_shapely_geom,
        "numpy": fake_numpy,
        "pyproj": fake_pyproj,
    }
    monkeypatch.setattr(importlib, "import_module", lambda n, p=None: fakes[n] if n in fakes else real_import_module(n, p))

    assert bbox_of({"type": "Point", "coordinates": [3.0, 4.0]}) == (3.0, 4.0, 3.0, 4.0)
    assert transform_bbox((1.0, 2.0, 3.0, 4.0), 4326, 3857) == (2.0, 4.0, 6.0, 8.0)
    assert transform_bbox((1.0, 2.0, 3.0, 4.0), 4326, 4326) == (1.0, 2.0, 3.0, 4.0)
    out2d = to_crs({"type": "Point", "coordinates": [1.0, 2.0]}, 4326, 3857)
    assert out2d.bounds == (2.0, 4.0, 2.0, 4.0)
    out3d = to_crs({"type": "Point", "coordinates": [1.0, 2.0, 9.0]}, 4326, 3857)
    assert out3d._coords == [(2.0, 4.0, 9.0)]


def test_bbox_of_real_shapely_and_honua_models() -> None:
    shapely_geom = pytest.importorskip("shapely.geometry")

    poly = shapely_geom.Polygon([(-122.5, 37.7), (-122.3, 37.7), (-122.3, 37.8), (-122.5, 37.8)])
    assert bbox_of(poly) == pytest.approx((-122.5, 37.7, -122.3, 37.8))

    # GeoJSON geometry, Feature, and FeatureCollection
    assert bbox_of({"type": "LineString", "coordinates": [[0, 1], [4, 5]]}) == (0.0, 1.0, 4.0, 5.0)
    assert bbox_of({"type": "Feature", "geometry": {"type": "Point", "coordinates": [10, 20]}}) == (
        10.0,
        20.0,
        10.0,
        20.0,
    )
    fc = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "geometry": {"type": "Point", "coordinates": [-5, 1]}},
            {"type": "Feature", "geometry": None},
            {"type": "Feature", "geometry": {"type": "Point", "coordinates": [7, 9]}},
        ],
    }
    assert bbox_of(fc) == (-5.0, 1.0, 7.0, 9.0)

    # GeoServices JSON dict + Honua Feature / QueryFeature (__geo_interface__)
    assert bbox_of({"x": -157.85, "y": 21.3}) == (-157.85, 21.3, -157.85, 21.3)
    feat = Feature(attributes={"id": 1}, geometry={"x": 2.0, "y": 3.0})
    assert bbox_of(feat) == (2.0, 3.0, 2.0, 3.0)
    qfeat = QueryFeature(
        id=2,
        properties={"name": "parcel"},
        geometry={"rings": [[[0, 0], [0, 2], [3, 2], [3, 0], [0, 0]]]},
    )
    assert bbox_of(qfeat) == (0.0, 0.0, 3.0, 2.0)

    with pytest.raises(ValueError, match="empty"):
        bbox_of(shapely_geom.Point())
    with pytest.raises(ValueError, match="empty"):
        bbox_of({"type": "FeatureCollection", "features": []})
    with pytest.raises(ValueError, match="None"):
        bbox_of(None)
    with pytest.raises(ValueError, match="Feature"):
        bbox_of({"type": "Feature", "geometry": None})
    with pytest.raises(ValueError, match="empty or unrecognized"):
        bbox_of({"foo": "bar"})
    with pytest.raises(TypeError, match="Unsupported geometry"):
        bbox_of(12345)


def test_transform_bbox_real_pyproj_and_validation() -> None:
    pyproj = pytest.importorskip("pyproj")

    bbox_4326 = (-122.5, 37.7, -122.3, 37.8)
    bbox_3857 = transform_bbox(bbox_4326, 4326, "EPSG:3857")
    assert bbox_3857[0] == pytest.approx(-13636637.622176, rel=1e-6)
    assert bbox_3857[1] == pytest.approx(4537132.130043, rel=1e-6)
    assert bbox_3857[2] == pytest.approx(-13614373.724017, rel=1e-6)
    assert bbox_3857[3] == pytest.approx(4551210.919692, rel=1e-6)

    roundtrip = transform_bbox(bbox_3857, pyproj.CRS.from_epsg(3857), 4326)
    assert roundtrip == pytest.approx(bbox_4326, abs=1e-6)

    # Same-CRS identity avoids drift
    assert transform_bbox(bbox_4326, 4326, "EPSG:4326") == bbox_4326

    for bad_bbox in [(1.0, 2.0, 3.0), "1234", (True, 0, 1, 1), (math.nan, 0, 1, 1), (5, 0, 1, 1), (0, 5, 1, 1)]:
        with pytest.raises(ValueError):
            transform_bbox(bad_bbox, 4326, 3857)  # type: ignore[arg-type]

    for bad_crs in [None, True, "", "   "]:
        with pytest.raises(ValueError):
            transform_bbox(bbox_4326, bad_crs, 3857)


def test_to_crs_real_shapely_and_pyproj() -> None:
    pytest.importorskip("pyproj")
    shapely_geom = pytest.importorskip("shapely.geometry")

    pt2d = shapely_geom.Point(-122.4194, 37.7749)
    pt_3857 = to_crs(pt2d, 4326, 3857)
    assert pt_3857.x == pytest.approx(-13627665.271218, rel=1e-6)
    assert pt_3857.y == pytest.approx(4547675.354341, rel=1e-6)
    assert pt_3857.has_z is False

    # 3D geometry preserves Z
    pt3d = shapely_geom.Point(-122.4194, 37.7749, 42.5)
    pt3d_3857 = to_crs(pt3d, "EPSG:4326", "EPSG:3857")
    assert pt3d_3857.has_z is True
    assert pt3d_3857.z == pytest.approx(42.5)

    # Accepts GeoJSON / GeoServices dicts and __geo_interface__ objects
    from_dict = to_crs({"x": -122.4194, "y": 37.7749}, 4326, 3857)
    assert from_dict.x == pytest.approx(pt_3857.x, rel=1e-6)
    feat = Feature(attributes={"id": 1}, geometry={"x": -122.4194, "y": 37.7749})
    from_feat = to_crs(feat, 4326, 3857)
    assert from_feat.y == pytest.approx(pt_3857.y, rel=1e-6)

    # Same-CRS and empty geometry are no-ops
    assert to_crs(pt2d, 4326, "EPSG:4326") is pt2d
    empty = shapely_geom.Point()
    assert to_crs(empty, 4326, 3857) is empty
