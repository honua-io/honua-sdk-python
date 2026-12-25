"""Build OGC Processes paths, execution payloads and Honua raster plans without I/O."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Collection, Mapping
from functools import partial
from typing import Any

from ._feature_crs import (
    WGS84_SRID,
    as_feature_collection,
    collection_in_data_uri,
    declared_srid,
    is_unlabelled,
    srid_of_crs_uri,
    with_srid,
)
from ._geoprocessing_models import (
    ArtifactReference,
    CrsReference,
    LayerReference,
    encode_geojson_data_uri,
    labelled_data_uri,
)
from ._geoprocessing_raster_analytics import encode_zones_base64
from ._geoprocessing_results import RasterReference
from ._http import encode_path_segment
from ._wkb import geojson_to_base64_wkb
from .errors import HonuaError, HonuaInvalidArgumentError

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
_BOUNDARY_INPUT = "boundary"
_BOUNDARY_SRID_INPUT = "boundarySrid"
_GROUP_KEYS_INPUT = "groupKeys"
_JSON_LIST_INPUTS = frozenset({_GEOMETRY_LIST_INPUT, _GROUP_KEYS_INPUT})
_JSON_INPUTS = frozenset({"geometry", "outStatistics"})
_PAIR_LIST_INPUTS = frozenset({"aggregates", "fieldMap", "remap", "statistics"})
_LAYER_SRID_INPUTS = ("fromSrid", "sourceCrs")
_OUTPUT_SRID_INPUTS = ("toSrid", "targetSrid", "outSrid")


def takes_one_geometry(process_id: str) -> bool:
    """Whether *process_id* is a ``geometry.*`` process that works on a single geometry."""
    return process_id.startswith("geometry.") and _GEOMETRY_INPUTS.get(process_id) != _GEOMETRY_LIST_INPUT


def _parameter_value(name: str, value: Any) -> Any:
    """Write one process parameter the way the server reads it.

    The server takes a list of names or ids as comma-separated text, and a list of pairs such as ``population:sum`` as
    text separated by semicolons. Empty text means that the parameter is not given, so an empty list is refused. Only
    a few parameters are read as JSON. A feature collection keeps the coordinate system it names.
    """
    if isinstance(value, Mapping) and value.get("type") == "FeatureCollection":
        return with_srid(value)
    if hasattr(value, "tolist"):
        value = value.tolist()
    is_list = isinstance(value, (list, tuple, set, frozenset))
    if name in _JSON_LIST_INPUTS and is_list:
        return list(value)
    if name in _JSON_INPUTS and (is_list or isinstance(value, Mapping)):
        return value
    if isinstance(value, Mapping) or (is_list and any(isinstance(item, (Mapping, list, tuple)) for item in value)):
        raise ValueError(f"{name} takes text, a number, a flat list or a feature collection, not objects or lists.")
    return _list_text(name, value) if is_list else _parameter_text(name, value)


def _list_text(name: str, value: Collection[Any]) -> str:
    if not value:
        raise ValueError(f"The list for {name} is empty, which the server reads as no {name} at all. Leave it out.")
    if None in value:
        raise ValueError(f"The list for {name} has an item that is None.")
    texts = [_parameter_text(name, item) for item in value]
    has_pairs = name in _PAIR_LIST_INPUTS and any(":" in text for text in texts)
    return (";" if has_pairs else ",").join(texts)


def _parameter_text(name: str, value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, LayerReference):
        return value.to_input_uri(process_id=name)
    if isinstance(value, ArtifactReference):
        return value.to_input_value()
    if name.lower().endswith("srid") and (srid := srid_of_crs_uri(value)) is not None:
        return str(srid)
    return value.to_srid_str() if isinstance(value, CrsReference) else labelled_data_uri(str(value))


def _parameter_inputs(parameters: Mapping[str, Any] | None) -> JsonObject:
    """Write the parameters that have a value; the server refuses an input that is null."""
    given = {name: value for name, value in (parameters or {}).items() if value is not None}
    boundary = given.pop(_BOUNDARY_INPUT, None)
    inputs = {name: _parameter_value(name, value) for name, value in given.items()}
    return inputs if boundary is None else {**inputs, **_boundary_inputs(boundary, inputs.get(_BOUNDARY_SRID_INPUT))}


def _boundary_inputs(boundary: Any, stated_srid: str | None) -> JsonObject:
    """Send the shape that cuts a raster together with the coordinate system it names."""
    if not isinstance(boundary, (Mapping, LayerReference)):
        return {_BOUNDARY_INPUT: _parameter_text(_BOUNDARY_INPUT, boundary)}
    geometry, srid = _shape_and_srid(_BOUNDARY_INPUT, boundary)
    if None not in (srid, stated_srid) and srid != stated_srid:
        raise ValueError(f"The boundary is in EPSG:{srid}, but {_BOUNDARY_SRID_INPUT} is {stated_srid}.")
    known = srid or stated_srid or _assumed_srid(boundary)
    return {_BOUNDARY_INPUT: geometry, **({_BOUNDARY_SRID_INPUT: known} if known else {})}


def _layer_inputs(process_id: str, layer: LayerReference, parameters: Mapping[str, Any] | None) -> JsonObject:
    """Build the inputs of a process that runs on the features of *layer*."""
    if process_id == "conversion.feature-project" and layer.kind != "catalogLayer":
        raise HonuaInvalidArgumentError(
            "conversion.feature-project accepts catalog layers only; pass a StorageLayerId "
            "or catalogLayer LayerReference."
        )
    if not process_id.startswith("geometry."):
        selected, given = layer.to_inputs(), _parameter_inputs(parameters)
        twice = sorted(name for name in set(selected) & set(given) if selected[name] != given[name])
        if twice:
            raise ValueError(f"Both the layer and the parameters set {', '.join(twice)}. Set it in one place.")
        inputs = {**selected, **given}
        stated = [name for name in _LAYER_SRID_INPUTS if name in inputs]
        if stated and layer.kind != "catalogLayer":
            features = collection_in_data_uri(layer.to_input_uri(process_id=process_id)) or {}
            for name in stated:
                _refuse_two_srids(declared_srid(features), name, inputs[name])
        return inputs
    srid_name = "fromSrid" if process_id == "geometry.project" else "srid"
    shapes = {name: value for name, value in (parameters or {}).items() if _is_shape(name, value)}
    others = {name: value for name, value in (parameters or {}).items() if name not in shapes}
    inputs = _parameter_inputs(others)
    geometries_in, own_srid = _geometry_inputs(process_id, layer)
    srid = inputs.setdefault(srid_name, str(own_srid or WGS84_SRID))
    _refuse_two_srids(own_srid, srid_name, srid)
    inputs = {**geometries_in, **inputs, **{name: _shape_wkb(name, value, srid) for name, value in shapes.items()}}
    keys, geometries = inputs.get(_GROUP_KEYS_INPUT), inputs.get(_GEOMETRY_LIST_INPUT, ())
    if isinstance(keys, list) and len(keys) != len(geometries):
        raise ValueError(
            f"{process_id} needs one group key for each geometry, but got {len(keys)} keys for {len(geometries)} "
            "geometries. Leave out the features without a geometry, and their keys."
        )
    return inputs


def _geometry_inputs(process_id: str, layer: LayerReference) -> tuple[JsonObject, int | None]:
    """The geometries of an inline layer, as a ``geometry.*`` process takes them, and the system the layer names."""
    collection = collection_in_data_uri(layer.to_input_uri(process_id=process_id))
    if collection is None:
        raise ValueError(f"{process_id} takes geometries, so it needs inline features rather than a stored artifact.")
    geometries = [feature["geometry"] for feature in collection["features"] if feature.get("geometry") is not None]
    name = _GEOMETRY_INPUTS.get(process_id, "wkb")
    declared = declared_srid(collection)
    if declared is None and not is_unlabelled(collection):
        raise ValueError(f"The features say that their coordinate system is unknown, so {process_id} cannot use them.")
    if name == _GEOMETRY_LIST_INPUT:
        return {name: [geojson_to_base64_wkb(geometry) for geometry in geometries]}, declared
    if len(geometries) != 1:
        raise ValueError(
            f"{process_id} works on one geometry, but the layer has {len(geometries)}. Run it once for each feature, "
            "or use execute_dataframe(), which does that for each row."
        )
    return {name: geojson_to_base64_wkb(geometries[0])}, declared


def _refuse_two_srids(own_srid: int | None, srid_name: str, stated_srid: str) -> None:
    if own_srid is not None and str(own_srid) != str(srid_of_crs_uri(stated_srid) or stated_srid):
        raise ValueError(f"The features are in EPSG:{own_srid}, but {srid_name} is {stated_srid}.")


def _is_shape(name: str, value: Any) -> bool:
    return name.endswith("Wkb") and isinstance(value, (Mapping, LayerReference))


def _shape_wkb(name: str, shape: Mapping[str, Any] | LayerReference, srid: str) -> str:
    """Encode the second geometry of a ``geometry.*`` process, which works in the one coordinate system *srid*."""
    geometry, named_srid = _shape_and_srid(name, shape)
    own_srid = named_srid or _assumed_srid(shape)
    if own_srid not in (None, srid):
        raise ValueError(
            f"{name} is in EPSG:{own_srid}, but the features it is used on are in EPSG:{srid}. Reproject one first."
        )
    return geometry


def _assumed_srid(shape: Mapping[str, Any] | LayerReference) -> str | None:
    """Features without a named coordinate system are longitude and latitude. A bare geometry follows its target."""
    is_bare = isinstance(shape, Mapping) and shape.get("type") not in ("Feature", "FeatureCollection")
    return None if is_bare else str(WGS84_SRID)


def _shape_and_srid(name: str, shape: Mapping[str, Any] | LayerReference) -> tuple[str, str | None]:
    """The one geometry of *shape* as WKB, and the coordinate system it names."""
    if isinstance(shape, LayerReference):
        collection = collection_in_data_uri(shape.to_input_uri(process_id=name))
    else:
        collection = as_feature_collection(shape) or as_feature_collection(
            {**shape, "type": "Feature", "geometry": shape}
        )
    if collection is None or len(collection["features"]) != 1:
        raise ValueError(f"{name} takes one geometry or one inline feature.")
    srid = declared_srid(collection)
    if srid is None and not is_unlabelled(collection):
        raise ValueError(f"The coordinate system of {name} is unknown.")
    geometry = with_srid(collection)["features"][0]["geometry"]
    return geojson_to_base64_wkb(geometry), None if srid is None else str(srid)


def requested_output_srid(parameters: Mapping[str, Any] | None) -> int | None:
    """The coordinate system that *parameters* ask a process to answer in, when they name one."""
    inputs = _parameter_inputs({name: (parameters or {}).get(name) for name in _OUTPUT_SRID_INPUTS})
    return next((int(srid) for srid in inputs.values()), None)


def labelled_results(process_id: str, inputs: Mapping[str, Any], results: JsonObject) -> JsonObject:
    """Name the coordinate system of the features that *process_id* returned without one, as *inputs* state it."""
    srid = requested_output_srid(inputs)
    if srid is None and process_id.startswith("geometry."):
        srid = int(inputs.get("srid") or inputs.get("fromSrid") or WGS84_SRID)
    elif srid is None:
        srid = _inline_input_srid(inputs)
    if srid is None and "layerId" in inputs:
        return _labelled_members(results, partial(_refuse_unlabelled, process_id))
    return results if srid is None else _labelled_members(results, lambda _collection: srid)


def _refuse_unlabelled(process_id: str, collection: Mapping[str, Any]) -> None:
    """A catalog layer may be stored in any coordinate system, so nothing says what these coordinates mean."""
    if any(feature.get("geometry") for feature in collection["features"]):
        raise HonuaError(
            f"The server did not say which coordinate system the results of {process_id} are in, and the request names "
            "none. Read them as they are with submit() and results()."
        )


def _inline_input_srid(inputs: Mapping[str, Any]) -> int | None:
    features = inputs.get("input")
    collection = collection_in_data_uri(features) if isinstance(features, str) else None
    return None if collection is None else declared_srid(collection)


def labelled_by_process(results: JsonObject) -> JsonObject:
    """Name the coordinate system that a ``geometry.*`` process wrote into the properties of the features instead."""
    return _labelled_members(results, _srid_in_properties)


def _srid_in_properties(collection: Mapping[str, Any]) -> int | None:
    notes = [feature.get("properties") or {} for feature in collection["features"]]
    if not all(str(note.get("processId")).startswith("geometry.") for note in notes):
        return None
    srids = {note.get("toSrid") or note.get("inputSrid") for note in notes}
    srid = srids.pop() if len(srids) == 1 else None
    return srid if isinstance(srid, int) else None


def _labelled_members(results: JsonObject, srid_of: Callable[[Mapping[str, Any]], int | None]) -> JsonObject:
    if as_feature_collection(results) is not None:
        return {**results, **_labelled_output(results, srid_of)}
    return {name: _labelled_output(member, srid_of) for name, member in results.items()}


def _labelled_output(output: Any, srid_of: Callable[[Mapping[str, Any]], int | None]) -> Any:
    if isinstance(output, str):
        collection = collection_in_data_uri(output)
        srid = srid_of(collection) if collection is not None and is_unlabelled(collection) else None
        return output if collection is None or srid is None else encode_geojson_data_uri(with_srid(collection, srid))
    collection = as_feature_collection(output)
    if collection is not None:
        return dict(with_srid(output, srid_of(collection))) if is_unlabelled(output) else output
    if not isinstance(output, Mapping):
        return output
    return {**output, **{key: _labelled_output(output[key], srid_of) for key in ("value", "href") if key in output}}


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
