"""Declarative manifest rows for server-backed overlay, proximity, and data-management tools."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover
    from ._compat import FunctionEntry

_SPECS: dict[str, dict[str, Any]] = {
    "analysis.Clip": {
        "process_id": "overlay.clip",
        "notes": (
            "Projects analysis.Clip onto honua-server's layer-aware overlay.clip "
            "process: in_features -> input, clip_features -> clip (inline GeoJSON "
            "FeatureCollections). Truncates each input geometry to the union of the "
            "clip layer, preserves input attributes, and drops features outside the "
            "clip region. Runs as an async OGC API Processes job. Deviation: "
            "cluster_tolerance is not modelled and raises HonuaGpConfigurationError "
            "if set. "
        ),
        "append_inline_note": True,
        "param_map": {"in_features": "input", "clip_features": "clip"},
        "positional_params": ("in_features", "clip_features", "out_feature_class", "cluster_tolerance"),
        "output_params": ("out_feature_class",),
        "source_params": ("in_features", "clip_features"),
    },
    "analysis.Intersect": {
        "process_id": "overlay.intersect",
        "notes": (
            "Projects analysis.Intersect onto honua-server's layer-aware "
            "overlay.intersect process: 2-element in_features -> input + overlay "
            "(inline GeoJSON FeatureCollections). Emits pairwise geometric "
            "intersections carrying input attributes and merged overlay attributes "
            "(colliding overlay keys prefixed OVERLAY_). Deviation: requires "
            "exactly 2 unranked input layers; nondefault join_attributes "
            "(NO_FID/ONLY_FID), cluster_tolerance, and nondefault output_type "
            "(LINE/POINT) raise HonuaGpConfigurationError before submission. "
        ),
        "append_inline_note": True,
        "param_map": {"in_features": "input"},
        "positional_params": ("in_features", "out_feature_class", "join_attributes", "cluster_tolerance", "output_type"),
        "output_params": ("out_feature_class",),
        "source_params": ("in_features",),
    },
    "analysis.Union": {
        "process_id": "overlay.union",
        "notes": (
            "Projects analysis.Union onto honua-server's layer-aware overlay.union "
            "process: 2-element in_features -> input + overlay (inline GeoJSON "
            "FeatureCollections). Emits input-only remainders, overlay-only "
            "remainders, and pairwise intersections (colliding overlay keys "
            "prefixed OVERLAY_). Deviation: requires exactly 2 unranked input "
            "layers; nondefault join_attributes, cluster_tolerance, and "
            "gaps=NO_GAPS raise HonuaGpConfigurationError before submission. "
        ),
        "append_inline_note": True,
        "param_map": {"in_features": "input"},
        "positional_params": ("in_features", "out_feature_class", "join_attributes", "cluster_tolerance", "gaps"),
        "output_params": ("out_feature_class",),
        "source_params": ("in_features",),
    },
    "analysis.Erase": {
        "process_id": "overlay.erase",
        "notes": (
            "Projects analysis.Erase onto honua-server's layer-aware overlay.erase "
            "process: in_features -> input, erase_features -> erase (inline GeoJSON "
            "FeatureCollections). Subtracts the union of the erase layer from each "
            "input geometry, preserving input attributes and dropping fully erased "
            "features. Deviation: cluster_tolerance is not modelled and raises "
            "HonuaGpConfigurationError if set. "
        ),
        "append_inline_note": True,
        "param_map": {"in_features": "input", "erase_features": "erase"},
        "positional_params": ("in_features", "erase_features", "out_feature_class", "cluster_tolerance"),
        "output_params": ("out_feature_class",),
        "source_params": ("in_features", "erase_features"),
    },
    "analysis.Near": {
        "process_id": "proximity.near",
        "notes": (
            "Projects analysis.Near onto honua-server's proximity.near process: "
            "in_features -> input, near_features (single layer or 1-element list) "
            "-> near, optional numeric search_radius (planar CRS units) -> "
            "searchRadius. Appends NEAR_FID and NEAR_DIST (-1 when out of range) "
            "to every input feature. Deviation: does NOT mutate the server source "
            "layer in-place -- binds the enriched inline FeatureLayer result to "
            "in_features in-session. location=LOCATION, angle=ANGLE, "
            "method=GEODESIC, field_names, distance_unit, and unit-qualified "
            "search_radius strings raise HonuaGpConfigurationError before "
            "submission. "
        ),
        "append_inline_note": True,
        "param_map": {"in_features": "input", "near_features": "near", "search_radius": "searchRadius"},
        "positional_params": (
            "in_features", "near_features", "search_radius",
            "location", "angle", "method", "field_names", "distance_unit",
        ),
        "output_params": (),
        "source_params": ("in_features", "near_features"),
    },
    "management.CalculateField": {
        "process_id": "transform.computed-field",
        "notes": (
            "Projects management.CalculateField onto honua-server's managed "
            "transform.computed-field process: in_table -> input (inline GeoJSON "
            "FeatureCollection), field -> target, expression -> expression "
            "(scripting-API !field! delimiters are normalized to bare identifiers). "
            "Runs as an async OGC API Processes job. Deviation: does NOT mutate "
            "the server layer in-place -- binds the computed inline FeatureLayer "
            "result to in_table in-session (when a layer selection or where_clause "
            "is active, only the filtered rows appear in the bound result); "
            "honua-server's protocol-only data-management.calculate-field is not "
            "OGC-callable. code_block, field_type, enforce_domains=ENFORCE_DOMAINS, "
            "and ARCADE expression_type raise HonuaGpConfigurationError before "
            "submission. "
        ),
        "append_inline_note": True,
        "param_map": {"in_table": "input", "field": "target", "expression": "expression"},
        "positional_params": (
            "in_table", "field", "expression", "expression_type",
            "code_block", "field_type", "enforce_domains", "where_clause",
        ),
        "output_params": (),
        "source_params": ("in_table",),
    },
    "management.Append": {
        "process_id": "data-management.append",
        "notes": (
            "Projects management.Append onto honua-server's data-management.append "
            "process: target -> input, inputs (single layer or 1-element list) -> "
            "append, optional dict or 'source:target;...' field_mapping -> fieldMap, "
            "and optional expression -> SQL where filter on the source input. "
            "Preserves target features and projects source features onto the target "
            "field set. Deviation: does NOT mutate the server target layer in-place "
            "-- binds the combined inline FeatureLayer result to target in-session; "
            "only schema_type='NO_TEST' (or omitted) is supported (schema_type='TEST' "
            "strict schema equality, multi-input lists, and subtype raise "
            "HonuaGpConfigurationError before submission). "
        ),
        "append_inline_note": True,
        "param_map": {"target": "input", "inputs": "append", "field_mapping": "fieldMap"},
        "positional_params": ("inputs", "target", "schema_type", "field_mapping", "subtype", "expression"),
        "output_params": (),
        "source_params": ("inputs", "target"),
    },
    "management.Merge": {
        "process_id": "overlay.merge",
        "notes": (
            "Projects management.Merge onto honua-server's overlay.merge process: "
            "2-element inputs -> input + merge (inline GeoJSON FeatureCollections). "
            "Concatenates both layers into a new union-schema output carrying each "
            "feature's own attributes. Deviation: requires exactly 2 unranked input "
            "layers; field_mappings and add_source=ADD_SOURCE_INFO raise "
            "HonuaGpConfigurationError before submission. "
        ),
        "append_inline_note": True,
        "param_map": {"inputs": "input"},
        "positional_params": ("inputs", "output", "field_mappings", "add_source"),
        "output_params": ("output",),
        "source_params": ("inputs",),
    },
    "management.Copy": {
        "process_id": "data-management.copy-features",
        "notes": (
            "Projects management.Copy / management.CopyFeatures onto honua-server's "
            "layer-aware data-management.copy-features process: in_features (or "
            "in_data) -> sourceLayerId, out_feature_class (or out_data) -> "
            "targetLayerName, and layer selection / where_clause -> where. Runs as "
            "an async OGC API Processes job that persists a new schema-preserving "
            "server layer and binds the output alias to honua://services/<svc>/<layerId>. "
            "Deviation: input must be a server catalog layer (inline GP outputs are "
            "rejected); config_keyword, spatial_grid_1/2/3, data_type, and "
            "associated_data raise HonuaGpConfigurationError if set."
        ),
        "append_inline_note": False,
        "param_map": {
            "in_features": "sourceLayerId",
            "out_feature_class": "targetLayerName",
            "where_clause": "where",
        },
        "positional_params": (
            "in_features", "out_feature_class", "config_keyword",
            "spatial_grid_1", "spatial_grid_2", "spatial_grid_3", "where_clause",
        ),
        "output_params": ("out_feature_class",),
        "source_params": ("in_features",),
    },
}


def build_promoted_entries(
    entry_cls: type[Any],
    *,
    inline_output_note: str,
) -> dict[str, FunctionEntry]:
    """Build manifest rows for the promoted process-backed tools."""

    entries: dict[str, FunctionEntry] = {}
    for name, spec in _SPECS.items():
        notes = spec["notes"] + (inline_output_note if spec["append_inline_note"] else "")
        entries[name] = entry_cls(
            backend="process",
            status="partial",
            process_id=spec["process_id"],
            notes=notes,
            param_map=dict(spec["param_map"]),
            positional_params=spec["positional_params"],
            output_params=spec["output_params"],
            source_params=spec["source_params"],
        )
    return entries


__all__ = ["build_promoted_entries"]
