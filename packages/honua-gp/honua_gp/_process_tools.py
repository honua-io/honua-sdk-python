"""Projection adapters: scripting-API GP tool signatures -> honua-server process inputs.

Audit pass 8 downgraded every process-backed analysis/management entry to a
stub because the shim emitted a scripting-API-style ``input_features`` / ``result``
payload while honua-server's ``BuiltInProcessCatalog`` expects either raw WKB
geometries (the ``geometry.*`` family -- single-geometry, not feature-class
shaped) or ``layerId``-addressed references (the ``analytics.*`` /
``generalization.*`` / ``data-management.*`` / ``conversion.feature-project``
families).

This module supplies the projection that re-promotes the **layer-aware**
tools. Each adapter:

1. Accepts the scripting-API-style positional/keyword parameters.
2. Translates the input feature class / layer alias to a numeric ``layerId``
   (via :func:`honua_gp._resolve.resolve_layer_id`) and maps the remaining
   scripting-API parameters onto the process's typed input names.
3. Submits the process as an async OGC API Processes job and polls it to a
   terminal state (:func:`honua_gp._process_jobs.submit_and_wait`).
4. Binds the named output to the job's real result -- the inline FeatureLayer
   collection honua-server returns -- and returns a scripting-API-style
   :class:`Result`. Reads of that name (GetCount, cursors) are served from the
   bound result; a name whose job never succeeded has no binding and fails to
   resolve.

The ``geometry.*`` single-WKB operations (Clip / Intersect / Union / Erase)
have **no** layer-aware catalog counterpart, so they stay honest stubs; see
``honua_gp.analysis`` for those.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any

from ._audit import _redact_value, _shape_of, record_call
from ._compat import anchor_for, entry_for
from ._distance import METRES, is_blank, parse_distance
from ._errors import (
    ExecuteError,
    HonuaGpConfigurationError,
    HonuaGpResolveError,
)
from ._layer_reads import dataset_srid, layer_alias, open_layer
from ._management_projectors import MANAGEMENT_PROJECTORS
from ._output_artifact import OutputArtifact, read_output_artifact
from ._overlay_projectors import ANALYSIS_OVERLAY_PROJECTORS
from ._process_jobs import JobOutcome, submit_and_wait
from ._projector_helpers import bind_named_args, combine_where
from ._projector_helpers import (
    layer_origin as _layer_origin,
)
from ._projector_helpers import (
    layer_srid as _layer_srid,
)
from ._projector_helpers import (
    reject_flag as _reject_flag,
)
from ._projector_helpers import (
    reject_if_set as _reject_if_set,
)
from ._projector_helpers import (
    reject_token as _reject_token,
)
from ._projector_helpers import (
    reserve_output as _reserve_output,
)
from ._resolve import resolve_layer_id
from ._session import HonuaSession, LayerAlias, get_session
from ._wkb import WkbEncodingError, geojson_to_base64_wkb, position_count


@dataclass(frozen=True)
class Result:
    """Scripting-API ``Result``-shaped return value for a completed GP tool.

    The real scripting API tools return a ``Result`` whose ``[0]`` (and ``str(...)``)
    is the output dataset path and whose ``.status`` is ``4`` (succeeded). The
    shim mirrors the subset of that surface customer scripts actually use:
    indexing ``result[0]`` for the output name, ``str(result)`` for the path,
    ``int(result)`` / ``result.status`` for the GP status code, and
    ``result.job_id`` / ``result.outputs`` for the underlying Honua job.
    """

    output: str
    job_id: str
    status: int = 4  # esriJobSucceeded
    outputs: Mapping[str, Any] | None = None

    def __str__(self) -> str:
        return self.output

    def __int__(self) -> int:
        return self.status

    def __getitem__(self, index: int) -> Any:
        # As in the scripting API's Result.getOutput(i), index 0 is the output dataset.
        if index == 0:
            return self.output
        raise IndexError(f"Result has no output at index {index}.")

    def getOutput(self, index: int) -> Any:
        return self[index]


def _csv_fields(value: Any) -> str | None:
    """Normalize a scripting-API field-list argument into a comma-separated string."""

    if value is None:
        return None
    items = value if isinstance(value, (list, tuple)) else str(value).split(",")
    return ",".join(name for item in items if item is not None and (name := str(item).strip())) or None


@dataclass
class _ProjectedCall:
    """Result of projecting bound scripting-API arguments onto a process payload."""

    inputs: dict[str, Any]
    output_name: str | None = None
    process_id: str | None = None
    """Replaces the manifest process id (Dissolve over a bound GP output)."""
    origin: str | None = None
    """``honua://services/<service>/<layer>`` the process reads; kept on the bound output."""
    audit_inputs: dict[str, Any] | None = None
    """Audit view of ``inputs`` when the payload carries encoded geometries."""
    group_values: dict[str, dict[str, Any]] | None = None
    """``geometry.dissolve`` group key -> the dissolve field values it stands for."""
    in_place_output: bool = False
    """True for tools (Near / Append / CalculateField) that update an existing layer name in-session."""
    srid: int | None = None
    """Common input SRID carried onto inline GeoJSON outputs when server results omit SRID."""


def _with_group_values(
    artifact: OutputArtifact, group_values: Mapping[str, Mapping[str, Any]], *, compat_anchor: str | None
) -> OutputArtifact:
    """Put the dissolve field values back on each ``geometry.dissolve`` group feature."""

    features = []
    for feature in artifact.features:
        properties = feature.get("properties")
        properties = dict(properties) if isinstance(properties, Mapping) else {}
        group_key = properties.get("groupKey")
        values = group_values.get(group_key) if isinstance(group_key, str) else None
        if values is None:
            raise ExecuteError(
                f"{artifact.function} job {artifact.job_id} returned a group "
                f"{properties.get('groupKey')!r} it was not asked for; the output name was not bound "
                "to any dataset.",
                function=artifact.function,
                error_kind="unreadable_output",
                compat_anchor=compat_anchor,
            )
        features.append({**feature, "properties": {**properties, **values}})
    return replace(artifact, features=tuple(features))


def _mark_requested_output(bound: Mapping[str, Any], session: HonuaSession) -> None:
    """Keep a requested output name with no prior alias unresolvable until its job succeeds."""

    name = (
        bound.get("out_feature_class")
        or bound.get("out_dataset")
        or bound.get("out_data")
        or bound.get("output")
    )
    if isinstance(name, str) and name and session.get_layer(name) is None:
        session.mark_unbound_output(
            name,
            f"{name!r} is the output of a GP tool whose job has not completed successfully, "
            "so it is not bound to any dataset.",
        )


def _bind_output(
    qualified: str,
    projected: _ProjectedCall,
    *,
    session: HonuaSession,
    outcome: JobOutcome,
    compat_anchor: str | None,
) -> None:
    """Bind the reserved output name to the job's real result on success."""

    job_id = outcome.job_id or f"inline-{uuid.uuid4().hex}"
    artifact = read_output_artifact(outcome.results, function=qualified, job_id=job_id, compat_anchor=compat_anchor)
    artifact = replace(artifact, origin=projected.origin, srid=artifact.srid or projected.srid)
    if projected.group_values:
        artifact = _with_group_values(artifact, projected.group_values, compat_anchor=compat_anchor)
    output_name = projected.output_name
    if not isinstance(output_name, str) or not output_name:
        return
    alias = LayerAlias(name=output_name, source=artifact.source, kind="gp-output", output=artifact)
    (session.replace_layer if projected.in_place_output else session.register_layer)(alias)


# Parameter-semantics validation
#
# Every ``positional_params`` entry the projector does not translate into a
# process input is a parameter the customer's script *thinks* is doing
# something. Silently accepting a nondefault value there means the tool ran
# with different semantics than requested without telling anyone. These
# helpers reject any such value up front (before layer resolution / job
# submission) unless it is the scripting-API default the shim already implements.


def _validate_where_clause(qualified: str, where_clause: Any) -> None:
    if where_clause is not None and not isinstance(where_clause, str):
        raise HonuaGpConfigurationError(f"{qualified} where_clause={where_clause!r} must be SQL text.")


def _validate_buffer_options(bound: Mapping[str, Any]) -> None:
    _reject_token(
        "analysis.Buffer line_side", bound.get("line_side"),
        spec=(
            ("FULL",),
            "honua-server's analytics.buffer-aggregate always buffers symmetrically; "
            "LEFT/RIGHT/OUTSIDE_ONLY are not modelled.",
        ),
    )
    _reject_token(
        "analysis.Buffer line_end_type", bound.get("line_end_type"),
        spec=(("ROUND",), "honua-server always emits round buffer ends; FLAT is not modelled."),
    )
    _reject_token(
        "analysis.Buffer method", bound.get("method"),
        spec=(("PLANAR",), "honua-server's buffer process is planar-only; GEODESIC is not modelled."),
    )
    _reject_token(
        "analysis.Buffer dissolve_option", bound.get("dissolve_option"),
        spec=(("NONE", "ALL", "LIST"), "use NONE, ALL or LIST."),
    )
    by_field = str(bound.get("dissolve_option")).strip().upper() == "LIST"
    has_fields = bool(_csv_fields(bound.get("dissolve_field")))
    if has_fields and not by_field:
        raise HonuaGpConfigurationError("analysis.Buffer dissolve_field applies only with dissolve_option='LIST'.")
    if by_field and not has_fields:
        raise HonuaGpConfigurationError("analysis.Buffer dissolve_option='LIST' needs a dissolve_field.")


def _validate_spatial_join_options(bound: Mapping[str, Any]) -> None:
    _reject_token(
        "analysis.SpatialJoin join_operation", bound.get("join_operation"),
        spec=(
            ("JOIN_ONE_TO_ONE",),
            "honua-server's analytics.spatial-join always emits one output row per join match; "
            "JOIN_ONE_TO_MANY cardinality is not modelled.",
        ),
    )
    _reject_token(
        "analysis.SpatialJoin join_type", bound.get("join_type"),
        spec=(
            ("KEEP_ALL",),
            "honua-server's analytics.spatial-join does not drop unmatched target features; "
            "KEEP_COMMON is not modelled.",
        ),
    )
    _reject_if_set(
        "analysis.SpatialJoin field_mapping", bound.get("field_mapping"),
        reason="custom field mapping/merge rules are not modelled by analytics.spatial-join.",
    )
    _reject_if_set(
        "analysis.SpatialJoin distance_field_name", bound.get("distance_field_name"),
        reason="the join distance is not written back as an output field by analytics.spatial-join.",
    )
    match_option = bound.get("match_option")
    within_distance = match_option is not None and _match_option_to_predicate(match_option) == "dwithin"
    if not within_distance and not is_blank(bound.get("search_radius")):
        raise HonuaGpConfigurationError(
            "analysis.SpatialJoin search_radius applies only with match_option='WITHIN_A_DISTANCE'."
        )


def _validate_dissolve_options(bound: Mapping[str, Any]) -> None:
    _reject_if_set(
        "management.Dissolve statistics_fields", bound.get("statistics_fields"),
        reason="per-group statistics aggregation is not modelled by generalization.dissolve.",
    )
    _reject_flag(
        "management.Dissolve multi_part", bound.get("multi_part"),
        expected=(
            "true", "MULTI_PART", "SINGLE_PART",
            "honua-server's generalization.dissolve always emits multi-part output; "
            "SINGLE_PART is not modelled.",
        ),
    )
    _reject_flag(
        "management.Dissolve unsplit_lines", bound.get("unsplit_lines"),
        expected=(
            "false", "UNSPLIT_LINES", "DISSOLVE_LINES",
            "line-unsplitting is not modelled by generalization.dissolve.",
        ),
    )


def _validate_project_options(bound: Mapping[str, Any]) -> None:
    _reject_if_set(
        "management.Project transform_method", bound.get("transform_method"),
        reason="geographic (datum) transformations are not modelled by conversion.feature-project.",
    )
    _reject_if_set(
        "management.Project in_coor_system", bound.get("in_coor_system"),
        reason="overriding the input spatial reference is not modelled by conversion.feature-project.",
    )
    _reject_flag(
        "management.Project preserve_shape", bound.get("preserve_shape"),
        expected=(
            "false", "PRESERVE_SHAPE", "NO_PRESERVE_SHAPE",
            "shape-preserving transformation is not modelled by conversion.feature-project.",
        ),
    )
    _reject_if_set(
        "management.Project max_deviation", bound.get("max_deviation"),
        reason="shape-preservation deviation tolerance is not modelled by conversion.feature-project.",
    )
    _reject_flag(
        "management.Project vertical", bound.get("vertical"),
        expected=(
            "false", "VERTICAL", "NO_VERTICAL",
            "vertical (Z-value) transformation is not modelled by conversion.feature-project.",
        ),
    )


# Selection and environment semantics
#
# A MakeFeatureLayer / SelectLayerByAttribute selection on an input layer and
# env settings that change the output are semantics the caller expects
# the tool to honour. Forward a selection where the process can filter that
# input; reject everything else before submission.

_UNAPPLIED_ENVIRONMENT = ("extent", "XYTolerance", "XYResolution")


def _validate_environment(qualified: str, session: HonuaSession) -> None:
    # Project takes its output coordinate system from out_coor_system, as the scripting API does.
    if qualified != "management.Project" and session.output_coordinate_system is not None:
        raise HonuaGpConfigurationError(
            f"{qualified} does not apply env.outputCoordinateSystem="
            f"{session.output_coordinate_system!r}; honua-server returns the output in the "
            "input layer's spatial reference. Clear the environment setting."
        )
    names = [*_UNAPPLIED_ENVIRONMENT]
    if qualified == "management.Project":
        names.append("geographicTransformations")
    for name in names:
        value = session.extra_env_options.get(name)
        if value is not None and value != "":
            raise HonuaGpConfigurationError(
                f"{qualified} does not apply env.{name}={value!r}; honua-server's process "
                "has no equivalent input. Clear the environment setting."
            )


_SERVER_WHERE_LIMIT = 4000
"""The longest ``where`` input, in characters, that honua-server's processes accept."""


def _input_filter(param: str, bound: Mapping[str, Any], *, session: HonuaSession) -> str | None:
    """SQL filter that keeps a server process inside the layer's filter, selection and ``where_clause``."""

    value, where_clause = bound.get(param), bound.get("where_clause")
    alias = layer_alias(value, session=session)
    selected = alias.visible_ids if alias is not None else None
    if alias is None or selected is None:
        where = combine_where(alias and alias.where, where_clause)
        cause, remedy = "a filter", "Shorten it."
    else:
        where = combine_where(open_layer(value, session=session).as_where(), where_clause)
        cause = f"{len(selected)} selected features, which this tool sends as a filter"
        remedy = "Select fewer features, or make a layer with a where_clause instead."
    if where and len(where) > _SERVER_WHERE_LIMIT:
        raise HonuaGpConfigurationError(
            f"{param}={value!r} has {cause} of {len(where):,} characters, and the server accepts at most "
            f"{_SERVER_WHERE_LIMIT:,}. {remedy}"
        )
    return where


def _reject_limited_input(label: str, value: Any, *, session: HonuaSession) -> None:
    """Refuse a layer with a filter or a selection as an input the process cannot filter."""

    alias = layer_alias(value, session=session)
    if alias is None or (not alias.where and alias.visible_ids is None):
        return
    limit = f"the filter {alias.where!r}" if alias.where else "a selection"
    raise HonuaGpConfigurationError(
        f"{label}={value!r} has {limit}, but honua-server's process cannot filter that input, so the "
        "tool would run on every feature. Pass a layer without a filter or selection."
    )


# Per-tool projections (scripting-API signature -> process inputs)


def _project_buffer(bound: Mapping[str, Any], *, session: HonuaSession, projected: _ProjectedCall) -> None:
    _validate_buffer_options(bound)
    distance, unit = parse_distance(
        "analysis.Buffer buffer_distance_or_field",
        bound.get("buffer_distance_or_field"),
        lambda: dataset_srid(bound.get("in_features"), session=session),
    ).for_server()
    layer_id = resolve_layer_id(bound.get("in_features"), session=session)
    inputs: dict[str, Any] = {"layerId": layer_id, "distance": distance, "unit": unit}
    # Scripting-API dissolve_option ALL/LIST -> dissolve=true; NONE -> dissolve=false.
    dissolve_option = bound.get("dissolve_option")
    if dissolve_option is not None:
        inputs["dissolve"] = str(dissolve_option).strip().upper() != "NONE"
    group_fields = _csv_fields(bound.get("dissolve_field"))
    if group_fields:
        inputs["groupByFields"] = group_fields
    where = _input_filter("in_features", bound, session=session)
    if where:
        inputs["where"] = where
    projected.inputs = inputs
    projected.origin = _layer_origin(bound.get("in_features"), session=session)
    _reserve_output(bound.get("out_feature_class"), session=session, projected=projected)


def _project_spatial_join(bound: Mapping[str, Any], *, session: HonuaSession, projected: _ProjectedCall) -> None:
    _validate_spatial_join_options(bound)
    inputs: dict[str, Any] = {}
    # Map the scripting-API match_option vocabulary onto honua-server's predicate enum.
    match_option = bound.get("match_option")
    if match_option is not None:
        inputs["predicate"] = _match_option_to_predicate(match_option)
        if inputs["predicate"] == "dwithin":
            inputs["distance"] = _spatial_join_metres(bound, session=session)
    _reject_limited_input("analysis.SpatialJoin join_features", bound.get("join_features"), session=session)
    inputs["layerId"] = resolve_layer_id(bound.get("target_features"), session=session)
    inputs["joinLayerId"] = resolve_layer_id(bound.get("join_features"), session=session)
    where = _input_filter("target_features", bound, session=session)
    if where:
        inputs["where"] = where
    projected.inputs = inputs
    projected.origin = _layer_origin(bound.get("target_features"), session=session)
    _reserve_output(bound.get("out_feature_class"), session=session, projected=projected)


def _match_option_to_predicate(match_option: Any) -> str:
    token = str(match_option).upper()
    # ArcPy SpatialJoin uses target-subject semantics ("CONTAINS" means target
    # contains join; "WITHIN" means target is within join), whereas honua-server
    # analytics.spatial-join uses join-subject semantics ("contains" means join
    # contains target; "within" means join is within target).
    mapping = {
        "INTERSECT": "intersects",
        "CONTAINS": "within",
        "WITHIN": "contains",
        "WITHIN_A_DISTANCE": "dwithin",
    }
    if token not in mapping:
        raise HonuaGpConfigurationError(
            f"SpatialJoin match_option {match_option!r} has no honua-server "
            "predicate equivalent; supported: INTERSECT, CONTAINS, WITHIN, "
            "WITHIN_A_DISTANCE."
        )
    return mapping[token]


def _spatial_join_metres(bound: Mapping[str, Any], *, session: HonuaSession) -> float:
    search_radius = bound.get("search_radius")
    if is_blank(search_radius):
        raise HonuaGpConfigurationError(
            "SpatialJoin match_option=WITHIN_A_DISTANCE requires a search_radius (e.g. '100 Meters')."
        )
    metres = parse_distance(
        "analysis.SpatialJoin search_radius",
        search_radius,
        lambda: dataset_srid(bound.get("target_features"), session=session),
    ).in_unit(METRES)
    if metres <= 0:
        raise HonuaGpConfigurationError(f"analysis.SpatialJoin search_radius={search_radius!r} must be more than zero.")
    return metres


_GEOMETRY_DISSOLVE = "geometry.dissolve"


def _project_dissolve_output(
    bound: Mapping[str, Any], artifact: OutputArtifact, *, session: HonuaSession, projected: _ProjectedCall
) -> None:
    """Dissolve a bound GP output through ``geometry.dissolve``.

    The layer-aware ``generalization.dissolve`` only reads a server layer, and
    a GP output is an inline job result. ``geometry.dissolve`` unions base64
    WKB geometries server-side, one feature per ``groupKeys`` value, so each
    output feature is sent as WKB, keyed by its ``dissolve_field`` values, in
    the result's spatial reference.
    """

    tool = "management.Dissolve"
    name = bound.get("in_features")
    _reject_limited_input(f"{tool} in_features", name, session=session)
    _reject_if_set(
        f"{tool} where_clause", bound.get("where_clause"),
        reason="honua_gp does not evaluate SQL against a GP job result.",
    )
    if not artifact.features:
        raise HonuaGpConfigurationError(
            f"{tool} in_features={name!r} is an empty GP job result; honua-server's geometry.dissolve "
            "needs at least one geometry."
        )
    srid = artifact.srid or _layer_srid(artifact.origin, session=session)
    if srid is None:
        raise HonuaGpConfigurationError(
            f"{tool} in_features={name!r} is a GP job result whose spatial reference is unknown, so it "
            "cannot be sent to geometry.dissolve."
        )

    fields = [field.strip() for field in (_csv_fields(bound.get("dissolve_field")) or "").split(",") if field.strip()]
    wkbs: list[str] = []
    group_keys: list[str] = []
    group_values: dict[str, dict[str, Any]] = {}
    for index, feature in enumerate(artifact.features):
        geometry = feature.get("geometry")
        try:
            if geometry is None or position_count(geometry) == 0:
                raise HonuaGpConfigurationError(
                    f"{tool} in_features={name!r} feature {index} has a null or empty geometry; "
                    "geometry.dissolve rejects those."
                )
            wkbs.append(geojson_to_base64_wkb(geometry))
        except WkbEncodingError as exc:
            raise HonuaGpConfigurationError(f"{tool} in_features={name!r} feature {index}: {exc}.") from exc
        if not fields:
            continue
        properties = feature.get("properties")
        properties = properties if isinstance(properties, Mapping) else {}
        missing = [field for field in fields if field not in properties]
        if missing:
            raise HonuaGpConfigurationError(
                f"{tool} dissolve_field {', '.join(missing)} is not an attribute of {name!r} feature {index}."
            )
        values = {field: properties[field] for field in fields}
        key = json.dumps([values[field] for field in fields], default=str)
        group_keys.append(key)
        group_values.setdefault(key, values)

    inputs: dict[str, Any] = {"wkbs": json.dumps(wkbs), "srid": srid}
    if fields:
        inputs["groupKeys"] = json.dumps(group_keys)
    projected.process_id = _GEOMETRY_DISSOLVE
    projected.inputs = inputs
    # The WKB (and how many geometries the earlier job returned) depends on the
    # server's result, so the audit/eval request fingerprint records a placeholder.
    projected.audit_inputs = {**inputs, "wkbs": "<base64 WKB geometries of the input result>"}
    projected.origin = artifact.origin
    projected.group_values = group_values or None
    _reserve_output(bound.get("out_feature_class"), session=session, projected=projected)


def _project_dissolve(bound: Mapping[str, Any], *, session: HonuaSession, projected: _ProjectedCall) -> None:
    _validate_dissolve_options(bound)
    in_features = bound.get("in_features")
    alias = session.get_layer(in_features) if isinstance(in_features, str) else None
    if alias is not None and alias.output is not None:
        _project_dissolve_output(bound, alias.output, session=session, projected=projected)
        return
    layer_id = resolve_layer_id(bound.get("in_features"), session=session)
    inputs: dict[str, Any] = {"layerId": layer_id}
    group_fields = _csv_fields(bound.get("dissolve_field"))
    if group_fields:
        inputs["groupByFields"] = group_fields
    where = _input_filter("in_features", bound, session=session)
    if where:
        inputs["where"] = where
    projected.inputs = inputs
    projected.origin = _layer_origin(bound.get("in_features"), session=session)
    _reserve_output(bound.get("out_feature_class"), session=session, projected=projected)


def _project_project(bound: Mapping[str, Any], *, session: HonuaSession, projected: _ProjectedCall) -> None:
    _validate_project_options(bound)
    target_srid = _coerce_srid(bound.get("out_coor_system"))
    _reject_limited_input("management.Project in_dataset", bound.get("in_dataset"), session=session)
    layer_id = resolve_layer_id(bound.get("in_dataset"), session=session)
    projected.inputs = {"layerId": layer_id, "targetSrid": target_srid}
    projected.origin = _layer_origin(bound.get("in_dataset"), session=session)
    _reserve_output(bound.get("out_dataset"), session=session, projected=projected)


def _coerce_srid(value: Any) -> int:
    """Coerce a scripting-API spatial-reference argument into a positive integer SRID.

    The scripting API's ``out_coor_system`` is usually an EPSG/WKID int (``4326``) or a
    numeric string. honua-server's ``conversion.feature-project`` takes a
    plain ``targetSrid`` integer, so the shim accepts the int / numeric-string
    forms and rejects opaque ``SpatialReference`` objects with a clear
    message instead of POSTing an unparseable value.
    """

    code = getattr(value, "factoryCode", value)
    if isinstance(code, str) and code.strip().isdigit():
        code = int(code)
    if isinstance(code, int) and not isinstance(code, bool) and code > 0:
        return code
    raise HonuaGpConfigurationError(
        f"Project out_coor_system {value!r} must be a positive EPSG/WKID code "
        "(integer or numeric string); SpatialReference objects are not "
        "resolvable by the shim. Pass the WKID directly (e.g. 4326)."
    )


# Projection registry: manifest name -> (projector).
_PROJECTORS = {
    "analysis.Buffer": _project_buffer,
    "analysis.SpatialJoin": _project_spatial_join,
    "management.Dissolve": _project_dissolve,
    "management.Project": _project_project,
    **ANALYSIS_OVERLAY_PROJECTORS,
    **MANAGEMENT_PROJECTORS,
}


def run_layer_process(qualified: str, *args: Any, **kwargs: Any) -> Result:
    """Project, submit, poll, and return a scripting-API ``Result`` for a GP tool.

    This is the entry point every promoted process-backed shim calls. It owns
    the full lifecycle under a single audit ``record_call`` so each tool
    invocation -- success or failure -- writes exactly one JSONL line with the
    real ``error_kind``.
    """

    entry = entry_for(qualified)
    if entry is None or entry.backend != "process":
        raise HonuaGpConfigurationError(
            f"{qualified} is not a process-backed manifest entry."
        )
    projector = _PROJECTORS.get(qualified)
    if projector is None:  # pragma: no cover -- registry / manifest drift guard.
        raise HonuaGpConfigurationError(f"No projection adapter registered for {qualified}.")

    session = get_session()
    anchor = anchor_for(qualified)

    with record_call(qualified, args=args, kwargs=kwargs, writer=session.audit_writer()) as record:
        bound = bind_named_args(qualified, entry.positional_params, (args, kwargs))
        _validate_where_clause(qualified, bound.get("where_clause"))
        projected = _ProjectedCall(inputs={})
        try:
            _mark_requested_output(bound, session)
            _validate_environment(qualified, session)
            projector(bound, session=session, projected=projected)
            processes = session.processes_client()
            outcome: JobOutcome = submit_and_wait(
                processes,
                projected.process_id or entry.process_id or "",
                projected.inputs,
                function=qualified,
                compat_anchor=anchor,
            )
            # Only bind the reserved output name to a session alias once the
            # job has actually succeeded and produced a real artifact -- a
            # failure/timeout above never reaches here, so no alias is ever
            # published for a dataset that does not exist (and a prior alias
            # under the same name, if any, is left untouched).
            _bind_output(qualified, projected, session=session, outcome=outcome, compat_anchor=anchor)
        except (ExecuteError, HonuaGpConfigurationError, HonuaGpResolveError):
            raise
        except Exception as exc:  # honua_sdk transport errors -- wrap, keep cause.
            raise ExecuteError(
                f"{qualified} failed: {exc}",
                function=qualified,
                error_kind=exc.__class__.__name__,
                compat_anchor=anchor,
                cause=exc,
            ) from exc

        output_name = projected.output_name or ""
        record["process_id"] = projected.process_id or entry.process_id
        # Record the projected process inputs (the actual payload POSTed to the
        # server's OGC execute endpoint) so the eval harness can diff the
        # dispatch/parameter-translation against a golden fingerprint. This is
        # deterministic across the stub and a live server -- the projection is
        # transport-independent -- so a regression that maps a scripting-API argument
        # to the wrong process input is caught in BOTH modes, not just when a
        # real server happens to reject the malformed payload. Redacted with
        # the same heuristics as args/kwargs; the typed inputs (layerId,
        # distance, unit, predicate, targetSrid) carry no secrets. Encoded
        # geometries are recorded as a count (``audit_inputs``).
        record["process_inputs"] = _redact_value(dict(projected.audit_inputs or projected.inputs))
        record["job_id"] = outcome.job_id
        record["job_status"] = outcome.status
        record["result_shape"] = _shape_of({"output": output_name, "jobId": outcome.job_id})
        return Result(
            output=output_name,
            job_id=outcome.job_id,
            outputs=outcome.results,
        )


__all__ = ["Result", "run_layer_process"]
