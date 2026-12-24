"""Typed option dataclasses and wire-input builders for fluent vector analytics GP tools."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from ._geoprocessing_inputs import (
    JsonObject,
    LayerInput,
    OverlayInput,
    coerce_layer_input,
    coerce_overlay_input,
    format_fields,
    format_number,
)
from ._geoprocessing_lifecycle import ExecutionOptions
from ._geoprocessing_models import LayerReference

SPATIAL_JOIN_PROCESS_ID = "analytics.spatial-join"
MANAGED_SPATIAL_JOIN_PROCESS_ID = "analytics.spatial-join-managed"
SUMMARIZE_PROCESS_ID = "statistics.summarize"
NEAR_PROCESS_ID = "proximity.near"
CLUSTER_PROCESS_ID = "analytics.cluster-managed"
DENSITY_PROCESS_ID = "analytics.density-managed"
HOTSPOT_PROCESS_ID = "analytics.hotspot-managed"

SpatialJoinPredicate = Literal["intersects", "contains", "within", "dwithin"]
ClusterAlgorithm = Literal["dbscan", "kmeans"]
DensityMode = Literal["hex", "square"]

_SPATIAL_JOIN_PREDICATES = frozenset({"intersects", "contains", "within", "dwithin"})
_MANAGED_SPATIAL_JOIN_PREDICATES = frozenset({"intersects", "contains", "within"})
_MANAGED_JOIN_STATS = frozenset({"count", "sum", "mean", "min", "max"})
_SUMMARIZE_STATS = frozenset({"count", "sum", "mean", "min", "max", "stddev"})
_CLUSTER_ALGORITHMS = frozenset({"dbscan", "kmeans"})
_DENSITY_MODES = frozenset({"hex", "square"})


def _require_positive_finite(value: float, label: str) -> str:
    formatted = format_number(value, label)
    if value <= 0:
        raise ValueError(f"{label} must be > 0; got {value!r}.")
    return formatted


def _require_min_int(value: int, minimum: int, label: str) -> str:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ValueError(f"{label} must be an integer >= {minimum}; got {value!r}.")
    return str(value)


def _format_semicolon_stats(
    statistics: Sequence[str] | str | None,
    allowed_stats: frozenset[str],
    label: str,
) -> str | None:
    if statistics is None:
        return None
    tokens = (
        [part.strip() for part in statistics.split(";") if part.strip()]
        if isinstance(statistics, str)
        else [str(item).strip() for item in statistics if str(item).strip()]
    )
    if not tokens:
        return None
    for token in tokens:
        field_name, sep, stat_part = token.partition(":")
        stat_name = (stat_part.strip() if sep else field_name.strip()).lower()
        clean_field = field_name.strip() if sep else ""
        if stat_name not in allowed_stats:
            raise ValueError(
                f"{label} statistic {stat_name!r} in {token!r} is unsupported; allowed: {sorted(allowed_stats)!r}."
            )
        if stat_name != "count" and not clean_field:
            raise ValueError(f"{label} entry {token!r} must use 'field:stat' syntax.")
    return ";".join(tokens)


def _format_out_statistics(value: Sequence[Mapping[str, Any]] | str | None) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        cleaned = value.strip()
        return cleaned or None
    entries = [dict(item) for item in value]
    return json.dumps(entries, separators=(",", ":")) if entries else None


@dataclass(frozen=True)
class SpatialJoinOptions:
    """Typed options for ``spatial_join`` (catalog or managed)."""

    predicate: SpatialJoinPredicate = "intersects"
    distance: float | None = None
    join_where: str | None = None
    carry_fields: Sequence[str] | str | None = None
    statistics: Sequence[str] | str | None = None
    out_statistics: Sequence[Mapping[str, Any]] | str | None = None
    execution: ExecutionOptions | None = None

    def __post_init__(self) -> None:
        if self.predicate not in _SPATIAL_JOIN_PREDICATES:
            raise ValueError(
                f"predicate must be one of {sorted(_SPATIAL_JOIN_PREDICATES)!r}; got {self.predicate!r}."
            )
        if self.distance is not None:
            _require_positive_finite(self.distance, "distance")
        if self.predicate == "dwithin" and self.distance is None:
            raise ValueError("distance is required when predicate='dwithin'.")


@dataclass(frozen=True)
class SummarizeOptions:
    """Typed options for ``statistics.summarize``."""

    case_fields: Sequence[str] | str | None = None
    statistics: Sequence[str] | str | None = None
    execution: ExecutionOptions | None = None


@dataclass(frozen=True)
class NearOptions:
    """Typed options for ``proximity.near``."""

    near_id_field: str | None = None
    search_radius: float | None = None
    execution: ExecutionOptions | None = None

    def __post_init__(self) -> None:
        if self.search_radius is not None:
            _require_positive_finite(self.search_radius, "search_radius")


@dataclass(frozen=True)
class ClusterOptions:
    """Typed options for ``analytics.cluster-managed``."""

    algorithm: ClusterAlgorithm = "dbscan"
    eps: float | None = None
    min_points: int | None = None
    k: int | None = None
    execution: ExecutionOptions | None = None

    def __post_init__(self) -> None:
        if self.algorithm not in _CLUSTER_ALGORITHMS:
            raise ValueError(
                f"algorithm must be one of {sorted(_CLUSTER_ALGORITHMS)!r}; got {self.algorithm!r}."
            )
        if self.algorithm == "dbscan":
            if self.eps is None or self.min_points is None:
                raise ValueError("algorithm='dbscan' requires both eps (> 0) and min_points (>= 1).")
            _require_positive_finite(self.eps, "eps")
            _require_min_int(self.min_points, 1, "min_points")
            return
        if self.k is None:
            raise ValueError("algorithm='kmeans' requires k (>= 1).")
        _require_min_int(self.k, 1, "k")


@dataclass(frozen=True)
class DensityOptions:
    """Typed options for ``analytics.density-managed``."""

    cell_size: float
    mode: DensityMode = "hex"
    weight_field: str | None = None
    execution: ExecutionOptions | None = None

    def __post_init__(self) -> None:
        _require_positive_finite(self.cell_size, "cell_size")
        if self.mode not in _DENSITY_MODES:
            raise ValueError(f"mode must be one of {sorted(_DENSITY_MODES)!r}; got {self.mode!r}.")


@dataclass(frozen=True)
class HotspotOptions:
    """Typed options for ``analytics.hotspot-managed``."""

    field: str
    distance_band: float
    execution: ExecutionOptions | None = None

    def __post_init__(self) -> None:
        if not self.field.strip():
            raise ValueError("field must be a non-empty attribute name.")
        if isinstance(self.distance_band, bool) or not math.isfinite(self.distance_band) or self.distance_band <= 0:
            raise ValueError(f"distance_band must be a finite positive number; got {self.distance_band!r}.")


_SQL_QUOTED_RE = re.compile(r"'(?:[^']|'')*'" r'|"(?:[^"]|"")*"')
_OR_RE = re.compile(r"\bOR\b", re.IGNORECASE)


def _catalog_join_layer(join_layer: LayerInput | OverlayInput) -> LayerReference:
    if isinstance(join_layer, int) and not isinstance(join_layer, bool) and join_layer >= 0:
        return LayerReference.from_catalog_layer(join_layer)
    if isinstance(join_layer, LayerReference) and join_layer.kind == "catalogLayer" and join_layer.layer_id is not None:
        return join_layer
    raise ValueError(
        "analytics.spatial-join requires join_layer to be a catalog layer int or catalogLayer LayerReference."
    )


def _join_filter(join_layer: LayerReference, join_where: str | None) -> str | None:
    """The one SQL filter the server applies to the join layer."""
    selected = join_layer.to_inputs()
    unsupported = sorted(set(selected) - {"layerId", "where"})
    if unsupported:
        raise ValueError(
            f"The server filters the join layer of a spatial join by SQL only, so it cannot apply {unsupported!r} "
            "from its selection. Use LayerSelection(where=...)."
        )
    clauses = [_join_clause(clause) for clause in (selected.get("where"), join_where) if clause and clause.strip()]
    return " AND ".join(clauses) or None


def _join_clause(clause: str) -> str:
    """*clause* without the brackets around all of it, which the server does not read."""
    clause = clause.strip()
    masked = _SQL_QUOTED_RE.sub(lambda quoted: " " * len(quoted.group()), clause)
    if _OR_RE.search(masked):
        raise ValueError(
            f"The server filters the join layer of a spatial join by comparisons joined by AND only, so it cannot "
            f"apply {clause!r}."
        )
    closing = _closing_brackets(masked)
    if closing is None or "'" in masked or '"' in masked:
        raise ValueError(f"The join filter {clause!r} has a bracket or a quotation mark without its pair.")
    is_wrapped = closing.get(0) == len(clause) - 1 and clause[1:-1].strip()
    return _join_clause(clause[1:-1]) if is_wrapped else clause


def _closing_brackets(text: str) -> dict[int, int] | None:
    """Where each bracket of *text* closes, by where it opens, or ``None`` when one has no pair."""
    opened: list[int] = []
    pairs: dict[int, int] = {}
    for position, character in enumerate(text):
        if character == "(":
            opened.append(position)
        elif character == ")":
            if not opened:
                return None
            pairs[opened.pop()] = position
    return None if opened else pairs


def _build_catalog_spatial_join(
    target: LayerReference, join_layer: LayerInput | OverlayInput, opts: SpatialJoinOptions
) -> tuple[str, JsonObject]:
    if opts.statistics is not None:
        raise ValueError("Use out_statistics (not statistics) for catalog analytics.spatial-join.")
    join = _catalog_join_layer(join_layer)
    if target.layer_id == join.layer_id:
        raise ValueError("join_layer must differ from the target catalog layer (self-join is not supported).")
    inputs = target.to_inputs()
    inputs["joinLayerId"] = str(join.layer_id)
    inputs["predicate"] = opts.predicate
    if opts.distance is not None:
        inputs["distance"] = _require_positive_finite(opts.distance, "distance")
    join_filter = _join_filter(join, opts.join_where)
    if join_filter is not None:
        inputs["joinWhere"] = join_filter
    carry = format_fields(opts.carry_fields)
    if carry is not None:
        inputs["carryFields"] = carry
    out_stats = _format_out_statistics(opts.out_statistics)
    if out_stats is not None:
        inputs["outStatistics"] = out_stats
    return SPATIAL_JOIN_PROCESS_ID, inputs


def _build_managed_spatial_join(
    target: LayerReference,
    join_layer: LayerInput | OverlayInput,
    opts: SpatialJoinOptions,
) -> tuple[str, JsonObject]:
    if opts.predicate not in _MANAGED_SPATIAL_JOIN_PREDICATES:
        raise ValueError(
            "analytics.spatial-join-managed only supports predicates 'intersects', 'contains', and 'within'."
        )
    if any(value is not None for value in (opts.distance, opts.join_where, opts.carry_fields, opts.out_statistics)):
        raise ValueError(
            "distance, join_where, carry_fields, and out_statistics apply only to catalog analytics.spatial-join."
        )
    if isinstance(join_layer, int):
        raise ValueError(
            "analytics.spatial-join-managed requires join_layer to be a FeatureCollection, artifact, or URI."
        )
    inputs = target.to_managed_inputs(process_id=MANAGED_SPATIAL_JOIN_PROCESS_ID)
    inputs["join"] = coerce_overlay_input(join_layer)
    inputs["predicate"] = opts.predicate
    stats = _format_semicolon_stats(opts.statistics, _MANAGED_JOIN_STATS, "statistics")
    if stats is not None:
        inputs["statistics"] = stats
    return MANAGED_SPATIAL_JOIN_PROCESS_ID, inputs


def resolve_spatial_join_for_layer(
    target: LayerReference,
    join_layer: LayerInput | OverlayInput,
    options: SpatialJoinOptions | None = None,
) -> tuple[str, JsonObject]:
    """Dispatch spatial join ``(process_id, inputs)`` for an already-coerced target layer."""
    opts = options or SpatialJoinOptions()
    if target.kind == "catalogLayer":
        return _build_catalog_spatial_join(target, join_layer, opts)
    if target.kind in ("inlineGeoJson", "artifactRef"):
        return _build_managed_spatial_join(target, join_layer, opts)
    raise ValueError(
        f"spatial_join() requires a 'catalogLayer', 'inlineGeoJson', or 'artifactRef' input; got {target.kind!r}."
    )


def resolve_spatial_join_call(
    input_layer: LayerInput,
    join_layer: LayerInput | OverlayInput,
    options: SpatialJoinOptions | None = None,
) -> tuple[str, JsonObject]:
    """Dispatch spatial join ``(process_id, inputs)`` by target :attr:`LayerReference.kind`."""
    return resolve_spatial_join_for_layer(coerce_layer_input(input_layer), join_layer, options)


def summarize_params(options: SummarizeOptions | None = None) -> JsonObject:
    """Serialize :class:`SummarizeOptions` into ``statistics.summarize`` wire parameters."""
    opts = options or SummarizeOptions()
    params: JsonObject = {}
    case_fields = format_fields(opts.case_fields)
    if case_fields is not None:
        params["caseFields"] = case_fields
    stats = _format_semicolon_stats(opts.statistics, _SUMMARIZE_STATS, "statistics")
    if stats is not None:
        params["statistics"] = stats
    return params


def build_summarize_inputs(input_layer: LayerInput, options: SummarizeOptions | None = None) -> JsonObject:
    """Build wire inputs for ``statistics.summarize``."""
    inputs = coerce_layer_input(input_layer).to_managed_inputs(process_id=SUMMARIZE_PROCESS_ID)
    inputs.update(summarize_params(options))
    return inputs


def near_params(near_layer: OverlayInput, options: NearOptions | None = None) -> JsonObject:
    """Serialize near-layer and :class:`NearOptions` into ``proximity.near`` wire parameters."""
    opts = options or NearOptions()
    params: JsonObject = {"near": coerce_overlay_input(near_layer)}
    if opts.near_id_field and opts.near_id_field.strip():
        params["nearIdField"] = opts.near_id_field.strip()
    if opts.search_radius is not None:
        params["searchRadius"] = _require_positive_finite(opts.search_radius, "search_radius")
    return params


def build_near_inputs(
    input_layer: LayerInput,
    near_layer: OverlayInput,
    options: NearOptions | None = None,
) -> JsonObject:
    """Build wire inputs for ``proximity.near``."""
    inputs = coerce_layer_input(input_layer).to_managed_inputs(process_id=NEAR_PROCESS_ID)
    inputs.update(near_params(near_layer, options))
    return inputs


def cluster_params(options: ClusterOptions) -> JsonObject:
    """Serialize :class:`ClusterOptions` into ``analytics.cluster-managed`` wire parameters."""
    params: JsonObject = {"algorithm": options.algorithm}
    if options.algorithm == "dbscan":
        if options.eps is None or options.min_points is None:
            raise ValueError("algorithm='dbscan' requires both eps and min_points.")
        params["eps"] = _require_positive_finite(options.eps, "eps")
        params["minPoints"] = _require_min_int(options.min_points, 1, "min_points")
    else:
        if options.k is None:
            raise ValueError("algorithm='kmeans' requires k.")
        params["k"] = _require_min_int(options.k, 1, "k")
    return params


def build_cluster_inputs(input_layer: LayerInput, options: ClusterOptions) -> JsonObject:
    """Build wire inputs for ``analytics.cluster-managed``."""
    inputs = coerce_layer_input(input_layer).to_managed_inputs(process_id=CLUSTER_PROCESS_ID)
    inputs.update(cluster_params(options))
    return inputs


def density_params(options: DensityOptions) -> JsonObject:
    """Serialize :class:`DensityOptions` into ``analytics.density-managed`` wire parameters."""
    params: JsonObject = {
        "mode": options.mode,
        "cellSize": _require_positive_finite(options.cell_size, "cell_size"),
    }
    if options.weight_field and options.weight_field.strip():
        params["weightField"] = options.weight_field.strip()
    return params


def build_density_inputs(input_layer: LayerInput, options: DensityOptions) -> JsonObject:
    """Build wire inputs for ``analytics.density-managed``."""
    inputs = coerce_layer_input(input_layer).to_managed_inputs(process_id=DENSITY_PROCESS_ID)
    inputs.update(density_params(options))
    return inputs


def hotspot_params(options: HotspotOptions) -> JsonObject:
    """Serialize :class:`HotspotOptions` into ``analytics.hotspot-managed`` wire parameters."""
    return {
        "field": options.field.strip(),
        "distanceBand": _require_positive_finite(options.distance_band, "distance_band"),
    }


def build_hotspot_inputs(input_layer: LayerInput, options: HotspotOptions) -> JsonObject:
    """Build wire inputs for ``analytics.hotspot-managed``."""
    inputs = coerce_layer_input(input_layer).to_managed_inputs(process_id=HOTSPOT_PROCESS_ID)
    inputs.update(hotspot_params(options))
    return inputs
