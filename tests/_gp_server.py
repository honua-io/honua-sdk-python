"""An offline server that runs every geoprocessing job at once, and the two clients to call it with."""

from __future__ import annotations

import asyncio
import base64
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

import httpx

from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk.geoprocessing import CrsReference, WaitOptions

_BASE_URL = "https://gp.example.test"
AT_ONCE = WaitOptions(poll_interval=0.0, timeout=5.0)
WEB_MERCATOR = CrsReference.from_epsg(3857)
UTM_4N = CrsReference.from_epsg(32604)
POINT = {"type": "Feature", "properties": {"zone": "A"}, "geometry": {"type": "Point", "coordinates": [1.0, 2.0]}}
FEATURES: dict[str, Any] = {"type": "FeatureCollection", "features": [POINT]}
STREAM = "honua-feature-stream:v1;ndjson;path=/srv/s1.ndjson;count=9;bytes=2000000"

#: Runs one call on a sync or an async client and returns what it answers.
Run = Callable[["GpServer", Callable[[Any], Any]], Any]


def in_crs(srid: int, collection: Mapping[str, Any] = FEATURES) -> dict[str, Any]:
    label = {"schemaVersion": "honua.feature-crs/v1", "state": "known", "srid": srid}
    return {**collection, "honua:spatialReference": label}


def layer_output(value: Any) -> dict[str, Any]:
    return {"outputFeatureLayer": {"kind": "FeatureLayer", **value}}


@dataclass
class GpServer:
    """Runs every job at once, returns *answers* or a labelled collection, and stores its layers in *storage_srid*."""

    answers: dict[str, Any] = field(default_factory=dict)
    failing: str | None = None
    status_error: int | None = None
    storage_srid: int = 32604
    results_error: int | None = None
    offers_sink: bool = False
    is_slow: bool = False
    """Whether the server gives up on a synchronous execution, as it does after 30 seconds."""
    sent: list[tuple[str, dict[str, Any]]] = field(default_factory=list)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        parts = request.url.path.strip("/").split("/")
        if request.method == "POST":
            self.sent.append((parts[-2], json.loads(request.content)["inputs"]))
            if self.is_slow and "respond-async" not in request.headers.get("Prefer", ""):
                return httpx.Response(408, json={"title": "Synchronous execution did not complete", "status": 408})
            if self.failing == parts[-2] and "respond-async" not in request.headers.get("Prefer", ""):
                return self._refused(500)
            is_done_at_once = self.failing is None and self.status_error is None
            return httpx.Response(201, json=self._status("successful" if is_done_at_once else "accepted"))
        if parts[:3] == ["ogc", "features", "collections"]:
            crs = f"http://www.opengis.net/def/crs/EPSG/0/{self.storage_srid}"
            return httpx.Response(200, json={"id": parts[-1], "storageCrs": crs})
        if parts[-2] == "processes" and self.offers_sink:
            return httpx.Response(200, json={"id": parts[-1]})
        if parts[-2] == "processes":
            return httpx.Response(404, json={"title": "No such process", "status": 404})
        if parts[-1] == "results":
            return self._refused(self.results_error) if self.results_error is not None else self._results()
        if self.status_error is not None:
            return self._refused(self.status_error)
        return httpx.Response(200, json=self._status("failed" if self.last_process == self.failing else "successful"))

    @staticmethod
    def _refused(status: int) -> httpx.Response:
        return httpx.Response(status, json={"title": "Refused", "status": status})

    @property
    def last_process(self) -> str:
        return self.sent[-1][0]

    def _status(self, status: str) -> dict[str, Any]:
        job = {"jobID": f"job-{len(self.sent)}", "status": status, "processID": self.last_process}
        return {**job, "message": "Bad ring."} if status == "failed" else job

    def _results(self) -> httpx.Response:
        if self.last_process == self.failing:
            return httpx.Response(500, json={"title": "Job failed", "status": 500})
        default = layer_output({"value": in_crs(self.storage_srid)})
        return httpx.Response(200, json=self.answers.get(self.last_process, default))


def runner(mode: str) -> Run:
    """Run a call on the sync client, or on the async client when *mode* is ``async``."""

    def run_sync(server: GpServer, call: Callable[[Any], Any]) -> Any:
        with HonuaClient(_BASE_URL, transport=httpx.MockTransport(server), max_retries=0) as client:
            return call(client.geoprocessing())

    def run_async(server: GpServer, call: Callable[[Any], Any]) -> Any:
        async def main() -> Any:
            async with AsyncHonuaClient(_BASE_URL, transport=httpx.MockTransport(server), max_retries=0) as client:
                return await call(client.geoprocessing())

        return asyncio.run(main())

    return run_async if mode == "async" else run_sync


def _decoded(uri: str) -> dict[str, Any]:
    decoded: dict[str, Any] = json.loads(base64.b64decode(uri.split(",", 1)[1]))
    return decoded


def srid_of(uri: str) -> int | None:
    label = _decoded(uri).get("honua:spatialReference")
    return label["srid"] if label else None
