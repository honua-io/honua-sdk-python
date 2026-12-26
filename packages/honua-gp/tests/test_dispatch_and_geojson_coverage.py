"""Targeted unit coverage for honua_gp._dispatch, _geojson, and _spatial_select."""

from __future__ import annotations

from collections.abc import Callable
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import honua_gp
from honua_gp import _dispatch, _geojson, _spatial_select
from honua_gp._compat import FunctionEntry
from honua_gp._errors import (
    ExecuteError,
    HonuaGpConfigurationError,
    HonuaGpResolveError,
    HonuaGpUnsupportedError,
    wrap_execute_error,
)
from honua_gp._output_artifact import OutputArtifact
from honua_gp._session import LayerAlias, get_session


def _audit_lines(audit_root: Path) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for path in sorted(audit_root.glob("audit-*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                out.append(json.loads(line))
    return out


_DOWNGRADED: list[tuple[str, Callable[[], Any]]] = [
    ("analysis.NearestNeighbor", lambda: honua_gp.analysis.NearestNeighbor("points")),
    ("analysis.SummarizeWithin", lambda: honua_gp.analysis.SummarizeWithin("zones", "points", "out")),
    ("analysis.SymmetricalDifference", lambda: honua_gp.analysis.SymmetricalDifference("a", "b", "out")),
    ("analysis.Identity", lambda: honua_gp.analysis.Identity("a", "b", "out")),
    ("management.Delete", lambda: honua_gp.management.Delete("a")),
]


@pytest.mark.parametrize("qualified,invoke", _DOWNGRADED, ids=[name for name, _ in _DOWNGRADED])
def test_downgraded_process_entries_raise_unsupported(
    _isolated_audit_dir: Path, qualified: str, invoke: Callable[[], Any],
) -> None:
    with pytest.raises(honua_gp.HonuaGpUnsupportedError) as info:
        invoke()
    err = info.value
    assert err.function == qualified
    assert err.replacement_hint, f"{qualified} stub must carry a replacement hint"
    lines = _audit_lines(_isolated_audit_dir)
    refused = [r for r in lines if r["function"] == qualified]
    assert refused, f"{qualified} refusal was not audited"
    assert refused[-1]["status"] == "error"
    assert refused[-1]["error_kind"] == "unsupported"


def test_dispatch_entry_and_raise_unsupported_without_session(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(HonuaGpUnsupportedError, match="not registered"):
        _dispatch._entry_or_raise("no.such.Tool")

    def _boom() -> Any:
        raise RuntimeError("session unavailable")

    monkeypatch.setattr(_dispatch, "get_session", _boom)
    with pytest.raises(HonuaGpUnsupportedError):
        _dispatch.raise_unsupported("analysis.UnknownTool", args=("a",), kwargs={"k": 1})


def test_dispatch_session_backend_mismatch_and_removed_dispatchers(monkeypatch: pytest.MonkeyPatch) -> None:
    from honua_gp._compat import COMPAT

    admin_entry = FunctionEntry(backend="admin", status="supported", param_map={"name": "name"})
    monkeypatch.setitem(COMPAT, "admin.FakeAdmin", admin_entry)
    honua_gp.configure(base_url="https://example.test", api_key="k", admin_client=SimpleNamespace(ok=True))

    with pytest.raises(HonuaGpConfigurationError, match="backend=admin"):
        _dispatch.dispatch_session("admin.FakeAdmin", lambda _s, _b: None)

    for removed in ("dispatch_process", "dispatch_admin", "dispatch_source"):
        assert not hasattr(_dispatch, removed)


def test_wrap_execute_error_preserves_cause_and_passthrough() -> None:
    root = RuntimeError("backend boom")
    with pytest.raises(ExecuteError, match="demo.Tool failed: backend boom") as exc_info:
        with wrap_execute_error("demo.Tool", compat_anchor="https://example.test/doc"):
            raise root
    assert exc_info.value.__cause__ is root
    assert exc_info.value.function == "demo.Tool"
    assert exc_info.value.error_kind == "RuntimeError"

    for passthrough in (
        ExecuteError("already"),
        HonuaGpConfigurationError("bad cfg"),
        HonuaGpResolveError("missing"),
    ):
        with pytest.raises(type(passthrough)) as info:
            with wrap_execute_error("demo.Tool"):
                raise passthrough
        assert info.value is passthrough


def test_geojson_conversions_srid_field_map_and_centroids() -> None:
    cw_outer = [[0, 0], [0, 10], [10, 10], [10, 0], [0, 0]]
    ccw_hole = [[2, 2], [4, 2], [4, 4], [2, 4], [2, 2]]
    cw_outer_2 = [[20, 0], [20, 5], [25, 5], [25, 0], [20, 0]]
    poly_with_hole = _geojson.geometry_to_geojson({"rings": [cw_outer, ccw_hole]})
    assert poly_with_hole is not None and poly_with_hole["type"] == "Polygon"
    assert len(poly_with_hole["coordinates"]) == 2

    multipoly = _geojson.geometry_to_geojson({"rings": [cw_outer, cw_outer_2]})
    assert multipoly is not None and multipoly["type"] == "MultiPolygon"

    assert _geojson.geometry_to_geojson({"x": None, "y": 1}) is None
    assert _geojson.geometry_to_geojson({"paths": []}) is None
    assert _geojson.geometry_to_geojson({"rings": []}) is None
    assert _geojson.geometry_to_geojson({"foo": "bar"}) is None

    gc = _geojson.geometry_to_geojson(
        {"type": "GeometryCollection", "geometries": [{"x": 1, "y": 2}, {"bad": True}]}
    )
    assert gc == {"type": "GeometryCollection", "geometries": [{"type": "Point", "coordinates": [1.0, 2.0]}]}

    rows = [
        {"geometry": None},
        {"geometry": {"x": 1, "y": 2}},
        {"geometry": {"x": 1, "y": 2, "spatialReference": {"wkid": True}}},
        SimpleNamespace(geometry={"x": 1, "y": 2, "spatialReference": {"latestWkid": 3857}}),
    ]
    assert _geojson._srid_from_rows(rows) == 3857
    assert _geojson._srid_from_rows([{"geometry": {"x": 1, "y": 2}}]) is None

    with pytest.raises(HonuaGpConfigurationError, match="non-empty"):
        _geojson.parse_field_map("src:")
    with pytest.raises(HonuaGpConfigurationError, match="must be a dict"):
        _geojson.parse_field_map(12345)

    assert _geojson.geometry_centroid_xy(None) is None
    assert _geojson.geometry_centroid_xy({"type": "MultiPoint", "coordinates": [[0, 0], [4, 2]]}) == (2.0, 1.0)
    assert _geojson.geometry_centroid_xy({"type": "MultiPoint", "coordinates": []}) is None
    assert _geojson.geometry_centroid_xy(
        {"type": "MultiLineString", "coordinates": [[[0, 0], [2, 0]], [[2, 0], [2, 2]]]}
    ) == pytest.approx((1.5, 0.5))
    assert _geojson.geometry_centroid_xy({"type": "LineString", "coordinates": [[3, 4], [3, 4]]}) == (3.0, 4.0)
    assert _geojson.geometry_centroid_xy({"type": "LineString", "coordinates": []}) is None
    assert _geojson.geometry_centroid_xy({"type": "Polygon", "coordinates": [[], [[1, 1], [1, 1], [1, 1]]]}) == (
        1.0,
        1.0,
    )
    assert _geojson.geometry_centroid_xy({"type": "Polygon", "coordinates": [[]]}) is None
    assert _geojson.geometry_centroid_xy({"type": "MultiPolygon", "coordinates": [[cw_outer]]}) == pytest.approx(
        (5.0, 5.0)
    )
    assert _geojson.geometry_centroid_xy(gc) == (1.0, 2.0)


def test_geojson_materialize_errors() -> None:
    honua_gp.configure(base_url="https://example.test", api_key="k", client=object())
    session = get_session()
    art = OutputArtifact(
        function="analysis.Clip",
        job_id="j1",
        output_id="outputFeatureLayer",
        origin="layers/0",
        srid=4326,
        features=(),
    )
    session.replace_layer(LayerAlias(name="out_layer", source=art.source, output=art))
    with pytest.raises(HonuaGpConfigurationError, match="Cannot apply SQL filter"):
        _geojson.materialize_feature_collection("out_layer", session=session, where="id > 1")

    with pytest.raises(HonuaGpConfigurationError, match="Source facade"):
        _geojson.materialize_feature_collection("layers/0", session=session)


def test_spatial_select_validation_helpers() -> None:
    assert _spatial_select._parse_invert_flag("NOT_INVERT") is False
    assert _spatial_select._parse_invert_flag("TRUE") is True

    with pytest.raises(HonuaGpConfigurationError, match="requires an in_layer"):
        _spatial_select._bind_args((), {})

    bad_spec = _spatial_select._SpatialSelectSpec(
        in_layer="l",
        overlap_type="INTERSECT",
        select_features=None,
        search_distance=None,
        selection_type="BOGUS",
        invert=False,
    )
    with pytest.raises(HonuaGpConfigurationError, match="not recognized"):
        _spatial_select._validate_spatial_options(bad_spec, session=get_session())


def test_spatial_select_geometry_and_switch_helpers(monkeypatch: pytest.MonkeyPatch) -> None:
    fc_geoms = _spatial_select._geometries_from_mapping(
        {
            "type": "FeatureCollection",
            "spatialReference": {"wkid": 4326},
            "features": [{"type": "Feature", "geometry": {"type": "Point", "coordinates": [1, 2]}}],
        }
    )
    assert fc_geoms.srid == 4326 and len(fc_geoms.geometries) == 1
    feat_geoms = _spatial_select._geometries_from_mapping(
        {"type": "Feature", "geometry": {"type": "Point", "coordinates": [3, 4]}}
    )
    assert len(feat_geoms.geometries) == 1
    env_geoms = _spatial_select._geometries_from_mapping({"xmin": 0, "ymin": 0, "xmax": 1, "ymax": 1})
    assert env_geoms.geometries[0]["xmax"] == 1
    with pytest.raises(HonuaGpConfigurationError, match="FeatureCollection"):
        _spatial_select._geometries_from_mapping({"bad": 1})

    honua_gp.configure(base_url="https://example.test", api_key="k", client=object())
    session = get_session()
    with pytest.raises(HonuaGpConfigurationError, match="requires select_features"):
        _spatial_select._extract_select_geometries("", session)

    session.replace_layer(LayerAlias(name="lyr", source="layers/0"))
    with pytest.raises(HonuaGpConfigurationError, match="Source facade"):
        _spatial_select.select_layer_by_location("lyr", "INTERSECT", {"x": 0, "y": 0})

    with pytest.raises(HonuaGpUnsupportedError, match="SWITCH_SELECTION"):
        _spatial_select.select_layer_by_location("lyr", "INTERSECT", None, None, "SWITCH_SELECTION")

    monkeypatch.setattr(_spatial_select, "entry_for", lambda _q: None)
    with pytest.raises(HonuaGpConfigurationError, match="not registered"):
        _spatial_select.select_layer_by_location("lyr")
