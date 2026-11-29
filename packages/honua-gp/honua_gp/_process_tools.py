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
import math
import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from ._audit import _redact_value, _shape_of, record_call
from ._compat import FunctionEntry, anchor_for, entry_for
from ._errors import (
    ExecuteError,
    HonuaGpConfigurationError,
    HonuaGpResolveError,
)
from ._management_projectors import MANAGEMENT_PROJECTORS
from ._output_artifact import (
    OutputArtifact,
    read_output_artifact,
    read_persisted_layer_output,
)
from ._overlay_projectors import ANALYSIS_OVERLAY_PROJECTORS
from ._process_jobs import JobOutcome, submit_and_wait
from ._resolve import descriptor_mapping, resolve, resolve_layer_id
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

    def getOutput(self, index: int) -> Any:  # noqa: N802 -- scripting API name.
        return self[index]


def _bound(entry: FunctionEntry, args: Sequence[Any], kwargs: Mapping[str, Any]) -> dict[str, Any]:
    """Bind positional and keyword arguments in the manifest's positional parameter order.

    Uses the full ``positional_params`` signature (output + non-input params
    included) so positional binding matches the real scripting API, not just the
    ``param_map`` subset that the server-catalog contract validates.
    """

    ordered = list(entry.positional_params) or list(entry.param_map.keys())
    bound: dict[str, Any] = {}
    for index, value in enumerate(args):
        if index < len(ordered):
            bound[ordered[index]] = value
        else:
            bound[f"arg_{index + 1}"] = value
    bound.update(kwargs)
    return bound


def _parse_linear_distance(value: Any) -> tuple[float, str]:
    """Coerce a scripting-API linear-distance argument into a (value, unit) pair.

    The scripting API accepts both a number (``25``) and a ``"25 Meters"`` linear-unit
    string. honua-server's ``analytics.buffer-aggregate`` takes a numeric
    ``distance`` plus a ``unit`` enum, so the shim splits the string form into
    a value + unit. Only the unit families honua-server accepts
    (meters/kilometers/feet/miles) are mapped; anything else raises so the
    caller is not silently given a wrong-unit buffer.
    """

    if isinstance(value, bool):
        raise HonuaGpConfigurationError(f"Buffer distance {value!r} is not a number.")
    if isinstance(value, (int, float)):
        return float(value), "meters"
    if not isinstance(value, str) or not value.strip():
        raise HonuaGpConfigurationError(
            f"Buffer distance {value!r} is not a number or a scripting-API linear-unit string."
        )
    parts = value.split()
    try:
        magnitude = float(parts[0])
    except ValueError as exc:
        raise HonuaGpConfigurationError(
            f"Buffer distance {value!r} does not start with a number."
        ) from exc
    unit_token = parts[1].lower() if len(parts) > 1 else "meters"
    unit_map = {
        "meters": "meters", "meter": "meters",
        "kilometers": "kilometers", "kilometer": "kilometers",
        "feet": "feet", "foot": "feet",
        "miles": "miles", "mile": "miles",
    }
    unit = unit_map.get(unit_token)
    if unit is None:
        raise HonuaGpConfigurationError(
            f"Buffer linear unit {unit_token!r} is not supported; honua-server's "
            "analytics.buffer-aggregate accepts meters, kilometers, feet, or miles."
        )
    return magnitude, unit


def _csv_fields(value: Any) -> str | None:
    """Normalize a scripting-API field-list argument into a comma-separated string."""

    if value is None:
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, (list, tuple)):
        return ",".join(str(item) for item in value)
    return str(value)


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
    persisted_layer_output: bool = False
    """True for tools (Copy / CopyFeatures) that materialize a persisted server layer descriptor."""


_HONUA_LAYER_URI = re.compile(r"^honua://services/(?P<service>[^/]+)/(?P<layer>\d+)$")


def _layer_origin(value: Any, *, session: HonuaSession) -> str | None:
    """Return the ``honua://services/<service>/<layer>`` a tool input resolves to, if any."""

    try:
        locator = descriptor_mapping(resolve(value, session=session), session=session).get("locator") or {}
    except HonuaGpResolveError:
        return None
    service_id = locator.get("serviceId")
    layer_id = locator.get("layerId")
    if isinstance(service_id, str) and service_id and isinstance(layer_id, int) and not isinstance(layer_id, bool):
        return f"honua://services/{service_id}/{layer_id}"
    return None


def _layer_srid(origin: str | None, *, session: HonuaSession) -> int | None:
    """Read the spatial reference of the layer a job read from its FeatureServer metadata."""

    match = _HONUA_LAYER_URI.match(origin or "")
    client = session.client()
    if match is None or not hasattr(client, "feature_server"):
        return None
    schema = client.feature_server(match["service"]).schema(int(match["layer"]))
    srid = getattr(schema, "srid", None)
    return srid if isinstance(srid, int) and not isinstance(srid, bool) and srid > 0 else None


def _with_group_values(
    artifact: OutputArtifact, group_values: Mapping[str, Mapping[str, Any]], *, compat_anchor: str | None
) -> OutputArtifact:
    """Put the dissolve field values back on each ``geometry.dissolve`` group feature."""

    features = []
    for feature in artifact.features:
        properties = feature.get("properties")
        properties = dict(properties) if isinstance(properties, Mapping) else {}
        values = group_values.get(properties.get("groupKey"))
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


def _reserve_output(name: Any, *, session: HonuaSession, projected: _ProjectedCall) -> None:
    """Reserve the GP tool's named output ahead of job submission.

    Mirrors the scripting API's fail-fast duplicate-output check (``env.overwriteOutput``)
    so a call that would collide with an existing alias never submits a job
    at all -- but, unlike the old behaviour, this does **not** publish a
    usable alias yet. The name is only bound to a real backing artifact by
    :func:`_bind_output` once the job has actually succeeded; until then a
    ``MakeFeatureLayer`` / ``GetCount`` / cursor / GP call against this name
    keeps its prior alias if it had one, and otherwise fails to resolve --
    never an imaginary dataset or the workspace's layer 0.
    """

    if not isinstance(name, str) or not name:
        return
    if not session.overwrite_output and session.get_layer(name) is not None:
        raise HonuaGpConfigurationError(
            f"Layer alias {name!r} already exists; set env.overwriteOutput = True to replace."
        )
    projected.output_name = name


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


def _bind_persisted_output(
    projected: _ProjectedCall, *, session: HonuaSession, result_bundle: tuple[Any, tuple[str, str, str | None]]
) -> None:
    results, meta = result_bundle
    persisted = read_persisted_layer_output(results, meta=meta)
    output_name = projected.output_name
    if not isinstance(output_name, str) or not output_name:
        return
    match = _HONUA_LAYER_URI.match(projected.origin or "")
    ws = session.workspace or ""
    ws_parts = [p for p in ws[len("honua://services/") :].split("/") if p] if ws.startswith("honua://services/") else []
    service_id = match["service"] if match is not None else (ws_parts[0] if ws_parts else "default")
    session.register_layer(
        LayerAlias(
            name=output_name,
            source=f"honua://services/{service_id}/{persisted.layer_id}",
            workspace=f"honua://services/{service_id}",
            kind="layer",
        )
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
    if projected.persisted_layer_output:
        _bind_persisted_output(
            projected, session=session, result_bundle=(outcome.results, (qualified, job_id, compat_anchor))
        )
        return
    artifact = read_output_artifact(outcome.results, function=qualified, job_id=job_id, compat_anchor=compat_anchor)
    artifact = replace(artifact, origin=projected.origin)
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


def _reject_nondefault_token(tool: str, param: str, value: Any, *default_tokens: str, reason: str) -> None:
    if value is None:
        return
    if isinstance(value, str) and value.strip().upper() in default_tokens:
        return
    raise HonuaGpConfigurationError(
        f"{tool} {param}={value!r} is not supported by the shim; {reason}"
    )


def _reject_if_set(tool: str, param: str, value: Any, *, reason: str) -> None:
    if value is None:
        return
    if isinstance(value, str) and not value.strip():
        return
    if isinstance(value, (list, tuple, dict)) and len(value) == 0:
        return
    raise HonuaGpConfigurationError(
        f"{tool} {param}={value!r} is not supported by the shim; {reason}"
    )


def _reject_nondefault_flag(
    tool: str, param: str, value: Any, *, default: bool, true_token: str, false_token: str, reason: str
) -> None:
    if value is None:
        return
    if isinstance(value, bool):
        is_default = value == default
    elif isinstance(value, str):
        token = value.strip().upper()
        if token == true_token:
            is_default = default is True
        elif token == false_token:
            is_default = default is False
        else:
            is_default = False
    else:
        is_default = False
    if not is_default:
        raise HonuaGpConfigurationError(
            f"{tool} {param}={value!r} is not supported by the shim; {reason}"
        )


def _validate_buffer_options(bound: Mapping[str, Any]) -> None:
    _reject_nondefault_token(
        "analysis.Buffer", "line_side", bound.get("line_side"), "FULL",
        reason="honua-server's analytics.buffer-aggregate always buffers symmetrically; "
        "LEFT/RIGHT/OUTSIDE_ONLY are not modelled.",
    )
    _reject_nondefault_token(
        "analysis.Buffer", "line_end_type", bound.get("line_end_type"), "ROUND",
        reason="honua-server always emits round buffer ends; FLAT is not modelled.",
    )
    _reject_nondefault_token(
        "analysis.Buffer", "method", bound.get("method"), "PLANAR",
        reason="honua-server's buffer process is planar-only; GEODESIC is not modelled.",
    )


def _validate_spatial_join_options(bound: Mapping[str, Any]) -> None:
    _reject_nondefault_token(
        "analysis.SpatialJoin", "join_operation", bound.get("join_operation"), "JOIN_ONE_TO_ONE",
        reason="honua-server's analytics.spatial-join always emits one output row per join match; "
        "JOIN_ONE_TO_MANY cardinality is not modelled.",
    )
    _reject_nondefault_token(
        "analysis.SpatialJoin", "join_type", bound.get("join_type"), "KEEP_ALL",
        reason="honua-server's analytics.spatial-join does not drop unmatched target features; "
        "KEEP_COMMON is not modelled.",
    )
    _reject_if_set(
        "analysis.SpatialJoin", "field_mapping", bound.get("field_mapping"),
        reason="custom field mapping/merge rules are not modelled by analytics.spatial-join.",
    )
    _reject_if_set(
        "analysis.SpatialJoin", "distance_field_name", bound.get("distance_field_name"),
        reason="the join distance is not written back as an output field by analytics.spatial-join.",
    )


def _validate_dissolve_options(bound: Mapping[str, Any]) -> None:
    _reject_if_set(
        "management.Dissolve", "statistics_fields", bound.get("statistics_fields"),
        reason="per-group statistics aggregation is not modelled by generalization.dissolve.",
    )
    _reject_nondefault_flag(
        "management.Dissolve", "multi_part", bound.get("multi_part"),
        default=True, true_token="MULTI_PART", false_token="SINGLE_PART",
        reason="honua-server's generalization.dissolve always emits multi-part output; "
        "SINGLE_PART is not modelled.",
    )
    _reject_nondefault_flag(
        "management.Dissolve", "unsplit_lines", bound.get("unsplit_lines"),
        default=False, true_token="UNSPLIT_LINES", false_token="DISSOLVE_LINES",
        reason="line-unsplitting is not modelled by generalization.dissolve.",
    )


def _validate_project_options(bound: Mapping[str, Any]) -> None:
    _reject_if_set(
        "management.Project", "transform_method", bound.get("transform_method"),
        reason="geographic (datum) transformations are not modelled by conversion.feature-project.",
    )
    _reject_if_set(
        "management.Project", "in_coor_system", bound.get("in_coor_system"),
        reason="overriding the input spatial reference is not modelled by conversion.feature-project.",
    )
    _reject_nondefault_flag(
        "management.Project", "preserve_shape", bound.get("preserve_shape"),
        default=False, true_token="PRESERVE_SHAPE", false_token="NO_PRESERVE_SHAPE",
        reason="shape-preserving transformation is not modelled by conversion.feature-project.",
    )
    _reject_if_set(
        "management.Project", "max_deviation", bound.get("max_deviation"),
        reason="shape-preservation deviation tolerance is not modelled by conversion.feature-project.",
    )
    _reject_nondefault_flag(
        "management.Project", "vertical", bound.get("vertical"),
        default=False, true_token="VERTICAL", false_token="NO_VERTICAL",
        reason="vertical (Z-value) transformation is not modelled by conversion.feature-project.",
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


def _selection_where(
    value: Any,
    *,
    session: HonuaSession,
    tool: str,
    param: str,
    filterable: bool = True,
) -> str | None:
    """Return the selection an input layer alias carries, if any.

    ``filterable=False`` marks an input the process cannot filter; a selection
    there is rejected instead of running the tool on every feature.
    """

    alias = session.get_layer(value) if isinstance(value, str) else None
    where = alias.where if alias is not None else None
    if not where:
        return None
    if not filterable:
        raise HonuaGpConfigurationError(
            f"{tool} {param}={value!r} has the selection {where!r}, but honua-server's process "
            "cannot filter that input, so the tool would run on every feature. Clear the selection first."
        )
    return where


def _combine_where(*clauses: Any) -> str | None:
    parts = [clause for clause in clauses if isinstance(clause, str) and clause.strip()]
    if len(parts) <= 1:
        return parts[0] if parts else None
    return " AND ".join(f"({part})" for part in parts)


# Per-tool projections (scripting-API signature -> process inputs)


def _project_buffer(bound: Mapping[str, Any], *, session: HonuaSession, projected: _ProjectedCall) -> None:
    _validate_buffer_options(bound)
    layer_id = resolve_layer_id(bound.get("in_features"), session=session)
    distance, unit = _parse_linear_distance(bound.get("buffer_distance_or_field"))
    inputs: dict[str, Any] = {"layerId": layer_id, "distance": distance, "unit": unit}
    # Scripting-API dissolve_option ALL/LIST -> dissolve=true; NONE -> dissolve=false.
    dissolve_option = bound.get("dissolve_option")
    if dissolve_option is not None:
        inputs["dissolve"] = str(dissolve_option).upper() != "NONE"
    if bound.get("dissolve_field"):
        inputs["groupByFields"] = _csv_fields(bound.get("dissolve_field"))
    where = _combine_where(
        _selection_where(bound.get("in_features"), session=session, tool="analysis.Buffer", param="in_features"),
        bound.get("where_clause"),
    )
    if where:
        inputs["where"] = where
    projected.inputs = inputs
    projected.origin = _layer_origin(bound.get("in_features"), session=session)
    _reserve_output(bound.get("out_feature_class"), session=session, projected=projected)


def _project_spatial_join(bound: Mapping[str, Any], *, session: HonuaSession, projected: _ProjectedCall) -> None:
    _validate_spatial_join_options(bound)
    layer_id = resolve_layer_id(bound.get("target_features"), session=session)
    join_id = resolve_layer_id(bound.get("join_features"), session=session)
    inputs: dict[str, Any] = {"layerId": layer_id, "joinLayerId": join_id}
    # Map the scripting-API match_option vocabulary onto honua-server's predicate enum.
    match_option = bound.get("match_option")
    if match_option is not None:
        predicate, distance = _match_option_to_predicate(match_option, bound.get("search_radius"))
        inputs["predicate"] = predicate
        if distance is not None:
            inputs["distance"] = distance
    _selection_where(
        bound.get("join_features"), session=session, tool="analysis.SpatialJoin", param="join_features",
        filterable=False,
    )
    where = _combine_where(
        _selection_where(
            bound.get("target_features"), session=session, tool="analysis.SpatialJoin", param="target_features"
        ),
        bound.get("where_clause"),
    )
    if where:
        inputs["where"] = where
    projected.inputs = inputs
    projected.origin = _layer_origin(bound.get("target_features"), session=session)
    _reserve_output(bound.get("out_feature_class"), session=session, projected=projected)


_SEARCH_RADIUS_TO_METERS: dict[str, float] = {
    "meters": 1.0,
    "meter": 1.0,
    "m": 1.0,
    "kilometers": 1000.0,
    "kilometer": 1000.0,
    "km": 1000.0,
    "feet": 0.3048,
    "foot": 0.3048,
    "ft": 0.3048,
    "foot_us": 1200.0 / 3937.0,
    "feet_us": 1200.0 / 3937.0,
    "surveyfeet": 1200.0 / 3937.0,
    "surveyfoot": 1200.0 / 3937.0,
    "survey_feet": 1200.0 / 3937.0,
    "survey_foot": 1200.0 / 3937.0,
    "ussurveyfeet": 1200.0 / 3937.0,
    "ussurveyfoot": 1200.0 / 3937.0,
    "us_survey_feet": 1200.0 / 3937.0,
    "us_survey_foot": 1200.0 / 3937.0,
    "miles": 1609.344,
    "mile": 1609.344,
    "mi": 1609.344,
    "miles_int": 1609.344,
    "nauticalmiles": 1852.0,
    "nauticalmile": 1852.0,
    "nautical_miles": 1852.0,
    "nautical_mile": 1852.0,
    "nmi": 1852.0,
    "yards": 0.9144,
    "yard": 0.9144,
    "yd": 0.9144,
}


def _parse_search_radius(value: Any) -> float:
    """Convert a SpatialJoin ``search_radius`` argument into meters.

    ``analytics.spatial-join`` accepts a numeric ``distance`` in meters with no
    separate unit input. Accepts a numeric value (interpreted as meters) or a
    linear-unit string such as ``"1 Mile"`` or ``"500 Feet"`` and converts to
    meters so units are never discarded.
    """
    if isinstance(value, bool):
        raise HonuaGpConfigurationError(f"SpatialJoin search_radius {value!r} is not a number.")
    if isinstance(value, (int, float)):
        magnitude = float(value)
        if not math.isfinite(magnitude) or magnitude < 0:
            raise HonuaGpConfigurationError(f"SpatialJoin search_radius {value!r} must be a non-negative finite number.")
        return magnitude
    if not isinstance(value, str) or not value.strip():
        raise HonuaGpConfigurationError(
            f"SpatialJoin search_radius {value!r} is not a number or a linear-unit string."
        )
    parts = value.strip().split()
    try:
        magnitude = float(parts[0])
    except ValueError as exc:
        raise HonuaGpConfigurationError(
            f"SpatialJoin search_radius {value!r} does not start with a number."
        ) from exc
    if not math.isfinite(magnitude) or magnitude < 0:
        raise HonuaGpConfigurationError(f"SpatialJoin search_radius {value!r} must be a non-negative finite number.")
    unit_token = "_".join(parts[1:]).lower() if len(parts) > 1 else "meters"
    factor = _SEARCH_RADIUS_TO_METERS.get(unit_token)
    if factor is None:
        raise HonuaGpConfigurationError(
            f"SpatialJoin search_radius unit {unit_token!r} is not supported; "
            "supported units: Meters, Kilometers, Feet, Foot_US/SurveyFeet, Miles, NauticalMiles, Yards."
        )
    return magnitude * factor


def _match_option_to_predicate(match_option: Any, search_radius: Any) -> tuple[str, float | None]:
    token = str(match_option).upper()
    # ArcPy SpatialJoin uses target-subject semantics ("CONTAINS" means target
    # contains join; "WITHIN" means target is within join), whereas honua-server
    # analytics.spatial-join uses join-subject semantics ("contains" means join
    # contains target; "within" means join is within target).
    mapping = {
        "INTERSECT": ("intersects", None),
        "CONTAINS": ("within", None),
        "WITHIN": ("contains", None),
        "WITHIN_A_DISTANCE": ("dwithin", None),
    }
    if token not in mapping:
        raise HonuaGpConfigurationError(
            f"SpatialJoin match_option {match_option!r} has no honua-server "
            "predicate equivalent; supported: INTERSECT, CONTAINS, WITHIN, "
            "WITHIN_A_DISTANCE."
        )
    predicate, _ = mapping[token]
    distance: float | None = None
    if predicate == "dwithin":
        if search_radius is None:
            raise HonuaGpConfigurationError(
                "SpatialJoin match_option=WITHIN_A_DISTANCE requires a "
                "search_radius (e.g. '100 Meters')."
            )
        distance = _parse_search_radius(search_radius)
    return predicate, distance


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
    _selection_where(name, session=session, tool=tool, param="in_features", filterable=False)
    _reject_if_set(
        tool, "where_clause", bound.get("where_clause"),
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
    where = _combine_where(
        _selection_where(bound.get("in_features"), session=session, tool="management.Dissolve", param="in_features"),
        bound.get("where_clause"),
    )
    if where:
        inputs["where"] = where
    projected.inputs = inputs
    projected.origin = _layer_origin(bound.get("in_features"), session=session)
    _reserve_output(bound.get("out_feature_class"), session=session, projected=projected)


def _project_project(bound: Mapping[str, Any], *, session: HonuaSession, projected: _ProjectedCall) -> None:
    _validate_project_options(bound)
    layer_id = resolve_layer_id(bound.get("in_dataset"), session=session)
    target = bound.get("out_coor_system")
    target_srid = _coerce_srid(target)
    _selection_where(
        bound.get("in_dataset"), session=session, tool="management.Project", param="in_dataset", filterable=False
    )
    projected.inputs = {"layerId": layer_id, "targetSrid": target_srid}
    projected.origin = _layer_origin(bound.get("in_dataset"), session=session)
    _reserve_output(bound.get("out_dataset"), session=session, projected=projected)


def _coerce_srid(value: Any) -> int:
    """Coerce a scripting-API spatial-reference argument into an integer SRID.

    The scripting API's ``out_coor_system`` is usually an EPSG/WKID int (``4326``) or a
    numeric string. honua-server's ``conversion.feature-project`` takes a
    plain ``targetSrid`` integer, so the shim accepts the int / numeric-string
    forms and rejects opaque ``SpatialReference`` objects with a clear
    message instead of POSTing an unparseable value.
    """

    if isinstance(value, bool):
        raise HonuaGpConfigurationError("Project out_coor_system must be an EPSG/WKID code, not a bool.")
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    factory_code = getattr(value, "factoryCode", None)
    if isinstance(factory_code, int):
        return factory_code
    raise HonuaGpConfigurationError(
        f"Project out_coor_system {value!r} must be an EPSG/WKID code "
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
    bound = _bound(entry, args, kwargs)
    anchor = anchor_for(qualified)

    with record_call(qualified, args=args, kwargs=kwargs, writer=session.audit_writer()) as record:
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
        record["process_inputs"] = _redact_value(
            dict(projected.audit_inputs or projected.inputs), context="process_inputs"
        )
        record["job_id"] = outcome.job_id
        record["job_status"] = outcome.status
        record["result_shape"] = _shape_of({"output": output_name, "jobId": outcome.job_id})
        return Result(
            output=output_name,
            job_id=outcome.job_id,
            outputs=outcome.results,
        )


__all__ = ["Result", "run_layer_process"]
