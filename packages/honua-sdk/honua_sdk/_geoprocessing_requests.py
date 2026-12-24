"""Build OGC Processes paths, execution payloads and Honua raster plans without I/O."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

from ._feature_crs import WGS84_SRID, collection_in_data_uri, declared_srid
from ._geoprocessing_models import LayerReference
from ._geoprocessing_raster_analytics import encode_zones_base64
from ._geoprocessing_results import RasterReference
from ._http import encode_path_segment
from ._wkb import geojson_to_base64_wkb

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


#: The geometry input of each ``geometry.*`` process that does not call it ``wkb``.
_GEOMETRY_INPUTS = {
    "geometry.clip": "targetWkb",
    "geometry.difference": "targetWkb",
    "geometry.dissolve": "wkbs",
    "geometry.intersect": "targetWkb",
    "geometry.union": "wkbs",
}
_GEOMETRY_LIST_INPUT = "wkbs"


def takes_one_geometry(process_id: str) -> bool:
    """Whether *process_id* is a ``geometry.*`` process that works on a single geometry."""
    return process_id.startswith("geometry.") and _GEOMETRY_INPUTS.get(process_id) != _GEOMETRY_LIST_INPUT


def _parameter_value(name: str, value: Any) -> Any:
    """Write one process parameter the way the server reads it.

    The server takes a list of names or ids as comma-separated text. It reads a list of geometries, and anything
    with an object in it, as JSON.
    """
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, tuple)):
        is_flat = not any(isinstance(item, (Mapping, list, tuple)) for item in value)
        return ",".join(str(item) for item in value) if is_flat and name != _GEOMETRY_LIST_INPUT else list(value)
    return value if isinstance(value, Mapping) else str(value)


def _parameter_inputs(parameters: Mapping[str, Any] | None) -> JsonObject:
    """Write the parameters that have a value; the server refuses an input that is null."""
    given = (parameters or {}).items()
    return {name: _parameter_value(name, value) for name, value in given if value is not None}


def _layer_inputs(process_id: str, layer: LayerReference, parameters: Mapping[str, Any] | None) -> JsonObject:
    """Build the inputs of a process that runs on the features of *layer*."""
    features = _geometry_inputs(process_id, layer) if process_id.startswith("geometry.") else layer.to_inputs()
    return {**features, **_parameter_inputs(parameters)}


def _geometry_inputs(process_id: str, layer: LayerReference) -> JsonObject:
    """Send the geometries of an inline layer to a ``geometry.*`` process, which takes no layer."""
    collection = collection_in_data_uri(layer.to_input_uri(process_id=process_id))
    if collection is None:
        raise ValueError(f"{process_id} takes geometries, so it needs inline features rather than a stored artifact.")
    geometries = [feature["geometry"] for feature in collection["features"] if feature.get("geometry") is not None]
    name = _GEOMETRY_INPUTS.get(process_id, "wkb")
    srid_name = "fromSrid" if process_id == "geometry.project" else "srid"
    srid = {srid_name: str(declared_srid(collection) or WGS84_SRID)}
    if name == _GEOMETRY_LIST_INPUT:
        return {name: [geojson_to_base64_wkb(geometry) for geometry in geometries], **srid}
    if len(geometries) != 1:
        raise ValueError(
            f"{process_id} works on one geometry, but the layer has {len(geometries)}. Run it once for each feature, "
            "or use execute_dataframe(), which does that for each row."
        )
    return {name: geojson_to_base64_wkb(geometries[0]), **srid}


def geometry_output_srid(inputs: Mapping[str, Any]) -> int:
    """The coordinate system in which a ``geometry.*`` process answers a request with *inputs*."""
    return int(inputs.get("toSrid") or inputs.get("srid") or inputs.get("fromSrid") or WGS84_SRID)


def _plan_inputs(plan: Mapping[str, Any]) -> JsonObject:
    """Wrap an analysis plan into the canonical process ``inputs`` bag."""
    return {"plan": dict(plan)}


def _raster_process_inputs(
    raster: RasterReference,
    zones: LayerReference | None,
    parameters: Mapping[str, Any] | None,
) -> JsonObject:
    """Build the flat raster-process ``inputs`` bag (raster + zones + parameters)."""
    inputs: JsonObject = dict(raster.to_inputs())
    if zones is not None:
        inputs["zones"] = encode_zones_base64(zones)
    return {**inputs, **_parameter_inputs(parameters)}


def _raster_plan(process_id: str, inputs: Mapping[str, Any], plan_id: str) -> JsonObject:
    """Wrap a raster-process invocation as a single-step canonical plan.

    The raster processes are submitted as one ``geoprocess`` step inside the ``plan`` input of the
    ``honua-geoprocessing`` process.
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
