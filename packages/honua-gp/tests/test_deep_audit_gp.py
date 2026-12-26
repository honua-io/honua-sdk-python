"""Adversarial regression tests for honua-gp NumPy, GeoJSON, job-polling, and audit edge cases."""

from __future__ import annotations

import json
import math
from typing import Any

import pytest
from honua_gp._audit import _audited_leaf
from honua_gp._errors import HonuaGpConfigurationError
from honua_gp._geojson import geometry_centroid_xy, geometry_to_geojson
from honua_gp._numpy_bridge import _bind_export_args, _infer_value_column_spec, _normalize_fields
from honua_gp._process_jobs import submit_and_wait


# --- _numpy_bridge.py ---


@pytest.mark.parametrize("big_val", [2**63, -(2**63) - 1, 10**25])
def test_infer_value_column_spec_falls_back_to_object_on_int64_overflow(big_val: int) -> None:
    np = pytest.importorskip("numpy")
    dtype, values = _infer_value_column_spec([big_val, 1], None)
    assert dtype == "O"
    arr = np.array([(v,) for v in values], dtype=[("x", dtype)])
    assert arr["x"][0] == big_val


def test_infer_value_column_spec_falls_back_to_object_for_huge_int_plus_float() -> None:
    huge = 10**400
    dtype, values = _infer_value_column_spec([huge, 1.5], None)
    assert dtype == "O"
    assert values == [huge, 1.5]


def test_normalize_fields_rejects_non_string_sequence_items() -> None:
    with pytest.raises(HonuaGpConfigurationError, match="field"):
        _normalize_fields([None, "name"], qualified="da.TableToNumPyArray", allowed_shape_tokens=frozenset())


@pytest.mark.parametrize("bad_table", ["", "   ", None])
def test_bind_export_args_rejects_blank_or_non_string_in_table(bad_table: Any) -> None:
    with pytest.raises(HonuaGpConfigurationError, match="in_table"):
        _bind_export_args("da.TableToNumPyArray", (bad_table, ["a"]), {})


# --- _geojson.py ---


@pytest.mark.parametrize(
    "geom",
    [
        {"x": math.nan, "y": math.nan},
        {"x": math.nan, "y": 1.0},
        {"x": math.inf, "y": 1.0},
        {"x": 1.0, "y": -math.inf},
    ],
)
def test_geometry_to_geojson_returns_none_for_non_finite_point(geom: dict[str, float]) -> None:
    assert geometry_to_geojson(geom) is None


def test_geometry_centroid_xy_skips_short_polygon_and_line_vertices() -> None:
    assert geometry_centroid_xy({"type": "Polygon", "coordinates": [[[1], [2], [3]]]}) is None
    assert geometry_centroid_xy({"type": "LineString", "coordinates": [[1], [2]]}) is None


# --- _process_jobs.py ---


class _SpyProcesses:
    def __init__(self) -> None:
        self.execute_calls = 0

    def execute(self, process_id: str, body: dict[str, Any]) -> dict[str, Any]:
        self.execute_calls += 1
        return {"jobID": "job-1", "status": "accepted"}

    def job(self, job_id: str) -> dict[str, Any]:
        return {"jobID": job_id, "status": "accepted"}

    def job_results(self, job_id: str) -> dict[str, Any]:
        return {}


@pytest.mark.parametrize("bad_timeout", [math.nan, math.inf, -1.0, True])
def test_submit_and_wait_rejects_invalid_timeout_before_execute(bad_timeout: Any) -> None:
    spy = _SpyProcesses()
    with pytest.raises(HonuaGpConfigurationError, match="timeout"):
        submit_and_wait(spy, "analytics.buffer", {}, function="analysis.Buffer", timeout=bad_timeout)
    assert spy.execute_calls == 0


@pytest.mark.parametrize("bad_poll", [math.nan, math.inf, -0.5, True])
def test_submit_and_wait_rejects_invalid_poll_interval_before_execute(bad_poll: Any) -> None:
    spy = _SpyProcesses()
    with pytest.raises(HonuaGpConfigurationError, match="poll_interval"):
        submit_and_wait(spy, "analytics.buffer", {}, function="analysis.Buffer", poll_interval=bad_poll)
    assert spy.execute_calls == 0


# --- _audit.py ---


@pytest.mark.parametrize("val", [math.nan, math.inf, -math.inf])
def test_audited_leaf_replaces_non_finite_floats_with_strict_json(val: float) -> None:
    leaf = _audited_leaf(val)
    dumped = json.dumps({"v": leaf}, allow_nan=False)
    assert dumped


def test_audited_leaf_preserves_finite_floats() -> None:
    assert _audited_leaf(3.5) == 3.5
