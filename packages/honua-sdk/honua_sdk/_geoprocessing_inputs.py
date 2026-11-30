"""Pure input coercion and wire-parameter serialization for fluent vector geoprocessing."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from ._geoprocessing_lifecycle import ExecutionOptions
from ._geoprocessing_models import ArtifactReference, CrsReference, LayerReference, encode_geojson_data_uri

JsonObject = dict[str, Any]
LayerInput = LayerReference | int | Mapping[str, Any]
OverlayInput = LayerReference | ArtifactReference | Mapping[str, Any] | str

BUFFER_PROCESS_ID = "analytics.buffer-aggregate"
CLIP_PROCESS_ID = "overlay.clip"
DISSOLVE_PROCESS_ID = "analytics.buffer-aggregate-managed"
INTERSECT_PROCESS_ID = "overlay.intersect"
UNION_PROCESS_ID = "overlay.union"
ERASE_PROCESS_ID = "overlay.erase"


@dataclass(frozen=True)
class BufferOptions:
    """Typed options for vector buffer operations."""

    unit: str = "meters"
    dissolve: bool = False
    group_by_fields: Sequence[str] | None = None
    execution: ExecutionOptions | None = None


@dataclass(frozen=True)
class DissolveOptions:
    """Typed options for vector dissolve operations."""

    unit: str = "meters"
    execution: ExecutionOptions | None = None


def format_number(value: float, label: str) -> str:
    """Format a finite numeric parameter to the server wire string."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{label} must be a finite number; got {value!r}.")
    if isinstance(value, int):
        return str(value)
    return str(int(value)) if value.is_integer() else str(value)


def format_fields(fields: Sequence[str] | str | None) -> str | None:
    """Normalize field names to a comma-separated string or ``None``."""
    if fields is None:
        return None
    if isinstance(fields, str):
        cleaned = fields.strip()
        return cleaned or None
    cleaned_items = [str(item).strip() for item in fields if str(item).strip()]
    return ",".join(cleaned_items) if cleaned_items else None


def coerce_layer_input(layer: LayerInput, crs: CrsReference | None = None) -> LayerReference:
    """Coerce a catalog layer id, GeoJSON mapping, GP results dict, or handle to :class:`LayerReference`."""
    if isinstance(layer, LayerReference):
        return layer
    if isinstance(layer, int) and not isinstance(layer, bool):
        return LayerReference.from_catalog_layer(layer, output_crs=crs)
    if isinstance(layer, Mapping):
        if layer.get("type") == "FeatureCollection":
            return LayerReference.from_geojson(layer, crs=crs)
        return LayerReference.from_result(layer, crs=crs)
    raise TypeError(
        "input_layer must be a LayerReference, catalog layer int, GeoJSON FeatureCollection, or GP results mapping."
    )


def coerce_overlay_input(overlay: OverlayInput) -> str:
    """Encode an overlay layer input as a data URI or artifact reference string."""
    if isinstance(overlay, str):
        if not overlay.strip():
            raise ValueError("Overlay input string must not be blank.")
        return overlay
    if isinstance(overlay, ArtifactReference):
        return overlay.to_input_value()
    if isinstance(overlay, LayerReference):
        if overlay.kind == "inlineGeoJson" and overlay.inline_geojson is not None:
            return encode_geojson_data_uri(overlay.inline_geojson)
        if overlay.kind == "artifactRef" and overlay.artifact_ref is not None:
            return overlay.artifact_ref.to_input_value()
        raise ValueError("Overlay LayerReference must be an inlineGeoJson or artifactRef handle.")
    if isinstance(overlay, Mapping):
        if overlay.get("type") == "FeatureCollection":
            return encode_geojson_data_uri(overlay)
        return ArtifactReference.from_results(overlay).to_input_value()
    raise TypeError(
        "Overlay input must be a FeatureCollection, LayerReference, ArtifactReference, results dict, or URI."
    )


def buffer_params(distance: float, unit: str | None = None, options: BufferOptions | None = None) -> JsonObject:
    """Serialize typed buffer options into ``analytics.buffer-aggregate`` wire parameters."""
    opts = options or BufferOptions()
    params: JsonObject = {
        "distance": format_number(distance, "distance"),
        "unit": unit if unit is not None else opts.unit,
        "dissolve": "true" if opts.dissolve else "false",
    }
    group_by = format_fields(opts.group_by_fields)
    if group_by is not None:
        params["groupByFields"] = group_by
    return params


def dissolve_params(
    fields: Sequence[str] | str | None = None, options: DissolveOptions | None = None
) -> JsonObject:
    """Serialize typed dissolve options into ``analytics.buffer-aggregate-managed`` wire parameters."""
    opts = options or DissolveOptions()
    params: JsonObject = {"distance": "0", "unit": opts.unit, "dissolve": "true"}
    group_by = format_fields(fields)
    if group_by is not None:
        params["groupByFields"] = group_by
    return params


def build_buffer_inputs(layer: LayerInput, distance: float, options: BufferOptions | None = None) -> JsonObject:
    """Build wire inputs for ``analytics.buffer-aggregate`` from typed Python values."""
    inputs = coerce_layer_input(layer).to_inputs()
    inputs.update(buffer_params(distance, None, options))
    return inputs


def build_dissolve_inputs(
    layer: LayerInput,
    fields: Sequence[str] | str | None = None,
    options: DissolveOptions | None = None,
) -> JsonObject:
    """Build wire inputs for ``analytics.buffer-aggregate-managed`` dissolve."""
    inputs = coerce_layer_input(layer).to_inputs()
    inputs.update(dissolve_params(fields, options))
    return inputs


def build_overlay_primary_inputs(layer: LayerReference) -> JsonObject:
    """Build primary layer inputs for ``overlay.*`` processes, encoding inline GeoJSON as ``input`` data URI."""
    inputs = layer.to_inputs()
    if layer.kind == "inlineGeoJson":
        if layer.inline_geojson is None:
            raise ValueError("inlineGeoJson layer reference requires a feature collection.")
        inputs.pop("inputGeoJson", None)
        inputs["input"] = encode_geojson_data_uri(layer.inline_geojson)
    return inputs


def build_overlay_inputs(layer: LayerInput, overlay_key: str, overlay: OverlayInput) -> JsonObject:
    """Build wire inputs for binary vector overlay processes (clip/intersect/union/erase)."""
    inputs = build_overlay_primary_inputs(coerce_layer_input(layer))
    inputs[overlay_key] = coerce_overlay_input(overlay)
    return inputs
