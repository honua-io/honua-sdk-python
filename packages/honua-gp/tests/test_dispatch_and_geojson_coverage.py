"""Targeted unit coverage for honua_gp._dispatch, _geojson, and _spatial_select."""

from __future__ import annotations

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
)
from honua_gp._output_artifact import OutputArtifact
from honua_gp._session import LayerAlias, get_session


def test_dispatch_entry_and_raise_unsupported_without_session(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(HonuaGpUnsupportedError, match="not registered"):
        _dispatch._entry_or_raise("no.such.Tool")

    def _boom() -> Any:
        raise RuntimeError("session unavailable")

    monkeypatch.setattr(_dispatch, "get_session", _boom)
    with pytest.raises(HonuaGpUnsupportedError):
        _dispatch.raise_unsupported("analysis.UnknownTool", args=("a",), kwargs={"k": 1})


def test_dispatch_bind_project_resolve_and_rollback(monkeypatch: pytest.MonkeyPatch) -> None:
    honua_gp.configure(base_url="https://example.test", api_key="k")
    session = get_session()
    session.output_coordinate_system = "EPSG:3857"
    session.workspace = "https://example.test/ws"
    session.parallel_processing_factor = "50%"

    entry = FunctionEntry(
        backend="process",
        status="supported",
        process_id="fake.tool",
        param_map={"in_features": "input", "out_fc": "output", "extra": "extra"},
        source_params=("in_features",),
        output_params=("out_fc",),
    )
    bound = _dispatch.bind_arguments("analysis.FakeTool", ("layer_a", "out_a", 1, "overflow"), {}, entry=entry)
    assert bound["in_features"] == "layer_a"
    assert bound["arg_4"] == "overflow"

    inputs, outputs, meta = _dispatch._project_to_process_inputs(
        entry,
        {"in_features": ("layer_a", 42), "out_fc": "out_a", "extra": "val"},
        session=session,
    )
    assert isinstance(inputs["input"], tuple)
    assert inputs["input"][1] == 42
    assert outputs["output"]
    assert meta["outputCoordinateSystem"] == "EPSG:3857"
    assert meta["workspace"] == "https://example.test/ws"
    assert meta["parallelProcessingFactor"] == "50%"
    assert _dispatch._resolve_source_value(99, session=session) == 99

    _dispatch._rollback_output_registrations(session, [])
    assert _dispatch._signature_of(lambda x: x) is not None


def test_dispatch_admin_source_and_backend_mismatches(monkeypatch: pytest.MonkeyPatch) -> None:
    admin_entry = FunctionEntry(
        backend="admin",
        status="supported",
        param_map={"name": "name"},
    )
    source_entry = FunctionEntry(
        backend="source",
        status="supported",
        param_map={"table": "table"},
    )
    monkeypatch.setitem(_dispatch.COMPAT, "admin.FakeAdmin", admin_entry)
    monkeypatch.setitem(_dispatch.COMPAT, "da.FakeSource", source_entry)

    honua_gp.configure(base_url="https://example.test", api_key="k", admin_client=SimpleNamespace(ok=True))

    with pytest.raises(HonuaGpConfigurationError, match="backend=admin"):
        _dispatch.dispatch_process("admin.FakeAdmin")
    with pytest.raises(HonuaGpConfigurationError, match="backend=source"):
        _dispatch.dispatch_admin("da.FakeSource", lambda _a, _b: None)
    with pytest.raises(HonuaGpConfigurationError, match="backend=admin"):
        with _dispatch.dispatch_source("admin.FakeAdmin"):
            pass
    with pytest.raises(HonuaGpConfigurationError, match="backend=admin"):
        _dispatch.dispatch_session("admin.FakeAdmin", lambda _s, _b: None)

    assert _dispatch.dispatch_admin("admin.FakeAdmin", lambda adm, b: (adm.ok, b["name"]), "roads") == (True, "roads")
    with pytest.raises(ExecuteError, match="boom"):
        _dispatch.dispatch_admin("admin.FakeAdmin", lambda _a, _b: (_ for _ in ()).throw(RuntimeError("boom")))
    with pytest.raises(ExecuteError, match="already"):
        _dispatch.dispatch_admin("admin.FakeAdmin", lambda _a, _b: (_ for _ in ()).throw(ExecuteError("already")))

    with _dispatch.dispatch_source("da.FakeSource", "parcels") as (e, b, _rec):
        assert e.backend == "source"
        assert b["table"] == "parcels"
    with pytest.raises(ExecuteError, match="src-fail"):
        with _dispatch.dispatch_source("da.FakeSource", "parcels"):
            raise RuntimeError("src-fail")
    with pytest.raises(ExecuteError, match="exec-err"):
        with _dispatch.dispatch_source("da.FakeSource", "parcels"):
            raise ExecuteError("exec-err")
    with pytest.raises(HonuaGpResolveError, match="bad-resolve"):
        with _dispatch.dispatch_source("da.FakeSource", "parcels"):
            raise HonuaGpResolveError("bad-resolve")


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

    with pytest.raises(HonuaGpConfigurationError, match="not a number"):
        _spatial_select._parse_distance(True)
    assert _spatial_select._parse_distance(50) == (50.0, "meters")
    with pytest.raises(HonuaGpConfigurationError, match=">= 0"):
        _spatial_select._parse_distance(-1)
    with pytest.raises(HonuaGpConfigurationError, match="linear-unit"):
        _spatial_select._parse_distance(object())
    with pytest.raises(HonuaGpConfigurationError, match="not numeric"):
        _spatial_select._parse_distance("abc meters")
    with pytest.raises(HonuaGpConfigurationError, match=">= 0"):
        _spatial_select._parse_distance("-5 meters")
    with pytest.raises(HonuaGpConfigurationError, match="not supported"):
        _spatial_select._parse_distance("10 parsecs")

    bad_spec = _spatial_select._SpatialSelectSpec(
        in_layer="l",
        overlap_type="INTERSECT",
        select_features=None,
        search_distance=None,
        selection_type="BOGUS",
        invert=False,
    )
    with pytest.raises(HonuaGpConfigurationError, match="not recognized"):
        _spatial_select._validate_spatial_options(bad_spec)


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

    assert _spatial_select._format_oid_literal(True) == "1"
    assert _spatial_select._format_oid_literal(False) == "0"
    assert _spatial_select._format_oid_literal("a'b") == "'a''b'"

    alias = session.replace_layer(LayerAlias(name="lyr", source="layers/0"))
    with pytest.raises(HonuaGpConfigurationError, match="Source facade"):
        _spatial_select._target_source(session, alias)

    with pytest.raises(HonuaGpUnsupportedError, match="SWITCH_SELECTION"):
        _spatial_select.select_layer_by_location("lyr", "INTERSECT", None, None, "SWITCH_SELECTION")

    monkeypatch.setattr(_spatial_select, "entry_for", lambda _q: None)
    with pytest.raises(HonuaGpConfigurationError, match="not registered"):
        _spatial_select.select_layer_by_location("lyr")
