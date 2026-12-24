"""Projection adapter for ``analysis.SpatialJoin`` -> ``analytics.spatial-join``.

The server copies the join layer's fields only when they are asked for. It returns the values of every match as a
list, and a copied field replaces a target field of the same name. The tool asks for every attribute field, keeps the
value of the first match, and puts a field whose name is taken under ``<name>_1``.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from ._distance import METRES, is_blank, parse_distance
from ._errors import ExecuteError, HonuaGpConfigurationError
from ._layer_inputs import input_filter, reject_limited_input
from ._layer_reads import ID_BATCH_SIZE, dataset_srid
from ._output_artifact import OutputArtifact
from ._projector_helpers import (
    TokenRule,
    layer_endpoint,
    layer_fields,
    layer_origin,
    reject_if_set,
    reject_token,
    reserve_output,
)
from ._resolve import process_layer_name
from ._session import HonuaSession

_TOOL = "analysis.SpatialJoin"
_JOIN_COUNT = "JOIN_COUNT"


@dataclass(frozen=True, slots=True)
class _JoinedFields:
    """The join layer's fields in the output, and the target values that they displace on the server."""

    names: tuple[str, ...]
    renamed: Mapping[str, str]
    """Join field -> its output name, for each name that the target layer already uses."""
    target_values: Mapping[Any, Mapping[str, Any]]
    """Target object id -> the target's own values of the renamed fields."""
    target_id_field: str

    def complete(self, artifact: OutputArtifact) -> OutputArtifact:
        """Give each output row the first match of every join field, beside its own target values."""

        return replace(artifact, features=tuple(self._complete_row(row, artifact) for row in artifact.features))

    def _complete_row(self, row: Mapping[str, Any], artifact: OutputArtifact) -> dict[str, Any]:
        properties = dict(row.get("properties") or {})
        first_matches = {name: _first_match(properties.get(name)) for name in self.names}
        own_values = self._target_values_of(properties, artifact) if self.renamed else {}
        renamed_matches = {output: first_matches.pop(name) for name, output in self.renamed.items()}
        return {**row, "properties": {**properties, **first_matches, **own_values, **renamed_matches}}

    def _target_values_of(self, properties: Mapping[str, Any], artifact: OutputArtifact) -> Mapping[str, Any]:
        object_id = properties.get(self.target_id_field)
        values = self.target_values.get(object_id)
        if values is None:
            raise ExecuteError(
                f"{_TOOL} job {artifact.job_id} returned target feature {object_id!r}, which was not in the target "
                "layer before the join, so its own field values are not known. Run the tool again.",
                function=_TOOL,
                error_kind="unreadable_output",
            )
        return values


def _first_match(values: Any) -> Any:
    return next(iter(values), None) if isinstance(values, list) else values


def _joined_fields(
    bound: Mapping[str, Any], *, target_filter: Mapping[str, str], session: HonuaSession
) -> _JoinedFields:
    join_layer, target_layer = bound.get("join_features"), bound.get("target_features")
    names = [
        field.name
        for field in layer_fields(join_layer, session=session)
        if not (field.is_geometry or field.is_object_id)
    ]
    target_fields = layer_fields(target_layer, session=session)
    target_id_field = next((field.name for field in target_fields if field.is_object_id), "")
    reserved = sorted({_JOIN_COUNT, target_id_field} & set(names))
    if reserved:
        raise HonuaGpConfigurationError(
            f"{_TOOL} join_features={join_layer!r} has a field named {reserved[0]!r}, which the output needs for the "
            "target feature's id or its number of matches. Rename the field in the join layer."
        )
    renamed = _names_beside(names, taken={field.name for field in target_fields})
    target_values = {}
    if renamed and not target_id_field:
        raise HonuaGpConfigurationError(
            f"{_TOOL} target_features={target_layer!r} has no object id field, which is needed to keep its values of "
            f"{', '.join(renamed)} beside those of the join layer. Rename the fields in one of the layers."
        )
    if renamed:
        columns = (target_id_field, *renamed)
        rows = _target_rows(layer_endpoint(target_layer, session=session), columns, target_filter)
        target_values = {row.get(target_id_field): {name: row.get(name) for name in renamed} for row in rows}
    return _JoinedFields(tuple(names), renamed, target_values, target_id_field)


def _target_rows(
    endpoint: tuple[Any, int], columns: Sequence[str], target_filter: Mapping[str, str]
) -> Iterator[Mapping[str, Any]]:
    """The *columns* of each target feature, as GeoJSON, which writes dates and booleans as a job result does."""

    service, layer_id = endpoint
    for selected in _id_batches(target_filter.get("objectIds")):
        rows = service.query_items(
            layer_id, where=target_filter.get("where", "1=1"), out_fields=columns, return_geometry=False,
            extra_params={"f": "geojson", **selected},
        )
        yield from (
        (
            row.properties
            if getattr(row, "properties", None) is not None
            else row.raw.get("properties") or row.raw.get("attributes") or {}
        )
        for row in rows
    )


def _id_batches(object_ids: str | None) -> Iterator[dict[str, str]]:
    """Query parameters that read the selected features in short requests, or every feature without a selection."""

    if object_ids is None:
        yield {}
        return
    selected = object_ids.split(",")
    for start in range(0, len(selected), ID_BATCH_SIZE):
        yield {"objectIds": ",".join(selected[start : start + ID_BATCH_SIZE])}


def _names_beside(names: Iterable[str], *, taken: set[str]) -> dict[str, str]:
    """An unused output name for each of *names* that is already taken."""

    used = taken | set(names)
    renamed = {}
    for name in names:
        if name in taken:
            suffix = 1
            while f"{name}_{suffix}" in used:
                suffix += 1
            renamed[name] = f"{name}_{suffix}"
            used.add(renamed[name])
    return renamed


def _validate_spatial_join_options(bound: Mapping[str, Any]) -> None:
    reject_token(
        "analysis.SpatialJoin join_operation", bound.get("join_operation"),
        rule=TokenRule(
            ("JOIN_ONE_TO_ONE",),
            "honua-server's analytics.spatial-join always emits one output row per target feature; "
            "JOIN_ONE_TO_MANY cardinality is not modelled.",
        ),
    )
    reject_token(
        "analysis.SpatialJoin join_type", bound.get("join_type"),
        rule=TokenRule(
            ("KEEP_ALL",),
            "honua-server's analytics.spatial-join does not drop unmatched target features; "
            "KEEP_COMMON is not modelled.",
        ),
    )
    reject_if_set(
        "analysis.SpatialJoin field_mapping", bound.get("field_mapping"),
        reason="custom field mapping/merge rules are not modelled by analytics.spatial-join.",
    )
    reject_if_set(
        "analysis.SpatialJoin distance_field_name", bound.get("distance_field_name"),
        reason="the join distance is not written back as an output field by analytics.spatial-join.",
    )
    match_option = bound.get("match_option")
    within_distance = match_option is not None and _match_option_to_predicate(match_option) == "dwithin"
    if not within_distance and not is_blank(bound.get("search_radius")):
        raise HonuaGpConfigurationError(
            "analysis.SpatialJoin search_radius applies only with match_option='WITHIN_A_DISTANCE'."
        )


def project_spatial_join(bound: Mapping[str, Any], *, session: HonuaSession, projected: Any) -> None:
    _validate_spatial_join_options(bound)
    inputs: dict[str, Any] = {}
    # Map the scripting-API match_option vocabulary onto honua-server's predicate enum.
    match_option = bound.get("match_option")
    if match_option is not None:
        inputs["predicate"] = _match_option_to_predicate(match_option)
        if inputs["predicate"] == "dwithin":
            inputs["distance"] = _spatial_join_metres(bound, session=session)
    reject_limited_input(f"{_TOOL} join_features", bound.get("join_features"), session=session)
    inputs["layerId"] = process_layer_name(bound.get("target_features"), session=session)
    inputs["joinLayerId"] = process_layer_name(bound.get("join_features"), session=session)
    target_filter = input_filter("target_features", bound, session=session)
    inputs.update(target_filter)
    joined = _joined_fields(bound, target_filter=target_filter, session=session)
    if joined.names:
        inputs["carryFields"] = ",".join(joined.names)
        projected.complete_output = joined.complete
    projected.inputs = inputs
    projected.origin = layer_origin(bound.get("target_features"), session=session)
    reserve_output(bound.get("out_feature_class"), session=session, projected=projected)


def _match_option_to_predicate(match_option: Any) -> str:
    token = str(match_option).upper()
    # The scripting API uses target-subject semantics ("CONTAINS" means target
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


__all__ = ["project_spatial_join"]
