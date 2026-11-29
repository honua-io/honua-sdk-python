"""Shared fake transports and sample layers for promoted process-tool unit tests."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import honua_gp

ROADS_URI = "honua://services/test_service/0"
STUDY_URI = "honua://services/test_service/1"

SAMPLE_LAYERS: dict[str, list[dict[str, Any]]] = {
    ROADS_URI: [
        {"attributes": {"objectid": 1, "name": "alpha", "count": 5}, "geometry": {"x": -122.49, "y": 37.71}},
        {"attributes": {"objectid": 2, "name": "beta", "count": 10}, "geometry": {"x": -122.46, "y": 37.73}},
    ],
    STUDY_URI: [
        {
            "attributes": {"objectid": 1, "zone": "zone-a"},
            "geometry": {
                "rings": [[[-122.5, 37.7], [-122.5, 37.72], [-122.48, 37.72], [-122.48, 37.7], [-122.5, 37.7]]]
            },
        },
    ],
}


class FakeSource:
    def __init__(self, features: list[dict[str, Any]], query_log: list[dict[str, Any]]) -> None:
        self._features = features
        self._query_log = query_log

    def query(self, where: str | None = None, **options: Any) -> Any:
        self._query_log.append({"op": "query", "where": where, **options})
        return type("_QR", (), {"features": list(self._features), "total_count": len(self._features)})()

    def iter_features(self, where: str | None = None, **options: Any) -> Any:
        self._query_log.append({"op": "iter_features", "where": where, **options})
        yield from self._features


class FakeFeatureServer:
    def __init__(self, srid: int = 4326) -> None:
        self._srid = srid

    def schema(self, layer_id: int) -> Any:
        return type("_Schema", (), {"srid": self._srid, "layer_id": layer_id})()


class FakeClient:
    def __init__(self, layers: dict[str, list[dict[str, Any]]], *, srid: int = 4326) -> None:
        self._layers = layers
        self._srid = srid
        self.queries: list[dict[str, Any]] = []
        self.descriptors: list[dict[str, Any]] = []

    def source(self, descriptor: Mapping[str, Any]) -> FakeSource:
        desc = dict(descriptor)
        self.descriptors.append(desc)
        return FakeSource(self._layers.get(str(desc.get("id") or ""), []), self.queries)

    def feature_server(self, service_id: str) -> FakeFeatureServer:
        return FakeFeatureServer(self._srid)


class ScriptedProcesses:
    def __init__(self, *results: dict[str, Any], terminal_status: str = "successful") -> None:
        self._results = list(results)
        self._terminal_status = terminal_status
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def execute(self, process_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((process_id, payload))
        return {"processID": process_id, "jobID": f"job-{len(self.calls)}", "status": "accepted"}

    def job(self, job_id: str) -> dict[str, Any]:
        return {"jobID": job_id, "status": self._terminal_status}

    def job_results(self, job_id: str) -> dict[str, Any]:
        idx = int(job_id.rsplit("-", 1)[1]) - 1
        return self._results[idx] if idx < len(self._results) else fc_result([])

    def dismiss_job(self, job_id: str) -> None:
        return None


def fc_result(features: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "outputFeatureLayer": {
            "mediaType": "application/geo+json",
            "value": {
                "type": "FeatureCollection",
                "featureCount": len(features),
                "features": features,
            },
        }
    }


def copy_result(source_layer_id: int, layer_id: int, feature_count: int = 3) -> dict[str, Any]:
    return {
        "outputFeatureLayer": {
            "mediaType": "application/json",
            "value": {
                "processId": "data-management.copy-features",
                "sourceLayerId": source_layer_id,
                "layerId": layer_id,
                "featureCount": feature_count,
                "srid": 4326,
                "operationId": "op-1",
            },
        }
    }


def setup_session(
    layers: dict[str, list[dict[str, Any]]],
    *results: dict[str, Any],
    terminal_status: str = "successful",
) -> tuple[FakeClient, ScriptedProcesses]:
    client = FakeClient(layers)
    proc = ScriptedProcesses(*results, terminal_status=terminal_status)
    honua_gp.configure(client=client, processes_client=proc)
    honua_gp.env.workspace = "honua://services/test_service"
    honua_gp.env.overwriteOutput = True
    return client, proc
