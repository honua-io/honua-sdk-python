"""Build OGC Processes paths, execution payloads and Honua raster plans without I/O."""

from __future__ import annotations

import base64
import json
import uuid
from collections.abc import Mapping
from typing import Any

from ._geoprocessing_models import LayerReference
from ._geoprocessing_results import RasterReference
from ._http import encode_path_segment

JsonObject = dict[str, Any]


def _execute_payload(
    inputs: Mapping[str, Any],
    *,
    response_mode: str | None,
    outputs: Mapping[str, Any] | None = None,
) -> JsonObject:
    payload: JsonObject = {"inputs": dict(inputs)}
    if outputs is not None:
        payload["outputs"] = dict(outputs)
    if response_mode is not None:
        payload["response"] = response_mode
    return payload


def _stringify(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _layer_inputs(reference: LayerReference, parameters: Mapping[str, Any] | None) -> JsonObject:
    inputs = reference.to_inputs()
    if parameters:
        for key, value in parameters.items():
            # The server canonicalizes non-string inputs to strings; pass
            # booleans/numbers through as JSON-friendly strings for clarity.
            inputs[key] = value if isinstance(value, str) else _stringify(value)
    return inputs


def _plan_inputs(plan: Mapping[str, Any]) -> JsonObject:
    """Wrap an analysis plan into the canonical process ``inputs`` bag."""
    return {"plan": dict(plan)}


def _zone_inputs(zones: LayerReference) -> JsonObject:
    """Project a zone-polygon layer onto the ``zones`` raster-process input.

    ``raster.zonal-statistics`` reads its zone polygons as a **base64-encoded
    GeoJSON ``FeatureCollection``** under the flat ``zones`` parameter (confirmed
    via ``GdalRasterZonalStatisticsJobExecutor`` ->
    ``GdalJobInputReader.TryGetBase64Input(parameters, "zones", ...)``). This is
    a *different* wire shape from a vector process's ``inputGeoJson`` (raw JSON
    string), so zones are encoded here rather than via ``LayerReference.to_inputs``.
    Layer-resolved zones (``zonesLayerId``) are deferred server-side, so only an
    inline-GeoJSON :class:`LayerReference` is accepted.
    """
    if zones.kind != "inlineGeoJson" or zones.inline_geojson is None:
        raise ValueError(
            "zones must be an inline-GeoJSON LayerReference "
            "(LayerReference.from_geojson(...)); layer-resolved zones are deferred server-side."
        )
    payload = json.dumps(zones.inline_geojson, separators=(",", ":")).encode("utf-8")
    return {"zones": base64.b64encode(payload).decode("ascii")}


def _raster_process_inputs(
    raster: RasterReference,
    zones: LayerReference | None,
    parameters: Mapping[str, Any] | None,
) -> JsonObject:
    """Build the flat raster-process ``inputs`` bag (raster + zones + parameters)."""
    inputs: JsonObject = dict(raster.to_inputs())
    if zones is not None:
        inputs.update(_zone_inputs(zones))
    if parameters:
        for key, value in parameters.items():
            inputs[key] = value if isinstance(value, str) else _stringify(value)
    return inputs


def _raster_plan(process_id: str, inputs: Mapping[str, Any], plan_id: str) -> JsonObject:
    """Wrap a raster-process invocation as a single-step canonical plan.

    Raster/surface process ids 404 on direct execution, so they are submitted as
    one ``geoprocess`` step inside the ``honua-geoprocessing`` process's ``plan``
    input (shape confirmed against
    ``OgcProcessesExecutionSubmissionTests``).
    """
    return {
        "planId": plan_id,
        "steps": [
            {
                "stepId": "s1",
                "kind": "geoprocess",
                "processId": process_id,
                "inputs": dict(inputs),
            }
        ],
    }


def _default_plan_id(process_id: str) -> str:
    """Generate a reasonable, unique ``planId`` for an auto-wrapped raster step."""
    return f"raster-{process_id}-{uuid.uuid4().hex[:12]}"


def _processes_path(root: str) -> str:
    return f"{root}/processes"


def _process_path(root: str, process_id: str) -> str:
    return f"{root}/processes/{encode_path_segment(process_id)}"


def _execution_path(root: str, process_id: str) -> str:
    return f"{_process_path(root, process_id)}/execution"


def _job_path(root: str, job_id: str) -> str:
    return f"{root}/jobs/{encode_path_segment(job_id)}"


def _job_results_path(root: str, job_id: str) -> str:
    return f"{_job_path(root, job_id)}/results"
