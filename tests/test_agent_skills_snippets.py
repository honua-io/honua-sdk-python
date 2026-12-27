"""Execute every Python code snippet in docs/agent-skills/*.md against a loopback mock server."""

from __future__ import annotations

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

ROOT = Path(__file__).resolve().parent.parent
SKILLS_DIR = ROOT / "docs" / "agent-skills"
SKILL_FILES = (
    "connect-data.md",
    "spatial-queries-and-edits.md",
    "agent-tools-workflow.md",
)
PYTHON_FENCE_RE = re.compile(r"```python\n(.*?)```", re.DOTALL)


_STATIC_GET_RESPONSES: dict[str, dict[str, Any]] = {
    "/api/v1/capabilities": {
        "serverVersion": "1.0.0",
        "protocols": ["geoservices-feature-service", "ogc-features", "ogc-processes"],
        "features": {"ogcProcesses": True, "geoservices": True},
    },
    "/rest/services": {
        "services": [{"name": "maui-parcels", "type": "FeatureServer"}],
    },
    "/rest/services/maui-parcels/FeatureServer": {
        "layers": [{"id": 1, "name": "Parcels", "geometryType": "esriGeometryPolygon"}],
        "tables": [],
    },
    "/rest/services/maui-parcels/FeatureServer/1": {
        "id": 1,
        "name": "Parcels",
        "geometryType": "esriGeometryPolygon",
        "objectIdField": "objectid",
        "fields": [
            {"name": "objectid", "type": "esriFieldTypeOID"},
            {"name": "tmk_txt", "type": "esriFieldTypeString"},
            {"name": "taxacres", "type": "esriFieldTypeDouble"},
            {"name": "zone_code", "type": "esriFieldTypeString"},
        ],
        "extent": {
            "xmin": -156.7,
            "ymin": 20.5,
            "xmax": -156.0,
            "ymax": 21.1,
            "spatialReference": {"wkid": 4326},
        },
    },
    "/ogc/processes/geometry.buffer": {"id": "geometry.buffer", "title": "Buffer"},
    "/ogc/jobs/job-1": {"jobID": "job-1", "status": "successful"},
    "/ogc/jobs/job-1/results": {"buffered": {"type": "FeatureCollection", "features": []}},
}


def _layer_query_payload(params: dict[str, list[str]]) -> dict[str, Any]:
    if params.get("returnCountOnly") == ["true"]:
        return {"count": 2}
    if "outStatistics" in params:
        return {
            "features": [
                {"attributes": {"zone_code": "R-1", "total_acres": 3.5, "parcel_count": 2, "total": 3.5}},
            ]
        }
    return {
        "objectIdFieldName": "objectid",
        "geometryType": "esriGeometryPolygon",
        "spatialReference": {"wkid": 4326},
        "features": [
            {"attributes": {"objectid": 1, "tmk_txt": "237004006", "taxacres": 1.5, "zone_code": "R-1"}},
            {"attributes": {"objectid": 2, "tmk_txt": "237004007", "taxacres": 2.0, "zone_code": "R-1"}},
        ],
        "exceededTransferLimit": False,
    }


def _ogc_items_payload(params: dict[str, list[str]]) -> dict[str, Any]:
    filter_val = params.get("filter", [""])[0]
    assert "taxacres > 1" in filter_val
    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "id": "1",
                "properties": {"tmk_txt": "237004006", "taxacres": 1.5},
                "geometry": None,
            }
        ],
        "numberMatched": 1,
        "numberReturned": 1,
    }


class _MockHonuaHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        return

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        parsed = urlsplit(self.path)
        params = parse_qs(parsed.query)
        path = parsed.path

        if path in _STATIC_GET_RESPONSES:
            self._send_json(200, _STATIC_GET_RESPONSES[path])
            return

        if path == "/rest/services/maui-parcels/FeatureServer/1/query":
            self._send_json(200, _layer_query_payload(params))
            return

        if path == "/ogc/features/collections/maui-parcels/items":
            self._send_json(200, _ogc_items_payload(params))
            return

        self._send_json(404, {"error": f"Unhandled path: {path}"})

    def do_POST(self) -> None:
        parsed = urlsplit(self.path)
        length = int(self.headers.get("Content-Length", "0"))
        _ = self.rfile.read(length)

        if parsed.path == "/rest/services/maui-parcels/FeatureServer/1/applyEdits":
            # Intentional HTTP 200 partial failure: add succeeds, update fails.
            self._send_json(
                200,
                {
                    "addResults": [{"objectId": 99, "success": True}],
                    "updateResults": [
                        {
                            "objectId": 42,
                            "success": False,
                            "error": {"code": 1019, "description": "Lock conflict"},
                        }
                    ],
                    "deleteResults": [],
                },
            )
            return

        if parsed.path == "/ogc/processes/processes/geometry.buffer/execution":
            self._send_json(200, {"buffered": {"type": "FeatureCollection", "features": []}})
            return

        self._send_json(404, {"error": f"Unhandled POST path: {parsed.path}"})


@pytest.fixture()
def mock_server() -> Any:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _MockHonuaHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    try:
        yield f"http://{host}:{port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def _extract_blocks(filename: str) -> list[str]:
    text = (SKILLS_DIR / filename).read_text(encoding="utf-8")
    blocks = PYTHON_FENCE_RE.findall(text)
    assert blocks, f"No python code blocks found in {filename}"
    return blocks


@pytest.mark.parametrize("filename", SKILL_FILES)
def test_skill_draft_stays_within_line_budget(filename: str) -> None:
    path = SKILLS_DIR / filename
    assert path.is_file()
    line_count = len(path.read_text(encoding="utf-8").splitlines())
    assert line_count <= 100, f"{filename} has {line_count} lines (budget: <= 100)"


def _run_snippet(code: str, filename: str) -> None:
    # Execute checked-in Markdown documentation snippets against the local loopback mock server.
    exec(compile(code, filename, "exec"), {})  # noqa: S102


def test_connect_data_snippets_execute(
    mock_server: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("HONUA_BASE_URL", mock_server)
    blocks = _extract_blocks("connect-data.md")
    assert len(blocks) == 2
    for code in blocks:
        _run_snippet(code, "connect-data.md")
    out = capsys.readouterr().out
    assert "services: ['maui-parcels']" in out
    assert "geoservices: 2 returned: 2" in out
    assert "ogc: 1" in out
    assert "async_count: 2" in out


def test_spatial_queries_and_edits_snippets_execute(
    mock_server: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("HONUA_BASE_URL", mock_server)
    blocks = _extract_blocks("spatial-queries-and-edits.md")
    assert len(blocks) == 2
    for code in blocks:
        _run_snippet(code, "spatial-queries-and-edits.md")
    out = capsys.readouterr().out
    assert "bbox_hits: 2 point_hits: 2" in out
    assert "'total_acres': 3.5" in out
    assert "partial_failure: [{'code': 1019, 'description': 'Lock conflict'}]" in out


def test_agent_tools_workflow_snippets_execute(
    mock_server: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("HONUA_BASE_URL", mock_server)
    monkeypatch.setenv("HONUA_ALLOW_PRIVATE_NETWORKS", "1")
    blocks = _extract_blocks("agent-tools-workflow.md")
    assert len(blocks) == 2
    for code in blocks:
        _run_snippet(code, "agent-tools-workflow.md")
    out = capsys.readouterr().out
    assert "layers_ok: True" in out
    assert "stats_ok: True" in out
    assert "bad_ok: False" in out
    assert "gp_ok: True" in out


def test_documented_traps_fail_explicitly(mock_server: str) -> None:
    from honua_sdk import HonuaCapabilityNotSupportedError, Query, connect
    from honua_sdk.agent_tools import AgentSafetyPolicy, HonuaAgentToolkit, ToolkitOptions

    with connect(mock_server) as client:
        with pytest.raises(HonuaCapabilityNotSupportedError, match="include_geometry=False"):
            client.collection("maui-parcels", protocol="ogc-features").query(Query(include_geometry=False))

        with pytest.raises(ValueError, match="either bbox or spatial_filter"):
            client.layer("maui-parcels", 1).query(
                Query(
                    bbox=(-156.5, 20.7, -156.3, 20.9),
                    spatial_filter={"geometry": {"x": -156.45, "y": 20.88}},
                )
            )

        default_toolkit = HonuaAgentToolkit(client, ToolkitOptions(policy=AgentSafetyPolicy()))
        names = [tool["function"]["name"] for tool in default_toolkit.to_openai_tools()]
        assert "honua_gp_execute" not in names
        blocked = default_toolkit.invoke("honua_list_layers", {"service_id": "maui-parcels"})
        assert blocked.ok is False
        assert blocked.error is not None
        assert blocked.error.code == "agent.safety.ssrf_blocked"
