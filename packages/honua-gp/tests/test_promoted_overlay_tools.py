"""Unit tests for promoted analysis overlay/proximity tools and Buffer->Clip->Dissolve chaining."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

import honua_gp
from honua_gp._geojson import feature_to_geojson, geometry_to_geojson

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from _promoted_fakes import ROADS_URI, SAMPLE_LAYERS, STUDY_URI, fc_result, setup_session


@pytest.fixture(autouse=True)
def _fast_poll(monkeypatch: pytest.MonkeyPatch) -> None:
    import honua_gp._process_jobs as jobs

    monkeypatch.setattr(jobs.time, "sleep", lambda _seconds: None)


def test_geometry_to_geojson_handles_geoservices_and_geojson_shapes() -> None:
    assert geometry_to_geojson({"x": 1.0, "y": 2.0}) == {"type": "Point", "coordinates": [1.0, 2.0]}
    assert geometry_to_geojson({"x": 1.0, "y": 2.0, "z": 3.0, "hasZ": True}) == {
        "type": "Point",
        "coordinates": [1.0, 2.0, 3.0],
    }
    assert geometry_to_geojson({"paths": [[[0, 0], [1, 1]]]}) == {
        "type": "LineString",
        "coordinates": [[0.0, 0.0], [1.0, 1.0]],
    }
    assert geometry_to_geojson({"paths": [[[0, 0], [1, 1]], [[2, 2], [3, 3]]]}) == {
        "type": "MultiLineString",
        "coordinates": [[[0.0, 0.0], [1.0, 1.0]], [[2.0, 2.0], [3.0, 3.0]]],
    }
    assert geometry_to_geojson({"points": [[0, 0], [1, 1]]}) == {
        "type": "MultiPoint",
        "coordinates": [[0.0, 0.0], [1.0, 1.0]],
    }
    poly = geometry_to_geojson({"rings": [[[0, 0], [0, 4], [4, 4], [4, 0], [0, 0]]]})
    assert poly is not None and poly["type"] == "Polygon"
    assert geometry_to_geojson({"type": "Point", "coordinates": [5, 6]}) == {"type": "Point", "coordinates": [5, 6]}
    assert geometry_to_geojson(None) is None


def test_feature_to_geojson_prefers_geo_interface() -> None:
    class _Obj:
        attributes = {"name": "a"}
        __geo_interface__ = {"type": "Point", "coordinates": [10.0, 20.0]}

    assert feature_to_geojson(_Obj()) == {
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [10.0, 20.0]},
        "properties": {"name": "a"},
    }


def test_clip_materializes_inputs_and_binds_output(_isolated_audit_dir: Path) -> None:
    clipped_feature = {
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [-122.49, 37.71]},
        "properties": {"name": "alpha"},
    }
    _, proc = setup_session(SAMPLE_LAYERS, fc_result([clipped_feature]))

    result = honua_gp.analysis.Clip(ROADS_URI, STUDY_URI, "roads_clipped")

    assert result[0] == "roads_clipped"
    process_id, payload = proc.calls[0]
    assert process_id == "overlay.clip"
    assert payload["inputs"]["input"]["type"] == "FeatureCollection"
    assert len(payload["inputs"]["input"]["features"]) == 2
    assert payload["inputs"]["clip"]["features"][0]["geometry"]["type"] == "Polygon"
    assert honua_gp.management.GetCount("roads_clipped") == 1


def test_clip_rejects_cluster_tolerance(_isolated_audit_dir: Path) -> None:
    _, proc = setup_session(SAMPLE_LAYERS)
    with pytest.raises(honua_gp.HonuaGpConfigurationError, match="cluster_tolerance"):
        honua_gp.analysis.Clip(ROADS_URI, STUDY_URI, "out", cluster_tolerance="1 Meter")
    assert proc.calls == []


def test_overlay_and_near_reject_mismatched_input_srids(_isolated_audit_dir: Path) -> None:
    _, proc = setup_session(SAMPLE_LAYERS, layer_srids={0: 3857, 1: 4326})
    with pytest.raises(honua_gp.HonuaGpConfigurationError, match="mismatched spatial references"):
        honua_gp.analysis.Clip(ROADS_URI, STUDY_URI, "clip_mismatch")
    with pytest.raises(honua_gp.HonuaGpConfigurationError, match="mismatched spatial references"):
        honua_gp.analysis.Near(ROADS_URI, STUDY_URI)
    assert proc.calls == []


def test_intersect_projects_two_layers_and_validates_options(_isolated_audit_dir: Path) -> None:
    out_feat = {
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [-122.49, 37.71]},
        "properties": {"name": "alpha", "zone": "zone-a"},
    }
    _, proc = setup_session(SAMPLE_LAYERS, fc_result([out_feat]))

    result = honua_gp.analysis.Intersect([ROADS_URI, STUDY_URI], "roads_x_study", "ALL")

    assert result[0] == "roads_x_study"
    process_id, payload = proc.calls[0]
    assert process_id == "overlay.intersect"
    assert set(payload["inputs"]) == {"input", "overlay"}
    assert honua_gp.management.GetCount("roads_x_study") == 1

    with pytest.raises(honua_gp.HonuaGpConfigurationError):
        honua_gp.analysis.Intersect([ROADS_URI], "out")
    with pytest.raises(honua_gp.HonuaGpConfigurationError):
        honua_gp.analysis.Intersect([[ROADS_URI, 1], [STUDY_URI, 2]], "out")
    with pytest.raises(honua_gp.HonuaGpConfigurationError, match="join_attributes"):
        honua_gp.analysis.Intersect([ROADS_URI, STUDY_URI], "out", join_attributes="ONLY_FID")
    with pytest.raises(honua_gp.HonuaGpConfigurationError, match="output_type"):
        honua_gp.analysis.Intersect([ROADS_URI, STUDY_URI], "out", output_type="POINT")


def test_union_projects_two_layers_and_validates_gaps(_isolated_audit_dir: Path) -> None:
    _, proc = setup_session(SAMPLE_LAYERS, fc_result([]))

    result = honua_gp.analysis.Union([ROADS_URI, STUDY_URI], "union_out", "ALL", gaps="GAPS")

    assert result[0] == "union_out"
    process_id, payload = proc.calls[0]
    assert process_id == "overlay.union"
    assert set(payload["inputs"]) == {"input", "overlay"}

    with pytest.raises(honua_gp.HonuaGpConfigurationError, match="gaps"):
        honua_gp.analysis.Union([ROADS_URI, STUDY_URI], "out", gaps="NO_GAPS")


def test_erase_projects_input_and_erase_layers(_isolated_audit_dir: Path) -> None:
    _, proc = setup_session(SAMPLE_LAYERS, fc_result([]))

    result = honua_gp.analysis.Erase(ROADS_URI, STUDY_URI, "erased_out")

    assert result[0] == "erased_out"
    process_id, payload = proc.calls[0]
    assert process_id == "overlay.erase"
    assert set(payload["inputs"]) == {"input", "erase"}


def test_near_binds_in_place_and_validates_radius(_isolated_audit_dir: Path) -> None:
    near_feat = {
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [-122.49, 37.71]},
        "properties": {"name": "alpha", "NEAR_FID": 1, "NEAR_DIST": 0.0},
    }
    _, proc = setup_session(SAMPLE_LAYERS, fc_result([near_feat]))
    honua_gp.env.overwriteOutput = False

    result = honua_gp.analysis.Near(ROADS_URI, [STUDY_URI], search_radius=0.05)

    assert result[0] == ROADS_URI
    process_id, payload = proc.calls[0]
    assert process_id == "proximity.near"
    assert payload["inputs"]["searchRadius"] == 0.05
    with honua_gp.da.SearchCursor(ROADS_URI, ["NEAR_FID", "NEAR_DIST"]) as cursor:
        assert list(cursor) == [(1, 0.0)]

    with pytest.raises(honua_gp.HonuaGpConfigurationError, match="linear unit"):
        honua_gp.analysis.Near(ROADS_URI, STUDY_URI, search_radius="100 Meters")
    with pytest.raises(honua_gp.HonuaGpConfigurationError, match="method"):
        honua_gp.analysis.Near(ROADS_URI, STUDY_URI, method="GEODESIC")
    with pytest.raises(honua_gp.HonuaGpConfigurationError, match="location"):
        honua_gp.analysis.Near(ROADS_URI, STUDY_URI, location="LOCATION")


def test_buffer_clip_dissolve_chain_propagates_origin_and_outputs(_isolated_audit_dir: Path) -> None:
    buf_poly = {
        "type": "Feature",
        "geometry": {"type": "Polygon", "coordinates": [[[0, 0], [2, 0], [2, 2], [0, 2], [0, 0]]]},
        "properties": {"COUNT": 1},
    }
    clip_poly = {
        "type": "Feature",
        "geometry": {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]]]},
        "properties": {"COUNT": 1},
    }
    dissolve_poly = {
        "type": "Feature",
        "geometry": {"type": "MultiPolygon", "coordinates": [[[[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]]]]},
        "properties": {"groupKey": "__all__"},
    }
    _, proc = setup_session(
        SAMPLE_LAYERS,
        fc_result([buf_poly]),
        fc_result([clip_poly]),
        fc_result([dissolve_poly]),
    )

    buffered = honua_gp.Buffer_analysis(ROADS_URI, "roads_buf", "25 Meters", dissolve_option="NONE")
    clipped = honua_gp.Clip_analysis(buffered[0], STUDY_URI, "roads_clip")
    dissolved = honua_gp.Dissolve_management(clipped[0], "roads_dissolved")

    assert [call[0] for call in proc.calls] == [
        "analytics.buffer-aggregate",
        "overlay.clip",
        "geometry.dissolve",
    ]
    assert proc.calls[1][1]["inputs"]["input"]["features"] == [buf_poly]
    assert proc.calls[2][1]["inputs"]["srid"] == 4326
    assert honua_gp.management.GetCount(dissolved[0]) == 1
    with honua_gp.da.SearchCursor(dissolved[0], ["SHAPE@JSON"]) as cursor:
        shapes = [json.loads(row[0])["type"] for row in cursor]
    assert shapes == ["MultiPolygon"]
