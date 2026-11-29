"""Unit tests for promoted management tools: Merge, Append, Copy, CalculateField (#196)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

import honua_gp
from honua_gp._geojson import parse_field_map

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from _promoted_fakes import ROADS_URI, SAMPLE_LAYERS, STUDY_URI, copy_result, fc_result, setup_session


@pytest.fixture(autouse=True)
def _fast_poll(monkeypatch: pytest.MonkeyPatch) -> None:
    import honua_gp._process_jobs as jobs

    monkeypatch.setattr(jobs.time, "sleep", lambda _seconds: None)


def test_parse_field_map_accepts_dict_and_string_and_rejects_invalid() -> None:
    assert parse_field_map({"zone": "name", "id": "src_id"}) == "zone:name;id:src_id"
    assert parse_field_map("zone:name; id:src_id") == "zone:name;id:src_id"
    assert parse_field_map("") is None
    assert parse_field_map({}) is None
    with pytest.raises(honua_gp.HonuaGpConfigurationError):
        parse_field_map("invalid_no_colon")
    with pytest.raises(honua_gp.HonuaGpConfigurationError):
        parse_field_map({"": "name"})


def test_merge_combines_layers_and_forwards_selection(_isolated_audit_dir: Path) -> None:
    client, proc = setup_session(SAMPLE_LAYERS, fc_result([]))
    honua_gp.management.MakeFeatureLayer(ROADS_URI, "roads_open", "name = 'alpha'")

    result = honua_gp.management.Merge(["roads_open", STUDY_URI], "merged_out")

    assert result[0] == "merged_out"
    process_id, payload = proc.calls[0]
    assert process_id == "overlay.merge"
    assert set(payload["inputs"]) == {"input", "merge"}
    assert client.queries[0]["where"] == "name = 'alpha'"

    with pytest.raises(honua_gp.HonuaGpConfigurationError, match="add_source"):
        honua_gp.management.Merge([ROADS_URI, STUDY_URI], "out", add_source="ADD_SOURCE_INFO")


def test_append_maps_target_source_field_map_and_expression(_isolated_audit_dir: Path) -> None:
    appended = [
        {"type": "Feature", "geometry": {"type": "Point", "coordinates": [0, 0]}, "properties": {"name": "alpha"}},
        {"type": "Feature", "geometry": {"type": "Point", "coordinates": [1, 1]}, "properties": {"name": "zone-a"}},
    ]
    client, proc = setup_session(SAMPLE_LAYERS, fc_result(appended))
    honua_gp.env.overwriteOutput = False

    result = honua_gp.management.Append(
        [STUDY_URI],
        ROADS_URI,
        "NO_TEST",
        field_mapping={"zone": "name"},
        expression="zone = 'zone-a'",
    )

    assert result[0] == ROADS_URI
    process_id, payload = proc.calls[0]
    assert process_id == "data-management.append"
    assert payload["inputs"]["fieldMap"] == "zone:name"
    assert client.queries[-1]["where"] == "zone = 'zone-a'"
    assert honua_gp.management.GetCount(ROADS_URI) == 2

    with pytest.raises(honua_gp.HonuaGpConfigurationError, match="schema_type"):
        honua_gp.management.Append([STUDY_URI], ROADS_URI, "TEST")


def test_copy_persists_new_layer_and_rejects_bad_descriptor(_isolated_audit_dir: Path) -> None:
    copied_uri = "honua://services/test_service/77"
    layers = {**SAMPLE_LAYERS, copied_uri: SAMPLE_LAYERS[ROADS_URI]}
    _, proc = setup_session(layers, copy_result(0, 77, feature_count=2))

    result = honua_gp.management.Copy(ROADS_URI, "roads_backup")

    assert result[0] == "roads_backup"
    process_id, payload = proc.calls[0]
    assert process_id == "data-management.copy-features"
    assert payload["inputs"] == {"sourceLayerId": 0, "targetLayerName": "roads_backup"}
    assert honua_gp.management.GetCount("roads_backup") == 2

    setup_session(layers, {"outputFeatureLayer": {"mediaType": "application/json", "value": {"featureCount": 2}}})
    with pytest.raises(honua_gp.ExecuteError) as info:
        honua_gp.management.Copy(ROADS_URI, "bad_copy")
    assert info.value.error_kind == "unreadable_output"
    assert honua_gp.get_session().get_layer("bad_copy") is None


def test_calculate_field_translates_bang_syntax_and_validates(_isolated_audit_dir: Path) -> None:
    computed = [
        {"type": "Feature", "geometry": {"type": "Point", "coordinates": [0, 0]}, "properties": {"doubled": 10}},
    ]
    _, proc = setup_session(SAMPLE_LAYERS, fc_result(computed))
    honua_gp.env.overwriteOutput = False

    result = honua_gp.management.CalculateField(ROADS_URI, "doubled", "!count! * 2")

    assert result[0] == ROADS_URI
    process_id, payload = proc.calls[0]
    assert process_id == "transform.computed-field"
    assert payload["inputs"]["target"] == "doubled"
    assert payload["inputs"]["expression"] == "count * 2"
    with honua_gp.da.SearchCursor(ROADS_URI, ["doubled"]) as cursor:
        assert list(cursor) == [(10,)]

    with pytest.raises(honua_gp.HonuaGpConfigurationError, match="code_block"):
        honua_gp.management.CalculateField(ROADS_URI, "doubled", "1", code_block="def f(): return 1")
    with pytest.raises(honua_gp.HonuaGpConfigurationError, match="identifier"):
        honua_gp.management.CalculateField(ROADS_URI, "bad.field", "1")


def test_suffix_aliases_exported_for_newly_promoted_tools() -> None:
    assert honua_gp.Near_analysis is honua_gp.analysis.Near
    assert honua_gp.Merge_management is honua_gp.management.Merge
    assert honua_gp.Append_management is honua_gp.management.Append
    assert honua_gp.CopyFeatures_management is honua_gp.management.CopyFeatures
