"""Contract tests for Stage 2 Batch 2 (PY-049, PY-050, PY-064)."""

from __future__ import annotations

from typing import Any

import pytest

honua_gp = pytest.importorskip("honua_gp")
from honua_gp._errors import ExecuteError, HonuaGpConfigurationError
from honua_gp._output_artifact import read_output_artifact
from honua_gp._process_jobs import submit_and_wait
from honua_sdk import agent_tools
from honua_sdk.models import LayerSchema


class _SchemaSource:
    def __init__(self, schema: LayerSchema, rows: list[dict[str, Any]] | None = None) -> None:
        self._schema = schema
        self._rows = rows or []
        self.batches: list[list[dict[str, Any]]] = []

    def schema(self) -> LayerSchema:
        return self._schema

    def iter_features(self, *_args: Any, **_kwargs: Any) -> Any:
        return iter(self._rows)

    def apply_edits(self, *, adds: list[dict[str, Any]] | None = None, **_kwargs: Any) -> dict[str, Any]:
        batch = list(adds or ())
        self.batches.append(batch)
        return {"addResults": [{"objectId": i + 1, "success": True} for i in range(len(batch))]}


class _FakeClient:
    def __init__(self, source: _SchemaSource) -> None:
        self._source = source

    def source(self, _descriptor: Any) -> _SchemaSource:
        return self._source

    def feature_server(self, _service: Any) -> Any:
        class _Meta:
            def metadata(self) -> dict[str, Any]:
                return {"layers": [{"id": 0, "name": "parcels"}]}

        return _Meta()


def test_cursor_matches_field_names_case_insensitively_and_rejects_unknown_field() -> None:
    schema = LayerSchema.from_metadata(
        {
            "id": 0,
            "name": "roads",
            "geometryType": "esriGeometryPolyline",
            "objectIdField": "OBJECTID",
            "fields": [
                {"name": "OBJECTID", "type": "esriFieldTypeOID"},
                {"name": "NAME", "type": "esriFieldTypeString"},
            ],
        }
    )
    rows = [{"attributes": {"OBJECTID": 1, "NAME": "Main St"}}]
    honua_gp.configure(client=_FakeClient(_SchemaSource(schema, rows)))

    with honua_gp.da.SearchCursor("honua://services/roads/0", ["name"]) as cursor:
        assert list(cursor) == [("Main St",)]

    with pytest.raises(HonuaGpConfigurationError, match="Unknown field 'missing'.*NAME"):
        with honua_gp.da.SearchCursor("honua://services/roads/0", ["missing"]):
            pass


def test_cursor_refuses_centroid_write_to_line_or_polygon_layer() -> None:
    for geom_type in ("esriGeometryPolyline", "esriGeometryPolygon"):
        schema = LayerSchema.from_metadata(
            {
                "id": 0,
                "name": "shapes",
                "geometryType": geom_type,
                "objectIdField": "OBJECTID",
                "fields": [{"name": "OBJECTID", "type": "esriFieldTypeOID"}],
            }
        )
        honua_gp.configure(client=_FakeClient(_SchemaSource(schema)))
        with honua_gp.da.SearchCursor("honua://services/shapes/0", ["OID@", "SHAPE@XY"]) as cursor:
            assert list(cursor) == []
        with pytest.raises(HonuaGpConfigurationError, match="Cannot write centroid token"):
            with honua_gp.da.UpdateCursor("honua://services/shapes/0", ["OID@", "SHAPE@XY"]):
                pass
        with pytest.raises(HonuaGpConfigurationError, match="Cannot write centroid token"):
            with honua_gp.da.InsertCursor("honua://services/shapes/0", ["SHAPE@XY"]):
                pass


def test_insert_cursor_batches_5000_rows() -> None:
    schema = LayerSchema.from_metadata(
        {
            "id": 0,
            "name": "pts",
            "geometryType": "esriGeometryPoint",
            "objectIdField": "OBJECTID",
            "fields": [
                {"name": "OBJECTID", "type": "esriFieldTypeOID"},
                {"name": "label", "type": "esriFieldTypeString"},
            ],
        }
    )
    src = _SchemaSource(schema)
    honua_gp.configure(client=_FakeClient(src))
    with honua_gp.da.InsertCursor("honua://services/pts/0", ["label"]) as cursor:
        for i in range(5000):
            cursor.insertRow([f"p-{i}"])
    assert len(src.batches) == 10
    assert all(len(batch) == 500 for batch in src.batches)


def test_output_artifact_reads_target_srid_from_job_result() -> None:
    artifact = read_output_artifact(
        {
            "outputFeatureLayer": {
                "value": {
                    "type": "FeatureCollection",
                    "targetSrid": 3857,
                    "features": [],
                }
            }
        },
        function="management.Project",
        job_id="proj-1",
    )
    assert artifact.srid == 3857


def test_submit_and_wait_timeout_keeps_job_alive_with_resume_hint() -> None:
    class _SlowProcesses:
        def __init__(self) -> None:
            self.dismissed: list[str] = []

        def execute(self, _pid: str, _body: dict[str, Any]) -> dict[str, Any]:
            return {"jobID": "job-42", "status": "accepted"}

        def job(self, _jid: str) -> dict[str, Any]:
            return {"jobID": "job-42", "status": "running"}

        def dismiss_job(self, jid: str) -> None:
            self.dismissed.append(jid)

    proc = _SlowProcesses()
    with pytest.raises(ExecuteError) as exc_info:
        submit_and_wait(proc, "analytics.buffer", {}, function="analysis.Buffer", timeout=0.0, sleep=lambda _s: None)
    assert proc.dismissed == []
    assert exc_info.value.job_id == "job-42"  # type: ignore[attr-defined]
    assert "job-42" in str(exc_info.value)
    assert "resume" in str(exc_info.value)


def test_agent_tools_removes_raw_admin_bridge_exports() -> None:
    for removed in ("AdminToolFilter", "admin_tool_name", "build_admin_raw_tool_schemas", "DEFAULT_ADMIN_TOOL_PREFIX"):
        assert not hasattr(agent_tools, removed)
        assert removed not in agent_tools.__all__
