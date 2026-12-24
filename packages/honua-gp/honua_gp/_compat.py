"""In-code compatibility manifest -- the single source of truth.

Every shim function reads its dispatch metadata from ``COMPAT``. The same
dictionary backs:

* ``scripts/render_compat_matrix.py`` (documents the compatibility surface).
* ``_dispatch.py`` (chooses the backend per call).

Adding or moving a function therefore requires a single source edit; doc and
CLI output stay in lock-step.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Literal

from ._compat_promoted import build_promoted_entries

# Types

Backend = Literal["process", "raster", "source", "admin", "session", "not_implemented"]
Status = Literal["supported", "partial", "stub"]


@dataclass(frozen=True)
class FunctionEntry:
    """Compatibility manifest row for one shim function."""

    backend: Backend
    status: Status
    process_id: str | None = None
    notes: str = ""
    replacement_hint: str | None = None
    param_map: dict[str, str] = field(default_factory=dict)
    positional_params: tuple[str, ...] = ()
    """Complete ordered positional signature of a process-backed tool.

    ``param_map`` only carries the scripting-API keyword -> honua-server process-input
    mappings (validated as a subset of the server catalog by
    ``test_process_backed_entries_match_honua_server_catalog``). Output and
    other non-input parameters (e.g. ``out_feature_class``) are *not* server
    inputs, so they cannot live in ``param_map`` without breaking that
    contract. ``positional_params`` therefore declares the complete positional
    order the projection adapter binds against, so a call like
    ``Buffer("roads", "out", "25 Meters")`` binds ``out`` to
    ``out_feature_class`` rather than to the distance slot.
    """

    output_params: tuple[str, ...] = ()
    source_params: tuple[str, ...] = ()
    """Scripting-API parameter names that carry source/feature paths.

    Elements of these parameters are passed through
    :func:`honua_gp._resolve.resolve` (including ``HONUA_GP_PATH_MAP``
    overrides). Sequence-valued source params (e.g. ``Intersect`` /
    ``Union`` ``in_features``) have each element resolved individually so
    path-map entries apply inside lists.
    """

    @property
    def is_supported(self) -> bool:
        return self.status in {"supported", "partial"}


COMPAT_REPO_DOC = "docs/honua-gp/compatibility-matrix.md"
"""Repo-relative path used to build anchor URLs for shim error messages.

Must point at a committed compatibility-matrix copy so the URL embedded in
``HonuaGpUnsupportedError.compat_anchor`` resolves when a customer pastes
it into the repo browser. The matching package-local copy under
``packages/honua-gp/docs/`` is byte-equal -- the rendered manifest is the
single source of truth -- but the top-level docs path is the public-facing
one, so we anchor against that copy.
"""


def anchor_for(qualified_name: str) -> str:
    fragment = qualified_name.replace(".", "").lower()
    return f"{COMPAT_REPO_DOC}#{fragment}"


# Manifest

# Notes on the manifest:
#
# * ``backend="process"`` -- payload is sent through
#   :class:`honua_sdk.protocols.OgcProcessesClient.execute`.
# * ``backend="raster"`` -- a raster/surface (GDAL-worker) process. Reached
#   through the SAME OGC API Processes transport as ``process``, but the
#   raster/surface process ids 404 on direct execution, so the shim
#   auto-wraps the call as a single ``geoprocess`` step inside the canonical
#   ``honua-geoprocessing`` ``plan`` (using ``honua_sdk``'s ``RasterReference``
#   / ``LayerReference`` input model) before submitting. Handled by
#   :mod:`honua_gp._raster_tools` and surfaced under ``honua_gp.sa.*``.
# * ``backend="source"`` -- routed through ``HonuaClient.source(...)`` and
#   either ``Source.query`` / ``Source.iter_features`` / ``Source.apply_edits``.
# * ``backend="admin"`` -- routed through ``HonuaAdminClient``.
# * ``backend="session"`` -- handled inside ``honua_gp`` itself
#   (``MakeFeatureLayer``, ``MakeTableView``).
# * ``backend="not_implemented"`` -- raises
#   :class:`~honua_gp._errors.HonuaGpUnsupportedError`. The replacement
#   hint is the recommended honua-sdk-python call.
#
# ``param_map`` maps the scripting-API keyword to either:
#   * a process-input name (process backend), or
#   * a session/source attribute name (source/session/admin backend).
# ``output_params`` lists the scripting API positional/keyword names that carry the
# output feature class -- the dispatcher caches the resolved source under
# those names so the next call can use the same workspace-relative path.


_DISTANCE_NOTE = (
    "A distance is a number in the layer's own linear unit, or a number and a unit "
    "(Meters, Kilometers, Feet, SurveyFeet, Miles, Yards, NauticalMiles). A number "
    "without a unit is refused when the layer is in degrees or its unit is not known. "
)
_OUTPUT_BINDING_NOTE = (
    "Output: the named output is bound to the job's inline FeatureLayer result "
    "(outputFeatureLayer); GetCount, SearchCursor, MakeFeatureLayer, the inline "
    "GeoJSON tools (Clip, Intersect, Union, Erase, Near, Merge, Append, "
    "CalculateField) and management.Dissolve (via geometry.dissolve as WKB) all "
    "read that result, and SHAPE@JSON is GeoJSON. Where clauses, edits, Describe, "
    "ListFields or another layerId-only tool against it are rejected because "
    "nothing is persisted server-side. A missing or unreadable output raises "
    "ExecuteError; a failed or cancelled job keeps any prior alias and otherwise "
    "leaves the name unresolvable. A filter or selection on an input the process cannot "
    "filter, a filter over the server's 4,000-character "
    "limit, and env outputCoordinateSystem / extent / XYTolerance / XYResolution "
    "are rejected before submission."
)

_INLINE_OUTPUT_NOTE = (
    "Inputs may be server layers (materialized via Source.iter_features with any "
    "active layer selection applied) or bound inline GP job outputs (enabling "
    "chained Buffer -> Clip -> Dissolve workflows). " + _OUTPUT_BINDING_NOTE
)

_PROMOTED = build_promoted_entries(FunctionEntry, inline_output_note=_INLINE_OUTPUT_NOTE)

_CURSOR_COLUMNS_NOTE = (
    "'*' stands for every field in the layer's order; the layer's shape field holds the coordinate pair, as SHAPE@XY."
)
_RASTER_ENVIRONMENT_NOTE = (
    " env.extent, env.mask, env.cellSize, env.snapRaster and env.outputCoordinateSystem are refused, except the one "
    "that the tool takes as an argument."
)

COMPAT: dict[str, FunctionEntry] = {
    # analysis.* (15)
    # NOTE on the analysis.* and management.* entries below, which mix
    # process-backed implementations with unsupported-tool stubs:
    # honua-server's ``geometry.*`` processes take one raw WKB geometry with an
    # explicit ``srid``; the ``analytics.*``, ``data-management.*`` and
    # ``conversion.feature-project`` processes take ``layerId`` references. The
    # process-backed entries below run through the projection adapter in
    # ``honua_gp._process_tools``, which resolves workspace paths to ``<service>/<layer number>``.
    "analysis.Buffer": FunctionEntry(
        backend="process",
        status="partial",
        process_id="analytics.buffer-aggregate",
        notes=(
            "Projects analysis.Buffer onto honua-server's layer-aware "
            "analytics.buffer-aggregate process: in_features -> layerId, the "
            "linear distance is split into distance+unit, and dissolve_option "
            "NONE (the default) maps to dissolve=false, ALL and LIST to dissolve=true; "
            "dissolve_field is required by LIST and refused otherwise. Runs as an async OGC API "
            "Processes job (submit + poll). Deviation: the scripting API's per-feature "
            "FULL/LIST buffer side table is not modelled; dissolve is "
            "all-or-nothing plus optional groupByFields. line_side, "
            "line_end_type, and method are validated against their scripting-API "
            "defaults (FULL/ROUND/PLANAR) and rejected with "
            "HonuaGpConfigurationError otherwise -- never silently ignored. "
            + _DISTANCE_NOTE
            + "SurveyFeet are sent as feet, a difference of 2 parts per million. "
            "The filter of in_features is sent as where and its selected ids as objectIds, and an "
            "empty selection is refused. "
            + _OUTPUT_BINDING_NOTE
        ),
        param_map={
            "in_features": "layerId",
            "buffer_distance_or_field": "distance",
            "dissolve_option": "dissolve",
            "dissolve_field": "groupByFields",
            "where_clause": "where",
        },
        positional_params=(
            "in_features",
            "out_feature_class",
            "buffer_distance_or_field",
            "line_side",
            "line_end_type",
            "dissolve_option",
            "dissolve_field",
            "method",
            "where_clause",
        ),
        output_params=("out_feature_class",),
        source_params=("in_features",),
    ),
    "analysis.Clip": _PROMOTED["analysis.Clip"],
    "analysis.Intersect": _PROMOTED["analysis.Intersect"],
    "analysis.Union": _PROMOTED["analysis.Union"],
    "analysis.Erase": _PROMOTED["analysis.Erase"],
    "analysis.SpatialJoin": FunctionEntry(
        backend="process",
        status="partial",
        process_id="analytics.spatial-join",
        notes=(
            "Projects analysis.SpatialJoin onto honua-server's "
            "analytics.spatial-join: target_features -> layerId, join_features "
            "-> joinLayerId, and match_option -> predicate "
            "(INTERSECT/CONTAINS/WITHIN/WITHIN_A_DISTANCE+search_radius -> "
            "intersects/contains/within/dwithin); search_radius is refused with "
            "any other match_option. Runs as an async job. "
            "Partial: the scripting API's join_operation (ONE_TO_ONE vs ONE_TO_MANY), "
            "join_type (KEEP_ALL/KEEP_COMMON), field_mapping, and "
            "distance_field_name are not modelled. Every attribute field of the "
            "join layer is copied onto the target features with the value of the "
            "first match the server returns, or null without a match; a field "
            "whose name the target layer also uses becomes <name>_1. Both layers "
            "must be named with their service, which lists their fields, and a "
            "join layer that shares its storage id with a raster layer is "
            "refused by the server. "
            "A nondefault value for any of "
            "those four raises HonuaGpConfigurationError before submission "
            "instead of being silently dropped. A filter or selection on "
            "join_features is rejected; on target_features the filter is sent as where and the "
            "selected ids as objectIds, and an empty selection is refused. "
            + _DISTANCE_NOTE
            + _OUTPUT_BINDING_NOTE
        ),
        param_map={
            "target_features": "layerId",
            "join_features": "joinLayerId",
            "match_option": "predicate",
            "search_radius": "distance",
            "where_clause": "where",
        },
        positional_params=(
            "target_features",
            "join_features",
            "out_feature_class",
            "join_operation",
            "join_type",
            "field_mapping",
            "match_option",
            "search_radius",
            "distance_field_name",
            "where_clause",
        ),
        output_params=("out_feature_class",),
        source_params=("target_features", "join_features"),
    ),
    "analysis.NearestNeighbor": FunctionEntry(
        backend="not_implemented",
        status="stub",
        notes="Average nearest neighbor; requires a dedicated honua-server analytics process.",
        replacement_hint="Use honua_gp.analysis.Near or honua_sdk.Source.query(...) and compute the ratio client-side.",
    ),
    "analysis.Near": _PROMOTED["analysis.Near"],
    "analysis.TabulateIntersection": FunctionEntry(
        backend="not_implemented",
        status="stub",
        notes="Cross-tabulates area / length of intersection; no single-call honua-server process exists.",
        replacement_hint="Run honua_gp.analysis.Intersect and aggregate area/length by zone client-side.",
    ),
    "analysis.MultipleRingBuffer": FunctionEntry(
        backend="not_implemented",
        status="stub",
        notes=(
            "Multi-ring buffer emits one ring per distance band with the band "
            "distance carried as an attribute. honua-server's layer-aware "
            "analytics.buffer-aggregate (which analysis.Buffer uses) buffers "
            "a single distance per call and does not emit the per-band ring "
            "attribute, so the multi-ring semantic is not a single-call mapping."
        ),
        replacement_hint=(
            "Call honua_gp.analysis.Buffer(...) once per distance band and combine "
            "the per-band outputs with honua_gp.analysis.Erase / management.Merge."
        ),
    ),
    "analysis.PointDistance": FunctionEntry(
        backend="not_implemented",
        status="stub",
        notes=(
            "All-pairs point-to-point distance matrix; proximity.near-table "
            "only computes the single nearest neighbor."
        ),
        replacement_hint="Use honua_sdk.Source.query(...) and compute pairwise distances client-side.",
    ),
    "analysis.SummarizeWithin": FunctionEntry(
        backend="not_implemented",
        status="stub",
        notes=(
            "Aggregates clipped shape lengths/areas and grouped attribute summaries "
            "inside polygon bins; honua-server's analytics.spatial-join-managed does "
            "not compute clipped shape summaries or group breakdown tables."
        ),
        replacement_hint=(
            "Use honua_gp.analysis.SpatialJoin or submit analytics.spatial-join-managed "
            "via honua_sdk.protocols.OgcProcessesClient for attribute-only summaries."
        ),
    ),
    "analysis.SymmetricalDifference": FunctionEntry(
        backend="not_implemented",
        status="stub",
        notes=(
            "Returns features that fall in exactly one input; honua-server has no "
            "single-call symmetrical-difference process today."
        ),
        replacement_hint=(
            "Compose honua_gp.analysis.Erase(a, b, ...) and "
            "honua_gp.analysis.Erase(b, a, ...), then combine with "
            "honua_gp.management.Merge."
        ),
    ),
    "analysis.Update": FunctionEntry(
        backend="not_implemented",
        status="stub",
        notes="Replaces input geometries with updater layer features; no single-call honua-server process exists.",
        replacement_hint=(
            "Compose honua_gp.analysis.Erase(in_features, update_features, ...) "
            "with honua_gp.management.Merge."
        ),
    ),
    "analysis.Identity": FunctionEntry(
        backend="not_implemented",
        status="stub",
        notes="Computes geometric identity between two layers; no single-call honua-server process exists.",
        replacement_hint=(
            "Compose honua_gp.analysis.Intersect and honua_gp.analysis.Erase, then "
            "combine the pieces with honua_gp.management.Merge."
        ),
    ),
    # management.* (20)
    "management.MakeFeatureLayer": FunctionEntry(
        backend="session",
        status="partial",
        notes=(
            "Creates an in-process layer alias bound to a Honua source. A layer made from "
            "another layer keeps that layer's filter and, if it had a selection, only its "
            "selected features. A layer made from a full address keeps that server: reading it "
            "while another server is configured raises HonuaGpResolveError. field_info, which "
            "hides or renames fields, raises HonuaGpConfigurationError."
        ),
        param_map={
            "in_features": "source",
            "out_layer": "layer_name",
            "where_clause": "where",
            "workspace": "workspace",
            "field_info": "field_info",
        },
    ),
    "management.SelectLayerByAttribute": FunctionEntry(
        backend="source",
        status="partial",
        notes=(
            "Selects the features that match where_clause (every feature when it is omitted) "
            "within the layer's own filter. The selection is a set of object ids kept apart "
            "from that filter: selection types combine sets, removing without a selection "
            "leaves nothing selected, and CLEAR_SELECTION returns to the filter. Counts, "
            "cursors and inline GeoJSON tools read a selection by id in batches of 200. Partial: "
            "SWITCH_SELECTION raises HonuaGpUnsupportedError."
        ),
        param_map={
            "in_layer_or_view": "layer_name",
            "selection_type": "selection_type",
            "where_clause": "where",
            "invert_where_clause": "invert_where_clause",
        },
    ),
    "management.SelectLayerByLocation": FunctionEntry(
        backend="source",
        status="partial",
        notes=(
            "Spatial selection by relationship to another layer or geometry via "
            "Honua FeatureServer spatial-filter queries (geometry, geometryType, "
            "spatialRel, inSR, distance, units). Evaluates INTERSECT, "
            "WITHIN_A_DISTANCE, CONTAINS, COMPLETELY_CONTAINS, WITHIN, "
            "COMPLETELY_WITHIN, BOUNDARY_TOUCHES, CROSSED_BY_THE_OUTLINE_OF, "
            "OVERLAPS, ARE_IDENTICAL_TO, and ENVELOPE_INTERSECTS (mapping "
            "asymmetric target-subject CONTAINS/WITHIN to Honua's filter-subject "
            "spatialRel), supports search_distance and invert_spatial_relationship, "
            "and combines the matched object ids with the layer's selection exactly "
            "as SelectLayerByAttribute does. "
            + _DISTANCE_NOTE
            + "SurveyFeet are sent as feet, a difference of 2 parts per million. "
            "Partial: SWITCH_SELECTION raises HonuaGpUnsupportedError (matching "
            "SelectLayerByAttribute), inline GP job outputs cannot be selected "
            "as in_layer (though they may be used as select_features), and "
            "desktop-only overlap types (HAVE_THEIR_CENTER_IN, CLOSEST, ...) "
            "raise HonuaGpConfigurationError."
        ),
        param_map={
            "in_layer": "layer_name",
            "overlap_type": "overlap_type",
            "select_features": "select_features",
            "search_distance": "search_distance",
            "selection_type": "selection_type",
            "invert_spatial_relationship": "invert_spatial_relationship",
        },
    ),
    "management.CalculateField": _PROMOTED["management.CalculateField"],
    "management.AddField": FunctionEntry(
        backend="not_implemented",
        status="stub",
        notes=(
            "Schema-mutating field add; HonuaAdminClient has no add_field/apply_manifest "
            "path that mutates layer schemas today."
        ),
        replacement_hint=(
            "File a honua-server ticket for layer-schema mutation; meanwhile run schema "
            "changes through your manifest publishing flow."
        ),
    ),
    "management.DeleteField": FunctionEntry(
        backend="not_implemented",
        status="stub",
        notes=(
            "Schema-mutating field delete; HonuaAdminClient has no delete_field/apply_manifest "
            "path that mutates layer schemas today."
        ),
        replacement_hint=(
            "File a honua-server ticket for layer-schema mutation; meanwhile run schema "
            "changes through your manifest publishing flow."
        ),
    ),
    "management.Append": _PROMOTED["management.Append"],
    "management.Merge": _PROMOTED["management.Merge"],
    "management.Dissolve": FunctionEntry(
        backend="process",
        status="partial",
        process_id="generalization.dissolve",
        notes=(
            "Projects management.Dissolve onto honua-server's layer-aware "
            "generalization.dissolve: in_features -> layerId and the "
            "dissolve_field list -> comma-separated groupByFields. Runs as an "
            "async job. Partial: the scripting API's statistics_fields (per-group SUM/MEAN/"
            "etc.) and multi_part / unsplit_lines flags are not modelled; the "
            "process emits one feature per group via the server's outStatistics "
            "shape only when configured server-side. A nondefault "
            "statistics_fields / multi_part / unsplit_lines raises "
            "HonuaGpConfigurationError before submission instead of being "
            "silently dropped. The filter of in_features is sent as where and its "
            "selected ids as objectIds, and an empty selection is refused. "
            "When in_features is the bound output of an earlier GP tool, its "
            "geometries are sent to the synchronous geometry.dissolve process as "
            "base64 WKB (wkbs, srid, groupKeys from dissolve_field) and the "
            "dissolve_field values are restored on each group; a where clause, a "
            "selection, an empty result, null geometries or an unknown spatial "
            "reference raise HonuaGpConfigurationError before submission. "
            + _OUTPUT_BINDING_NOTE
        ),
        param_map={
            "in_features": "layerId",
            "dissolve_field": "groupByFields",
            "where_clause": "where",
        },
        positional_params=(
            "in_features",
            "out_feature_class",
            "dissolve_field",
            "statistics_fields",
            "multi_part",
            "unsplit_lines",
            "where_clause",
        ),
        output_params=("out_feature_class",),
        source_params=("in_features",),
    ),
    "management.Copy": FunctionEntry(
        backend="not_implemented",
        status="stub",
        notes=(
            "honua-server's BuiltInProcessCatalog exposes data-management.copy-features "
            "(sourceLayerId, targetLayerName, where, objectIds), but live smoke testing "
            "against the pinned client-compat server baseline fails with "
            "'copy-features failed: InvalidOperationException' on shared-table catalog "
            "layers. Kept as an explicit stub rather than overclaiming a failing migration "
            "target until server-side copy execution succeeds across published layers."
        ),
        replacement_hint=(
            "Read features with honua_sdk.Source.iter_features(...) and write them to a "
            "target layer via apply_edits, or submit data-management.copy-features directly "
            "through honua_sdk.protocols.OgcProcessesClient on deployments where copy-features "
            "succeeds for your target storage binding."
        ),
    ),
    "management.Delete": FunctionEntry(
        backend="not_implemented",
        status="stub",
        notes=(
            "honua-server's data-management.delete-features is protocol-only and "
            "removes features that match where/objectIds inside a layer; it does "
            "NOT drop the dataset itself. The scripting API's Delete deletes the "
            "whole feature class -- semantically different from the server process."
        ),
        replacement_hint=(
            "To delete the entire resource, use honua_admin.HonuaAdminClient with a "
            "delete-resource manifest entry. To delete features inside a layer, use "
            "honua_gp.da.UpdateCursor or honua_sdk.Source.apply_edits(deletes=...)."
        ),
    ),
    "management.Rename": FunctionEntry(
        backend="not_implemented",
        status="stub",
        notes="Resource rename; HonuaAdminClient exposes apply_manifest but no rename_resource translation today.",
        replacement_hint=(
            "Republish the resource under the new name via "
            "honua_admin.HonuaAdminClient.apply_manifest and delete the old entry."
        ),
    ),
    "management.CreateFeatureclass": FunctionEntry(
        backend="not_implemented",
        status="stub",
        notes="Creates a new feature class; schema translation is the hard part.",
        replacement_hint="Use honua_admin.HonuaAdminClient.apply_manifest with a create-resource entry.",
    ),
    "management.CreateTable": FunctionEntry(
        backend="not_implemented",
        status="stub",
        notes="Creates a new table; schema translation is the hard part.",
        replacement_hint="Use honua_admin.HonuaAdminClient.apply_manifest with a create-resource entry.",
    ),
    "management.Project": FunctionEntry(
        backend="process",
        status="partial",
        process_id="conversion.feature-project",
        notes=(
            "Projects management.Project onto honua-server's "
            "conversion.feature-project: in_dataset -> layerId and the "
            "out_coor_system EPSG/WKID code -> targetSrid. Runs as an async job "
            "and registers the named out_dataset as a session alias. Deviation: "
            "out_coor_system must be an EPSG/WKID code (int or numeric string); "
            "SpatialReference objects and named transformations are not "
            "resolvable by the shim. transform_method, in_coor_system, "
            "preserve_shape, max_deviation, and vertical are not modelled; a "
            "nondefault value for any of them raises HonuaGpConfigurationError "
            "before submission instead of being silently dropped. A filter or selection on "
            "in_dataset and env.geographicTransformations are rejected. "
            + _OUTPUT_BINDING_NOTE
        ),
        param_map={
            "in_dataset": "layerId",
            "out_coor_system": "targetSrid",
        },
        positional_params=(
            "in_dataset",
            "out_dataset",
            "out_coor_system",
            "transform_method",
            "in_coor_system",
            "preserve_shape",
            "max_deviation",
            "vertical",
        ),
        output_params=("out_dataset",),
        source_params=("in_dataset",),
    ),
    "management.Sort": FunctionEntry(
        backend="not_implemented",
        status="stub",
        notes="Sorts feature class rows by one or more fields.",
        replacement_hint="Use honua_sdk.Source.query(order_by=...) and write with apply_edits.",
    ),
    "management.MakeTableView": FunctionEntry(
        backend="session",
        status="partial",
        notes=(
            "Creates an in-process table-view alias; mirrors MakeFeatureLayer, which also "
            "raises HonuaGpConfigurationError for field_info."
        ),
        param_map={
            "in_table": "source",
            "out_view": "layer_name",
            "where_clause": "where",
            "workspace": "workspace",
            "field_info": "field_info",
        },
    ),
    "management.GetCount": FunctionEntry(
        backend="source",
        status="partial",
        notes=(
            "Returns a row count via Source.query; currently materializes the full "
            "result set because Source has no count-only helper yet."
        ),
        param_map={"in_rows": "layer_name"},
    ),
    "management.ListFields": FunctionEntry(
        backend="source",
        status="partial",
        notes=(
            "Lists a layer's fields via honua_sdk.HonuaClient.feature_server(...).schema(layer_id) "
            "(the typed LayerSchema built from the FeatureServer layer-metadata endpoint). "
            "wild_card ('*'-glob, case-insensitive) and field_type (single value, "
            "semicolon-delimited list, or Python sequence; 'All' / omitted disables the "
            "filter) are both applied client-side against the fetched field list. Field "
            "type tokens are normalized from honua-server's esriFieldType* vocabulary to "
            "the scripting API's Field.type strings (String/Integer/SmallInteger/BigInteger/Double/"
            "Single/Date/OID/Geometry/GUID/GlobalID/Blob/Raster/XML/DateOnly/TimeOnly/"
            "TimestampOffset). Partial: honua-server's field JSON does not carry "
            "precision/scale, so FieldDescribe.precision/.scale are always None (the "
            "desktop scripting API populates them for numeric fields); required/isVersioned/domain-code "
            "nuances are also not modelled beyond passing the raw domain mapping through."
        ),
        param_map={"dataset": "layer_name"},
    ),
    "management.Describe": FunctionEntry(
        backend="source",
        status="partial",
        notes=(
            "Describes a dataset's schema via honua_sdk.HonuaClient.feature_server(...)."
            "schema(layer_id): .shapeType, .fields (ListFields-shaped), .spatialReference "
            "(a minimal read-only SpatialReferenceInfo exposing .factoryCode / .wkid and, "
            "when the server literally advertises one, .name), and .OIDFieldName are all "
            "populated from the FeatureServer layer-metadata response. Partial / explicitly "
            "out of scope: the scripting API's optional data_type filter argument is accepted and "
            "recorded in the audit trail but not honored -- it never filters or "
            "disambiguates, every call describes the resolved dataset as-is; .catalogPath is the shim's "
            "resolved source string, not a verified on-disk/catalog path; .dataType is a "
            "heuristic ('FeatureClass' when a geometry type is present, else 'Table') -- "
            "the scripting API's full dataType vocabulary (ShapeFile, RasterDataset, Table, ...) is not "
            "modelled; raster-specific Describe properties (bandCount, meanCellHeight, "
            "noDataValue, ...) are not covered since honua-server's FeatureServer metadata "
            "has no raster surface today; .spatialReference.name is only populated when the "
            "server response includes a literal name (most only advertise a WKID), so it is "
            "commonly None even when .factoryCode is set."
        ),
        param_map={"dataset": "layer_name"},
    ),
    # da.* (10)
    "da.SearchCursor": FunctionEntry(
        backend="source",
        status="partial",
        notes=(
            "Read-only iteration over Source.iter_features; forwards where/out_fields/order_by/out_sr where possible "
            "and rejects unsupported sql_clause variants or explode_to_points. " + _CURSOR_COLUMNS_NOTE
        ),
        param_map={
            "in_table": "layer_name",
            "field_names": "fields",
            "where_clause": "where",
            "spatial_reference": "spatial_reference",
            "explode_to_points": "explode_to_points",
            "sql_clause": "sql_clause",
        },
    ),
    "da.UpdateCursor": FunctionEntry(
        backend="source",
        status="supported",
        notes=(
            "Buffered updates; flush on __exit__ or explicit cursor.flush(). "
            "Deviates from the scripting API's per-row commit. "
            "A row whose shape the script did not change keeps its geometry. Setting a shape to None is "
            "refused, because the server keeps the geometry of an existing feature. " + _CURSOR_COLUMNS_NOTE
        ),
        param_map={
            "in_table": "layer_name",
            "field_names": "fields",
            "where_clause": "where",
        },
    ),
    "da.InsertCursor": FunctionEntry(
        backend="source",
        status="supported",
        notes=(
            "Buffered inserts; flush on __exit__. Deviates from the scripting API's per-row commit. "
            + _CURSOR_COLUMNS_NOTE
        ),
        param_map={
            "in_table": "layer_name",
            "field_names": "fields",
        },
    ),
    "da.Editor": FunctionEntry(
        backend="not_implemented",
        status="stub",
        notes="Workspace-level edit session context manager.",
        replacement_hint=(
            "Wrap honua_sdk.Source.apply_edits calls in a try/except; "
            "per-workspace transactions are not yet exposed."
        ),
    ),
    "da.Walk": FunctionEntry(
        backend="not_implemented",
        status="stub",
        notes="Walks a workspace directory tree for datasets.",
        replacement_hint="Use honua_admin.HonuaAdminClient.list_services / list_metadata_resources.",
    ),
    "da.TableToNumPyArray": FunctionEntry(
        backend="source",
        status="partial",
        notes=(
            "Materializes table rows via Source.iter_features into a structured numpy.ndarray, "
            "honouring layer selections, where_clause, skip_nulls, null_value (scalar or mapping), "
            "OID@, and '*'. Partial: requires optional 'numpy' (`pip install honua-gp[numpy]`); "
            "geometry tokens (SHAPE@*) raise HonuaGpConfigurationError."
        ),
        param_map={
            "in_table": "layer_name",
            "field_names": "fields",
            "where_clause": "where",
            "skip_nulls": "skip_nulls",
            "null_value": "null_value",
        },
    ),
    "da.FeatureClassToNumPyArray": FunctionEntry(
        backend="source",
        status="partial",
        notes=(
            "Materializes feature class rows via Source.iter_features into a structured numpy.ndarray, "
            "honouring layer selections, where_clause, spatial_reference, skip_nulls, null_value, "
            "OID@, '*', and SHAPE@X/SHAPE@Y/SHAPE@XY/SHAPE@JSON/SHAPE@. Partial: requires optional "
            "'numpy' (`pip install honua-gp[numpy]`); explode_to_points=True raises HonuaGpUnsupportedError."
        ),
        param_map={
            "in_table": "layer_name",
            "field_names": "fields",
            "where_clause": "where",
            "spatial_reference": "spatial_reference",
            "explode_to_points": "explode_to_points",
            "skip_nulls": "skip_nulls",
            "null_value": "null_value",
        },
    ),
    "da.NumPyArrayToTable": FunctionEntry(
        backend="not_implemented",
        status="stub",
        notes="Writes a NumPy structured array into a table.",
        replacement_hint="Use honua_sdk.Source.apply_edits with rows derived from the structured array.",
    ),
    "da.NumPyArrayToFeatureClass": FunctionEntry(
        backend="not_implemented",
        status="stub",
        notes="Writes a NumPy structured array into a feature class.",
        replacement_hint="Use honua_sdk.Source.apply_edits with feature rows derived from the structured array.",
    ),
    "da.ExtendTable": FunctionEntry(
        backend="not_implemented",
        status="stub",
        notes="Joins a NumPy array onto an existing table.",
        replacement_hint="Use admin apply_manifest with a field-add + apply_edits update sequence.",
    ),
    # sa.* -- Spatial Analyst / raster-surface tools (18)
    # These wrap honua-server's raster/surface (GDAL-worker) processes. Each
    # ``backend="raster"`` entry is auto-wrapped as a single ``geoprocess``
    # step inside the canonical ``honua-geoprocessing`` plan before submit
    # (raster ids 404 on direct execution) by :mod:`honua_gp._raster_tools`,
    # which builds the flat process-input bag from honua_sdk's public
    # ``RasterReference`` / ``LayerReference`` model. ``param_map`` records the
    # scripting-API-keyword -> honua-server raster-process-input mapping and is
    # validated as a subset of the server catalog by
    # ``test_raster_backed_entries_match_honua_server_catalog``. Raster-output
    # tools return a :class:`honua_gp.RasterResult` handle (lazy xarray /
    # GeoDataFrame conversion via the ``raster`` / ``geopandas`` extras);
    # ZonalStatisticsAsTable returns the Table-kind JSON (a list of per-zone
    # dicts) directly. Esri task names mirror honua-server's
    # ``GPServerEsriTaskAliases`` where a mapping exists.
    "sa.Slope": FunctionEntry(
        backend="raster",
        status="supported",
        process_id="surface.slope",
        notes=(
            "Projects sa.Slope onto honua-server's surface.slope GDAL-worker "
            "process (DEM 'source' in, slope raster out). units maps to the server "
            "units enum (degrees/percent; any other unit is refused) and "
            "z_factor -> zFactor. Returns a honua_gp.RasterResult handle."
        ),
        param_map={"units": "units", "z_factor": "zFactor"},
    ),
    "sa.Aspect": FunctionEntry(
        backend="raster",
        status="supported",
        process_id="surface.aspect",
        notes=(
            "Projects sa.Aspect onto honua-server's surface.aspect GDAL-worker "
            "process (DEM 'source' in, compass-bearing aspect raster out). Returns a "
            "honua_gp.RasterResult handle."
        ),
    ),
    "sa.Hillshade": FunctionEntry(
        backend="raster",
        status="supported",
        process_id="surface.hillshade",
        notes=(
            "Projects sa.Hillshade onto honua-server's surface.hillshade "
            "GDAL-worker process. azimuth/altitude/z_factor -> azimuth/altitude/"
            "zFactor. Returns a honua_gp.RasterResult handle."
        ),
        param_map={"azimuth": "azimuth", "altitude": "altitude", "z_factor": "zFactor"},
    ),
    "sa.Contour": FunctionEntry(
        backend="raster",
        status="supported",
        process_id="surface.contour",
        notes=(
            "Projects sa.Contour onto honua-server's surface.contour GDAL-worker "
            "process. interval (required) -> interval, base -> base. Unlike the other "
            "surface tools, the output is a FeatureLayer (GeoJSON contour lines with an "
            "ELEV attribute); the returned RasterResult exposes it via .to_geodataframe()."
        ),
        param_map={"interval": "interval", "base": "base"},
    ),
    "sa.Viewshed": FunctionEntry(
        backend="raster",
        status="supported",
        process_id="surface.viewshed",
        notes=(
            "Projects sa.Viewshed onto honua-server's surface.viewshed GDAL-worker "
            "process. observer_x/observer_y (required) -> observerX/observerY; "
            "observer_height/target_height/max_distance -> observerHeight/targetHeight/"
            "maxDistance. Returns a binary-visibility RasterResult handle."
        ),
        param_map={
            "observer_x": "observerX",
            "observer_y": "observerY",
            "observer_height": "observerHeight",
            "target_height": "targetHeight",
            "max_distance": "maxDistance",
        },
    ),
    "sa.Roughness": FunctionEntry(
        backend="raster",
        status="partial",
        process_id="surface.roughness",
        notes=(
            "Projects the scripting API's Roughness onto honua-server's surface.roughness GDAL-worker "
            "process. Partial: the server's canonical implementation supports only a "
            "3x3 neighborhood (windowRadius=1); larger neighborhoods are rejected at "
            "submit time, so window_radius is exposed but must currently be 1."
        ),
        param_map={"window_radius": "windowRadius"},
    ),
    "sa.TPI": FunctionEntry(
        backend="raster",
        status="partial",
        process_id="surface.rugosity-tpi",
        notes=(
            "Projects the scripting API's TPI (topographic position index) onto honua-server's "
            "surface.rugosity-tpi GDAL-worker process. Partial: the server supports "
            "only a 3x3 neighborhood (windowRadius=1), so window_radius is exposed but "
            "must currently be 1."
        ),
        param_map={"window_radius": "windowRadius"},
    ),
    "sa.TRI": FunctionEntry(
        backend="raster",
        status="partial",
        process_id="surface.rugosity-tri",
        notes=(
            "Projects the scripting API's TRI (terrain ruggedness index) onto honua-server's "
            "surface.rugosity-tri GDAL-worker process. Partial: the server supports "
            "only a 3x3 neighborhood (windowRadius=1), so window_radius is exposed but "
            "must currently be 1."
        ),
        param_map={"window_radius": "windowRadius"},
    ),
    "sa.Clip": FunctionEntry(
        backend="raster",
        status="supported",
        process_id="raster.clip",
        notes=(
            "Projects the scripting API's raster Clip onto honua-server's raster.clip GDAL-worker "
            "process (gdalwarp -cutline). boundary (WKB, required) -> boundary; "
            "boundary_srid -> boundarySrid. Distinct from the vector analysis.Clip "
            "stub. Returns a clipped RasterResult handle."
        ),
        param_map={"boundary": "boundary", "boundary_srid": "boundarySrid"},
    ),
    "sa.Mosaic": FunctionEntry(
        backend="raster",
        status="partial",
        process_id="raster.mosaic",
        notes=(
            "Projects the scripting API's Mosaic onto honua-server's raster.mosaic GDAL-worker "
            "process. Takes two or more input rasters (encoded to the '|'-separated "
            "'sources' input); operator -> operator, resampling -> resampling. Partial: "
            "the native worker offers only first/last overlap operators (no statistical "
            "min/max/mean/sum), and the '|'-joined 'sources' input requires inline "
            "GeoTIFF bytes -- layerId/rasterId-resolved inputs are not accepted for the "
            "multi-raster list."
        ),
        param_map={"operator": "operator", "resampling": "resampling"},
    ),
    "sa.Reclassify": FunctionEntry(
        backend="raster",
        status="supported",
        process_id="raster.reclassify",
        notes=(
            "Projects sa.Reclassify onto honua-server's raster.reclassify "
            "GDAL-worker process. remap (required) -> remap (';'-separated "
            "'value:newValue' / 'lo..hi:newValue' entries); default_value/data_type/"
            "no_data -> defaultValue/dataType/noData. Returns a RasterResult handle."
        ),
        param_map={
            "remap": "remap",
            "default_value": "defaultValue",
            "data_type": "dataType",
            "no_data": "noData",
        },
    ),
    "sa.ProjectRaster": FunctionEntry(
        backend="raster",
        status="supported",
        process_id="raster.reproject",
        notes=(
            "Projects management.ProjectRaster onto honua-server's raster.reproject "
            "GDAL-worker process (gdalwarp -t_srs). target_srid (required) -> targetSrid; "
            "resampling -> resampling (nearestneighbor/bilinear/cubic/lanczos). Matches "
            "the GPServer 'ProjectRaster' GeoServices task alias. Returns a RasterResult handle."
        ),
        param_map={"target_srid": "targetSrid", "resampling": "resampling"},
    ),
    "sa.Resample": FunctionEntry(
        backend="raster",
        status="supported",
        process_id="raster.resample",
        notes=(
            "Projects management.Resample onto honua-server's raster.resample "
            "GDAL-worker process (gdalwarp -tr). cell_size (required) -> cellSize; "
            "cell_size_y -> cellSizeY; resampling -> resampling. Matches the GPServer "
            "'Resample' GeoServices task alias. Returns a RasterResult handle."
        ),
        param_map={
            "cell_size": "cellSize",
            "cell_size_y": "cellSizeY",
            "resampling": "resampling",
        },
    ),
    "sa.RasterCalculator": FunctionEntry(
        backend="raster",
        status="partial",
        process_id="raster.map-algebra",
        notes=(
            "Projects sa.RasterCalculator onto honua-server's raster.map-algebra "
            "GDAL-worker process (gdal_calc.py). Takes one or more input rasters bound "
            "to band variables A, B, C, ... (encoded to the '|'-separated 'sources' "
            "input) and an expression -> expression; data_type/no_data -> dataType/noData. "
            "Partial: the expression is restricted to single-letter band variables, "
            "numeric literals, a fixed operator set, and a small NumPy allow-list "
            "(arbitrary scripting-API Map Algebra / Con()/nested-function syntax is not "
            "evaluated), and inputs must be inline GeoTIFF bytes."
        ),
        param_map={"expression": "expression", "data_type": "dataType", "no_data": "noData"},
    ),
    "sa.Idw": FunctionEntry(
        backend="raster",
        status="partial",
        process_id="raster.interpolate-idw",
        notes=(
            "Projects sa.Idw onto honua-server's raster.interpolate-idw GDAL-worker "
            "process (gdal_grid -a invdist). Takes a scattered point FeatureCollection "
            "(encoded to the base64 'points' input); z_field -> zField, power -> power, "
            "smoothing -> smoothing, radius -> radius. Matches the GPServer 'IDW' GeoServices "
            "task alias. Partial: the native worker sizes the output via width/height "
            "(passthrough) rather than a scripting-API cell_size, and the scripting API barrier/variable "
            "search options are not modelled. Returns a RasterResult handle."
        ),
        param_map={
            "z_field": "zField",
            "power": "power",
            "smoothing": "smoothing",
            "radius": "radius",
        },
    ),
    "sa.Kriging": FunctionEntry(
        backend="not_implemented",
        status="stub",
        process_id="raster.interpolate-kriging",
        notes=(
            "honua-server's raster.interpolate-kriging is advertised for discovery but "
            "NEVER produces output: GdalRasterInterpolateJobExecutor returns "
            "JobExecutionResult.Failed(...) before any raster work because stock GDAL "
            "gdal_grid bundles no kriging backend. The tool fails for every possible "
            "input, so the shim refuses it client-side (raising HonuaGpUnsupportedError "
            "before any server call) rather than overclaiming it as a working migration "
            "target -- exactly the failure mode a codemod reading manifest status must "
            "not be told is supported."
        ),
        replacement_hint=(
            "Use honua_gp.sa.Idw (raster.interpolate-idw) for a working "
            "inverse-distance-weighted interpolation. If a real kriging backend lands "
            "server-side, submit raster.interpolate-kriging directly via "
            "honua_sdk.HonuaClient.geoprocessing().execute_raster_process(...)."
        ),
    ),
    "sa.ZonalStatisticsAsTable": FunctionEntry(
        backend="raster",
        status="partial",
        process_id="raster.zonal-statistics",
        notes=(
            "Projects sa.ZonalStatisticsAsTable onto honua-server's "
            "raster.zonal-statistics GDAL-worker process. Takes a value raster ('source') "
            "plus polygonal zones and returns the Table-kind JSON (a list of per-zone "
            "aggregate dicts) directly rather than a raster. band -> band, statistics -> "
            "statistics (count/sum/mean/min/max/stddev/variance). Matches the GPServer "
            "'ZonalStatisticsAsTable' GeoServices task alias. Partial: only inline-GeoJSON zones "
            "are accepted (encoded to the base64 'zones' input); zonesLayerId-resolved "
            "zones are deferred server-side."
        ),
        param_map={"band": "band", "statistics": "statistics"},
    ),
    # Honest stubs: raster.histogram and raster.spectral-index have no clean,
    # unambiguous single scripting-API Spatial Analyst tool-name analog (histograms are
    # reached in the scripting API through RasterObject/segmentation, and spectral indices
    # through per-index raster functions / the multidimensional toolset), and
    # honua-server's GPServerEsriTaskAliases assigns them no GeoServices task name
    # either. Rather than invent a fake scripting-API name, they are surfaced as
    # explicit stubs so the migration tool reports the gap honestly.
    "sa.Histogram": FunctionEntry(
        backend="not_implemented",
        status="stub",
        process_id="raster.histogram",
        notes=(
            "honua-server's raster.histogram (per-band 256-bin histograms) has no clean "
            "single scripting-API Spatial Analyst GP tool name -- the scripting API exposes raster histograms "
            "through RasterObject / interactive symbology rather than a standalone tool. "
            "Left as an explicit stub instead of guessing a fake scripting-API tool name."
        ),
        replacement_hint=(
            "Submit the raster.histogram process directly via "
            "honua_sdk.HonuaClient.geoprocessing().execute_raster_process("
            "'raster.histogram', RasterReference.from_...(...)) and read the Scalar "
            "JSON output with consume_result(...)."
        ),
    ),
    "sa.SpectralIndex": FunctionEntry(
        backend="not_implemented",
        status="stub",
        process_id="raster.spectral-index",
        notes=(
            "honua-server's raster.spectral-index (NDVI/NDWI/NDBI/SAVI/EVI from band-role "
            "rasters) has no clean single scripting-API Spatial Analyst GP tool name -- the scripting API "
            "computes these through per-index raster functions / the multidimensional "
            "toolset, not one standalone tool. Left as an explicit stub instead of "
            "guessing a fake scripting-API tool name."
        ),
        replacement_hint=(
            "Submit the raster.spectral-index process directly via "
            "honua_sdk.HonuaClient.geoprocessing().execute_raster_process("
            "'raster.spectral-index', RasterReference.from_...(band), parameters={"
            "'index': 'NDVI', ...}), or compose the band math with sa.RasterCalculator."
        ),
    ),
}


SUPPORTED_FUNCTIONS = tuple(name for name, entry in COMPAT.items() if entry.is_supported)
STUBBED_FUNCTIONS = tuple(name for name, entry in COMPAT.items() if entry.status == "stub")


COMPAT.update({
    name: replace(entry, notes=entry.notes + _RASTER_ENVIRONMENT_NOTE)
    for name, entry in COMPAT.items()
    if entry.backend == "raster"
})


def entry_for(qualified_name: str) -> FunctionEntry | None:
    """Return the manifest entry for ``family.Function`` (case-sensitive)."""

    return COMPAT.get(qualified_name)


__all__ = [
    "COMPAT",
    "COMPAT_REPO_DOC",
    "STUBBED_FUNCTIONS",
    "SUPPORTED_FUNCTIONS",
    "Backend",
    "FunctionEntry",
    "Status",
    "anchor_for",
    "entry_for",
]
