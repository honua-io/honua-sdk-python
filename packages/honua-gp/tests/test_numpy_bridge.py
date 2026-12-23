"""Tests for ``da.FeatureClassToNumPyArray`` and ``da.TableToNumPyArray``."""

from __future__ import annotations

import builtins
import json
import math
import os
import sys
import types
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

import honua_gp
from _promoted_fakes import NamedLayersClient
from honua_gp._output_artifact import OutputArtifact
from honua_gp._session import LayerAlias


@pytest.fixture(autouse=True)
def _workspace(_reset_session: None) -> None:
    honua_gp.env.workspace = "honua://services/test_service"


@dataclass(frozen=True)
class _FakeFeature:
    id: int
    properties: dict[str, Any]
    geometry: dict[str, Any] | None = None


@dataclass(frozen=True)
class _FakeField:
    name: str
    type: str


@dataclass(frozen=True)
class _FakeSchema:
    object_id_field: str
    fields: tuple[_FakeField, ...]


class _FakeNumpyArray:
    """Minimal structured-array stand-in for environments without numpy installed."""

    def __init__(self, rows: list[tuple[Any, ...]], dtype: list[tuple[str, Any]]) -> None:
        self._rows = list(rows)
        self.dtype = dtype
        self._names = [name for name, _ in dtype]

    def __len__(self) -> int:
        return len(self._rows)

    def __getitem__(self, key: str | int) -> Any:
        if isinstance(key, str):
            idx = self._names.index(key)
            return [row[idx] for row in self._rows]
        return self._rows[key]


def _install_fake_numpy(monkeypatch: pytest.MonkeyPatch) -> None:
    module = types.ModuleType("numpy")
    module.dtype = lambda spec: list(spec)  # type: ignore[attr-defined]
    module.empty = lambda _n, dtype: _FakeNumpyArray([], dtype)  # type: ignore[attr-defined]
    module.array = lambda rows, dtype: _FakeNumpyArray(list(rows), dtype)  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "numpy", module)


class _RecordingSource:
    def __init__(self, features: list[_FakeFeature], *, schema: _FakeSchema | None = None) -> None:
        self._features = features
        self._schema = schema
        self.calls: list[dict[str, Any]] = []
        self.fail = False

    def schema(self) -> _FakeSchema | None:
        return self._schema

    def iter_features(self, **kwargs: Any) -> list[_FakeFeature]:
        if self.fail:
            raise RuntimeError("source read failed")
        self.calls.append(dict(kwargs))
        return list(self._features)


class _RecordingClient(NamedLayersClient):
    def __init__(self, source: _RecordingSource) -> None:
        self._source = source

    def source(self, _descriptor: Any) -> _RecordingSource:
        return self._source


def _sample_source() -> _RecordingSource:
    schema = _FakeSchema(
        object_id_field="objectid",
        fields=(
            _FakeField("objectid", "esriFieldTypeOID"),
            _FakeField("name", "esriFieldTypeString"),
            _FakeField("count", "esriFieldTypeInteger"),
            _FakeField("ratio", "esriFieldTypeDouble"),
            _FakeField("active", "esriFieldTypeSmallInteger"),
            _FakeField("shape", "esriFieldTypeGeometry"),
        ),
    )
    features = [
        _FakeFeature(
            1,
            {"objectid": 1, "name": "alpha", "count": 10, "ratio": 1.5, "active": True},
            {"type": "Point", "coordinates": [-122.49, 37.71]},
        ),
        _FakeFeature(
            2,
            {"objectid": 2, "name": None, "count": None, "ratio": None, "active": False},
            {"type": "Polygon", "coordinates": [[[0.0, 0.0], [2.0, 0.0], [2.0, 4.0], [0.0, 4.0], [0.0, 0.0]]]},
        ),
        _FakeFeature(
            3,
            {"objectid": 3, "name": "gamma", "count": 30, "ratio": 3.5, "active": True},
            None,
        ),
    ]
    return _RecordingSource(features, schema=schema)


def test_missing_numpy_raises_clear_configuration_error(monkeypatch: pytest.MonkeyPatch) -> None:
    honua_gp.configure(client=_RecordingClient(_sample_source()))
    real_import = builtins.__import__

    def _block_numpy(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "numpy":
            raise ImportError("No module named 'numpy'")
        return real_import(name, *args, **kwargs)

    monkeypatch.delitem(sys.modules, "numpy", raising=False)
    monkeypatch.setattr(builtins, "__import__", _block_numpy)

    with pytest.raises(honua_gp.HonuaGpConfigurationError, match="honua-gp\\[numpy\\]"):
        honua_gp.da.FeatureClassToNumPyArray("roads", ["name"])
    with pytest.raises(honua_gp.HonuaGpConfigurationError, match="honua-gp\\[numpy\\]"):
        honua_gp.da.TableToNumPyArray("roads", ["name"])


def test_feature_class_to_numpy_array_tokens_and_null_value(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fake_numpy(monkeypatch)
    src = _sample_source()
    honua_gp.configure(client=_RecordingClient(src))
    honua_gp.management.MakeFeatureLayer("honua://services/svc/0", "roads_lyr", where_clause="active = 1")

    arr = honua_gp.da.FeatureClassToNumPyArray(
        "roads_lyr",
        ["OID@", "name", "count", "ratio", "SHAPE@XY", "SHAPE@X", "SHAPE@Y"],
        where_clause="count > 0",
        spatial_reference=3857,
        null_value={"name": "", "count": -1},
    )

    assert len(arr) == 3
    assert arr["OID@"] == [1, 2, 3]
    assert arr["name"] == ["alpha", "", "gamma"]
    assert arr["count"] == [10, -1, 30]
    assert arr["ratio"][0] == 1.5 and math.isnan(arr["ratio"][1])
    assert arr["SHAPE@XY"][0] == (-122.49, 37.71)
    assert arr["SHAPE@XY"][1] == (1.0, 2.0)
    assert math.isnan(arr["SHAPE@XY"][2][0]) and math.isnan(arr["SHAPE@XY"][2][1])
    assert arr["SHAPE@X"][0] == -122.49
    assert arr["SHAPE@Y"][1] == 2.0
    assert arr.dtype == [
        ("OID@", "i8"), ("name", "U5"), ("count", "i8"), ("ratio", "f8"),
        ("SHAPE@XY", ("f8", (2,))), ("SHAPE@X", "f8"), ("SHAPE@Y", "f8"),
    ]
    assert src.calls[0]["where"] == "(active = 1) AND (count > 0)"
    assert src.calls[0]["crs"] == 3857
    assert src.calls[0]["include_geometry"] is True


def test_skip_nulls_applies_null_value_before_dropping_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fake_numpy(monkeypatch)
    honua_gp.configure(client=_RecordingClient(_sample_source()))

    dropped = honua_gp.da.FeatureClassToNumPyArray("roads", ["OID@", "name", "SHAPE@XY"], skip_nulls=True)
    assert dropped["OID@"] == [1]

    # Row 2 has name=None and count=None, row 3 has SHAPE@XY=None.
    # Replacing name keeps row 2 (when SHAPE@XY is present) while still dropping row 3.
    kept_replaced = honua_gp.da.FeatureClassToNumPyArray(
        "roads",
        ["OID@", "name", "SHAPE@XY"],
        skip_nulls=True,
        null_value={"name": "filled"},
    )
    assert kept_replaced["OID@"] == [1, 2]
    assert kept_replaced["name"] == ["alpha", "filled"]

    # TableToNumPyArray: replacing count keeps row 2 when name is not requested.
    table_kept = honua_gp.da.TableToNumPyArray(
        "roads",
        ["OID@", "count"],
        skip_nulls=True,
        null_value={"count": -1},
    )
    assert table_kept["OID@"] == [1, 2, 3]
    assert table_kept["count"] == [10, -1, 30]


def test_shape_xy_computes_true_centroid_for_triangle_and_line(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fake_numpy(monkeypatch)
    src = _RecordingSource([
        _FakeFeature(
            1,
            {"name": "tri"},
            {"type": "Polygon", "coordinates": [[[0.0, 0.0], [6.0, 0.0], [0.0, 6.0], [0.0, 0.0]]]},
        ),
        _FakeFeature(
            2,
            {"name": "line"},
            {"type": "LineString", "coordinates": [[0.0, 0.0], [6.0, 0.0], [6.0, 2.0]]},
        ),
    ])
    honua_gp.configure(client=_RecordingClient(src))

    arr = honua_gp.da.FeatureClassToNumPyArray("shapes", ["name", "SHAPE@XY"])
    tri_x, tri_y = arr["SHAPE@XY"][0]
    assert math.isclose(tri_x, 2.0) and math.isclose(tri_y, 2.0)
    # Length-weighted centroid: seg1 len=6 mid=(3,0), seg2 len=2 mid=(6,1) => (30/8, 2/8) = (3.75, 0.25)
    line_x, line_y = arr["SHAPE@XY"][1]
    assert math.isclose(line_x, 3.75) and math.isclose(line_y, 0.25)


def test_table_to_numpy_array_wildcard_empty_and_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fake_numpy(monkeypatch)
    empty_src = _RecordingSource([], schema=_sample_source().schema())
    honua_gp.configure(client=_RecordingClient(empty_src))

    arr = honua_gp.da.TableToNumPyArray("roads", "*")
    assert len(arr) == 0
    assert arr.dtype == [("objectid", "i8"), ("name", "U1"), ("count", "i8"), ("ratio", "f8"), ("active", "i8")]
    assert empty_src.calls[0]["include_geometry"] is False

    with pytest.raises(honua_gp.HonuaGpConfigurationError, match="FeatureClassToNumPyArray"):
        honua_gp.da.TableToNumPyArray("roads", ["SHAPE@XY"])
    with pytest.raises(honua_gp.HonuaGpConfigurationError, match="duplicate"):
        honua_gp.da.TableToNumPyArray("roads", ["name", "name"])
    with pytest.raises(honua_gp.HonuaGpConfigurationError, match="at least one field"):
        honua_gp.da.TableToNumPyArray("roads", [])


def test_explode_to_points_unsupported_and_single_audit_line(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fake_numpy(monkeypatch)
    honua_gp.configure(client=_RecordingClient(_sample_source()))

    with pytest.raises(honua_gp.HonuaGpUnsupportedError) as info:
        honua_gp.da.FeatureClassToNumPyArray("roads", ["OID@"], explode_to_points=True)
    assert "explode_to_points=True" in info.value.function

    honua_gp.da.FeatureClassToNumPyArray("roads", ["OID@", "SHAPE@JSON"])
    audit_files = sorted(Path(os.environ["HONUA_GP_AUDIT_DIR"]).glob("audit-*.jsonl"))
    records = [json.loads(line) for line in audit_files[0].read_text(encoding="utf-8").splitlines() if line.strip()]
    fc_records = [r for r in records if "FeatureClassToNumPyArray" in r["function"]]
    assert len(fc_records) == 2
    assert fc_records[0]["error_kind"] == "unsupported"
    assert fc_records[1]["status"] == "ok"


def test_numpy_bridge_reads_bound_output_artifact_and_wraps_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fake_numpy(monkeypatch)
    src = _sample_source()
    honua_gp.configure(client=_RecordingClient(src))
    artifact = OutputArtifact(
        function="analysis.Buffer",
        job_id="job-1",
        output_id="outputFeatureLayer",
        features=({"type": "Feature", "geometry": {"type": "Point", "coordinates": [1.0, 2.0]}, "properties": {"score": 42}},),
        srid=4326,
    )
    honua_gp.get_session().register_layer(
        LayerAlias(name="buf_out", source=artifact.source, kind="gp-output", output=artifact)
    )
    arr = honua_gp.da.FeatureClassToNumPyArray("buf_out", ["*", "SHAPE@XY"])
    assert len(arr) == 1
    assert arr["score"] == [42]
    assert arr["SHAPE@XY"] == [(1.0, 2.0)]

    src.fail = True
    with pytest.raises(honua_gp.ExecuteError) as err:
        honua_gp.da.TableToNumPyArray("roads", ["name"])
    assert err.value.function == "da.TableToNumPyArray"


def test_real_numpy_structured_array_roundtrip() -> None:
    np = pytest.importorskip("numpy")
    honua_gp.configure(client=_RecordingClient(_sample_source()))

    arr = honua_gp.da.FeatureClassToNumPyArray(
        "roads",
        ["OID@", "name", "count", "ratio", "SHAPE@XY"],
        null_value={"name": "missing", "count": -1},
    )
    assert isinstance(arr, np.ndarray)
    assert arr.shape == (3,)
    assert arr["OID@"].tolist() == [1, 2, 3]
    assert arr["name"].tolist() == ["alpha", "missing", "gamma"]
    assert arr["count"].tolist() == [10, -1, 30]
    assert arr["SHAPE@XY"].shape == (3, 2)
    assert np.isnan(arr["ratio"][1])

    tbl = honua_gp.da.TableToNumPyArray("roads", ["OID@", "count"], skip_nulls=True)
    assert isinstance(tbl, np.ndarray)
    assert tbl["OID@"].tolist() == [1, 3]
