"""The OGC API Processes endpoints of the offline server."""

from __future__ import annotations

import base64

import httpx

from tests.test_coverages import FIXTURES
from tests.test_geoprocessing_fluent import _MockFluentGpServer

_RASTER = {
    "coverage": {
        "value": base64.b64encode((FIXTURES / "none_uint8.tif").read_bytes()).decode("ascii"),
        "mediaType": "image/tiff; application=geotiff",
    }
}
_RASTER_PROCESS = "surface.slope"
#: The process through which the SDK runs every raster process.
_PLAN_PROCESS = "honua-geoprocessing"
_EARLIER_JOB = "job-id"
_VECTOR_PROCESSES = ("analytics.buffer-aggregate", "overlay.clip", "analytics.buffer-aggregate-managed")


class ProcessServer(_MockFluentGpServer):
    """Runs every process at once, and remembers one job from before the example started."""

    def __init__(self) -> None:
        super().__init__(jobs={_EARLIER_JOB: (_RASTER_PROCESS, _RASTER)}, layer_srid=4326)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if not path.startswith("/ogc/processes/"):
            return httpx.Response(404)
        if path == "/ogc/processes/processes":
            return httpx.Response(200, json={"processes": [{"id": name, "title": name} for name in _VECTOR_PROCESSES]})
        if path == "/ogc/processes/jobs":
            jobs = [{"jobID": job_id, "status": "successful", "processID": process} for job_id, (process, _) in self.jobs.items()]
            return httpx.Response(200, json={"jobs": jobs, "links": []})
        if path.startswith("/ogc/processes/jobs/") and path.split("/")[4] not in self.jobs:
            return httpx.Response(404)
        if request.method == "DELETE":
            return httpx.Response(200, json={"jobID": path.rsplit("/", 1)[-1], "status": "dismissed"})
        response = self.handle(request)
        if path == f"/ogc/processes/processes/{_PLAN_PROCESS}/execution":
            self.jobs[response.json()["jobID"]] = (_RASTER_PROCESS, _RASTER)
        return response
