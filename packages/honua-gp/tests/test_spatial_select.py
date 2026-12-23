"""Tests for ``management.SelectLayerByLocation``."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

import honua_gp
from honua_gp._output_artifact import OutputArtifact
from honua_gp._session import LayerAlias


@dataclass(frozen=True)
class _FakeFeature:
    id: int
    properties: dict[str, Any]
    geometry: dict[str, Any] | None = None


@dataclass(frozen=True)
class _FakeSchema:
    object_id_field: str = "objectid"
    srid: int = 4326


@dataclass(frozen=True)
class _FakeQueryResult:
    features: list[_FakeFeature]
    total_count: int


class _SpatialFakeSource:
    """In-memory layer that records spatial filters."""

    def __init__(self, features: list[_FakeFeature], *, srid: int = 4326) -> None:
        self._features = features
        self._srid = srid
        self.spatial_queries: list[dict[str, Any]] = []
        self.fail_on_query = False

    def schema(self) -> _FakeSchema:
        return _FakeSchema(object_id_field="objectid", srid=self._srid)

    def iter_features(self, **kwargs: Any) -> list[_FakeFeature]:
        if self.fail_on_query:
            raise RuntimeError("backend spatial query failed")
        spatial_filter = kwargs.get("spatial_filter")
        if spatial_filter is None:
            return list(self._features)
        self.spatial_queries.append(dict(spatial_filter))
        geom = spatial_filter["geometry"]
        if geom.get("type") == "Point":
            target = tuple(geom["coordinates"][:2])
            return [
                feat for feat in self._features
                if feat.geometry and tuple(feat.geometry["coordinates"][:2]) == target
            ]
        return list(self._features)

    def query(self, where: str | None = None, **_: Any) -> _FakeQueryResult:
        return _FakeQueryResult(features=list(self._features), total_count=len(self._features))


class _SpatialFakeClient:
    def __init__(self, sources: dict[tuple[str, int], _SpatialFakeSource]) -> None:
        self._sources = sources

    def source(self, descriptor: dict[str, Any]) -> _SpatialFakeSource:
        locator = descriptor["locator"]
        return self._sources[(locator["serviceId"], int(locator["layerId"]))]

    def feature_server(self, service_id: str) -> Any:
        sources = self._sources

        class _FS:
            def metadata(self) -> dict[str, Any]:
                return {"layers": [{"id": layer, "name": f"layer-{layer}"} for svc, layer in sources if svc == service_id]}

            def schema(self, layer_id: int) -> _FakeSchema:
                return sources[(service_id, layer_id)].schema()

        return _FS()


def _make_client() -> tuple[_SpatialFakeClient, _SpatialFakeSource, _SpatialFakeSource]:
    target = _SpatialFakeSource([
        _FakeFeature(1, {"name": "alpha"}, {"type": "Point", "coordinates": [-122.49, 37.71]}),
        _FakeFeature(2, {"name": "beta"}, {"type": "Point", "coordinates": [-122.475, 37.72]}),
        _FakeFeature(3, {"name": "gamma"}, {"type": "Point", "coordinates": [-122.46, 37.73]}),
    ])
    selector = _SpatialFakeSource([
        _FakeFeature(10, {"zone": "a"}, {"type": "Point", "coordinates": [-122.49, 37.71]}),
        _FakeFeature(11, {"zone": "b"}, {"type": "Point", "coordinates": [-122.46, 37.73]}),
    ])
    return _SpatialFakeClient({("svc", 0): target, ("svc", 1): selector}), target, selector


def test_select_by_location_intersect_updates_alias_and_counts() -> None:
    client, target, _ = _make_client()
    honua_gp.configure(client=client)
    honua_gp.management.MakeFeatureLayer("honua://services/svc/0", "roads_lyr")

    sel = honua_gp.management.SelectLayerByLocation("roads_lyr", "INTERSECT", "honua://services/svc/1")

    assert sel.layer_name == "roads_lyr"
    assert sel.count == 2
    assert int(sel) == 2
    assert sel.object_ids == (1, 3)
    assert honua_gp.get_session().get_layer("roads_lyr").selection == {1, 3}
    assert honua_gp.management.GetCount("roads_lyr") == 2
    assert len(target.spatial_queries) == 2
    assert all(q["relationship"] == "intersects" and q["in_sr"] == 4326 for q in target.spatial_queries)


def test_select_by_location_suffix_alias_and_distance_units() -> None:
    client, target, _ = _make_client()
    honua_gp.configure(client=client)
    honua_gp.management.MakeFeatureLayer("honua://services/svc/0", "roads_lyr")

    sel = honua_gp.SelectLayerByLocation_management(
        "roads_lyr", "WITHIN_A_DISTANCE", "honua://services/svc/1", search_distance="100 Yards"
    )
    assert sel.count == 2
    assert target.spatial_queries[0]["relationship"] == "within-distance"
    assert target.spatial_queries[0]["distance"] == pytest.approx(91.44)
    assert target.spatial_queries[0]["units"] == "meters"


@pytest.mark.parametrize(
    ("overlap_type", "expected_rel"),
    [
        ("CONTAINS", "within"),
        ("COMPLETELY_CONTAINS", "within"),
        ("WITHIN", "contains"),
        ("COMPLETELY_WITHIN", "contains"),
        ("BOUNDARY_TOUCHES", "touches"),
        ("CROSSED_BY_THE_OUTLINE_OF", "crosses"),
        ("OVERLAPS", "overlaps"),
        ("ARE_IDENTICAL_TO", "esriSpatialRelEquals"),
        ("ENVELOPE_INTERSECTS", "envelope-intersects"),
    ],
)
def test_select_by_location_maps_overlap_types_with_correct_direction(
    overlap_type: str, expected_rel: str
) -> None:
    client, target, _ = _make_client()
    honua_gp.configure(client=client)
    honua_gp.management.MakeFeatureLayer("honua://services/svc/0", "roads_lyr")

    honua_gp.management.SelectLayerByLocation("roads_lyr", overlap_type, "honua://services/svc/1")
    assert target.spatial_queries[0]["relationship"] == expected_rel


def test_select_by_location_invert_and_empty_matches() -> None:
    client, _, _ = _make_client()
    honua_gp.configure(client=client)
    honua_gp.management.MakeFeatureLayer("honua://services/svc/0", "roads_lyr")

    inverted = honua_gp.management.SelectLayerByLocation(
        "roads_lyr", "INTERSECT", "honua://services/svc/1", invert_spatial_relationship="INVERT"
    )
    assert inverted.object_ids == (2,)
    assert inverted.count == 1

    far_point = {"type": "Point", "coordinates": [0.0, 0.0]}
    empty = honua_gp.management.SelectLayerByLocation("roads_lyr", "INTERSECT", far_point)
    assert empty.object_ids == ()
    assert empty.count == 0

    inverted_empty = honua_gp.management.SelectLayerByLocation(
        "roads_lyr", "INTERSECT", far_point, invert_spatial_relationship=True
    )
    assert inverted_empty.object_ids == (1, 2, 3)
    assert inverted_empty.count == 3


def test_select_by_location_selection_types_and_clear() -> None:
    client, _, _ = _make_client()
    honua_gp.configure(client=client)
    honua_gp.management.MakeFeatureLayer("honua://services/svc/0", "roads_lyr", where_clause="status = 'active'")

    sub = honua_gp.management.SelectLayerByLocation(
        "roads_lyr", "INTERSECT", "honua://services/svc/1", selection_type="SUBSET_SELECTION"
    )
    assert sub.object_ids == (1, 3)

    added = honua_gp.management.SelectLayerByLocation(
        "roads_lyr", "INTERSECT", {"type": "Point", "coordinates": [-122.475, 37.72]}, selection_type="ADD_TO_SELECTION"
    )
    assert added.object_ids == (1, 2, 3)

    cleared = honua_gp.management.SelectLayerByLocation("roads_lyr", selection_type="CLEAR_SELECTION")
    assert cleared.object_ids is None
    assert cleared.count == 3
    assert honua_gp.get_session().get_layer("roads_lyr").where == "status = 'active'"


def test_select_by_location_accepts_output_artifact_as_selector_but_rejects_as_target() -> None:
    client, _, _ = _make_client()
    honua_gp.configure(client=client)
    honua_gp.management.MakeFeatureLayer("honua://services/svc/0", "roads_lyr")
    artifact = OutputArtifact(
        function="analysis.Buffer",
        job_id="job-9",
        output_id="outputFeatureLayer",
        features=({"type": "Feature", "geometry": {"type": "Point", "coordinates": [-122.49, 37.71]}, "properties": {}},),
        srid=4326,
    )
    honua_gp.get_session().register_layer(
        LayerAlias(name="buf_out", source=artifact.source, kind="gp-output", output=artifact)
    )

    sel = honua_gp.management.SelectLayerByLocation("roads_lyr", "INTERSECT", "buf_out")
    assert sel.object_ids == (1,)
    assert sel.count == 1

    with pytest.raises(honua_gp.ExecuteError) as info:
        honua_gp.management.SelectLayerByLocation("buf_out", "INTERSECT", "honua://services/svc/1")
    assert info.value.error_kind == "unsupported_output_operation"


def test_select_by_location_switch_selection_is_unsupported_and_audited_once() -> None:
    client, _, _ = _make_client()
    honua_gp.configure(client=client)
    honua_gp.management.MakeFeatureLayer("honua://services/svc/0", "roads_lyr")

    with pytest.raises(honua_gp.HonuaGpUnsupportedError) as info:
        honua_gp.management.SelectLayerByLocation(
            "roads_lyr", "INTERSECT", "honua://services/svc/1", selection_type="SWITCH_SELECTION"
        )
    assert "SWITCH_SELECTION" in info.value.function
    audit_files = sorted(Path(os.environ["HONUA_GP_AUDIT_DIR"]).glob("audit-*.jsonl"))
    records = [json.loads(line) for line in audit_files[0].read_text(encoding="utf-8").splitlines() if line.strip()]
    switch_records = [r for r in records if "SelectLayerByLocation" in r["function"]]
    assert len(switch_records) == 1
    assert switch_records[0]["error_kind"] == "unsupported"


def test_select_by_location_validation_and_atomic_failure_rollback() -> None:
    client, target, _ = _make_client()
    honua_gp.configure(client=client)
    honua_gp.management.MakeFeatureLayer("honua://services/svc/0", "roads_lyr", where_clause="status = 'active'")

    with pytest.raises(honua_gp.HonuaGpConfigurationError):
        honua_gp.management.SelectLayerByLocation("missing_lyr", "INTERSECT", "honua://services/svc/1")
    with pytest.raises(honua_gp.HonuaGpConfigurationError):
        honua_gp.management.SelectLayerByLocation("roads_lyr", "CLOSEST", "honua://services/svc/1")
    with pytest.raises(honua_gp.HonuaGpConfigurationError):
        honua_gp.management.SelectLayerByLocation("roads_lyr", "WITHIN_A_DISTANCE", "honua://services/svc/1")
    with pytest.raises(honua_gp.HonuaGpConfigurationError):
        honua_gp.management.SelectLayerByLocation(
            "roads_lyr", "CONTAINS", "honua://services/svc/1", search_distance="10 Meters"
        )
    with pytest.raises(honua_gp.HonuaGpConfigurationError):
        honua_gp.management.SelectLayerByLocation(
            "roads_lyr", "INTERSECT", "honua://services/svc/1", invert_spatial_relationship="MAYBE"
        )

    target.fail_on_query = True
    with pytest.raises(honua_gp.ExecuteError):
        honua_gp.management.SelectLayerByLocation("roads_lyr", "INTERSECT", "honua://services/svc/1")
    alias = honua_gp.get_session().get_layer("roads_lyr")
    assert (alias.where, alias.selection) == ("status = 'active'", None)


@pytest.mark.parametrize("extra", [{"selection_type": "SWITCH_SELECTION"}, {"selection_typ": "SWITCH_SELECTION"}])
def test_a_misused_argument_is_reported_before_an_unsupported_selection_type(extra: dict[str, str]) -> None:
    with pytest.raises(honua_gp.HonuaGpConfigurationError, match="multiple values|unexpected keyword"):
        honua_gp.management.SelectLayerByLocation("lyr", "INTERSECT", None, None, "SWITCH_SELECTION", **extra)
