"""Shared fake transports and sample layers for promoted process-tool unit tests."""

from __future__ import annotations

from collections.abc import Mapping
from types import SimpleNamespace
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
    def __init__(self, srid: int = 4326, layer_srids: dict[int, int] | None = None) -> None:
        self._srid = srid
        self._layer_srids = layer_srids or {}

    def metadata(self) -> dict[str, Any]:
        return {"layers": [{"id": layer_id, "name": f"layer-{layer_id}"} for layer_id in range(4)]}

    def schema(self, layer_id: int) -> Any:
        srid = self._layer_srids.get(layer_id, self._srid)
        return SimpleNamespace(srid=srid, layer_id=layer_id, fields=ID_AND_SHAPE_FIELDS)


class FakeClient:
    def __init__(
        self,
        layers: dict[str, list[dict[str, Any]]],
        *,
        srid: int = 4326,
        layer_srids: dict[int, int] | None = None,
    ) -> None:
        self._layers = layers
        self._srid = srid
        self._layer_srids = layer_srids or {}
        self.queries: list[dict[str, Any]] = []
        self.descriptors: list[dict[str, Any]] = []

    def source(self, descriptor: Mapping[str, Any]) -> FakeSource:
        desc = dict(descriptor)
        self.descriptors.append(desc)
        return FakeSource(self._layers.get(str(desc.get("id") or ""), []), self.queries)

    def feature_server(self, service_id: str) -> FakeFeatureServer:
        return FakeFeatureServer(self._srid, self._layer_srids)


ID_AND_SHAPE_FIELDS = (
    {"name": "objectid", "type": "esriFieldTypeOID"},
    {"name": "shape", "type": "esriFieldTypeGeometry"},
)
"""The fields of a layer without attributes, which a spatial join has nothing to copy from."""


class NamedLayersClient:
    """Client base whose every service lists the layers these tests name, each without attributes."""

    layer_names = ("roads", "parcels", "shapes")

    def feature_server(self, service_id: str) -> NamedLayersClient:
        return self

    def schema(self, layer_id: int) -> Any:
        return SimpleNamespace(srid=None, layer_id=layer_id, fields=ID_AND_SHAPE_FIELDS)

    def metadata(self) -> dict[str, Any]:
        return {"layers": [{"id": layer_id, "name": name} for layer_id, name in enumerate(self.layer_names)]}


class NumberedLayersClient(NamedLayersClient):
    """Client whose every service lists layers 0 to 99."""

    layer_names = tuple(f"layer-{layer_id}" for layer_id in range(100))


class ScriptedProcesses:
    def __init__(self, *results: dict[str, Any], terminal_status: str = "successful") -> None:
        self._results = list(results)
        self._terminal_status = terminal_status
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def execute(self, process_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((process_id, payload))
        return {"processID": process_id, "jobID": f"job-{len(self.calls)}", "status": self._terminal_status}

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


def setup_session(
    layers: dict[str, list[dict[str, Any]]],
    *results: dict[str, Any],
    terminal_status: str = "successful",
    layer_srids: dict[int, int] | None = None,
) -> tuple[FakeClient, ScriptedProcesses]:
    client = FakeClient(layers, layer_srids=layer_srids)
    proc = ScriptedProcesses(*results, terminal_status=terminal_status)
    honua_gp.configure(client=client, processes_client=proc)
    honua_gp.env.workspace = "honua://services/test_service"
    honua_gp.env.overwriteOutput = True
    return client, proc
