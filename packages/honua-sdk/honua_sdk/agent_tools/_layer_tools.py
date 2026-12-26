"""Layer discovery, count, extent, and summary statistics tools for agents."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from honua_sdk._source_statistics import build_statistics_query, extract_count
from honua_sdk.models import Query, StatisticSpec
from honua_sdk.protocols._typed_responses import FeatureServerMetadata

from ._serialization import (
    DispatchOutcome,
    optional_str_list,
    require_int,
    require_str,
)

if TYPE_CHECKING:
    from ._executor import CallContext, ToolGenerator

_BBOX_LENGTH = 4
_SUMMARY_MAX_CHARS = 160


def optional_bbox(args: Mapping[str, Any]) -> tuple[float, float, float, float] | None:
    """Extract an optional 4-number finite bounding box ``[min_x, min_y, max_x, max_y]``."""
    raw = args.get("bbox")
    if raw is None:
        return None
    if not isinstance(raw, Sequence) or isinstance(raw, str | bytes) or len(raw) != _BBOX_LENGTH:
        raise ValueError("Argument 'bbox' must be a list of 4 finite numbers.")
    coords: list[float] = []
    for item in raw:
        if isinstance(item, bool) or not isinstance(item, int | float) or not math.isfinite(float(item)):
            raise ValueError("Argument 'bbox' must be a list of 4 finite numbers.")
        coords.append(float(item))
    return (coords[0], coords[1], coords[2], coords[3])


def compact_process_list(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Summarize a process catalog to id, title, and one-line purpose."""
    raw_items = payload.get("processes")
    summaries: list[dict[str, Any]] = []
    if isinstance(raw_items, Sequence) and not isinstance(raw_items, str | bytes):
        for entry in raw_items:
            if not isinstance(entry, Mapping):
                continue
            item: dict[str, Any] = {"id": entry.get("id")}
            title = entry.get("title")
            if isinstance(title, str) and title.strip():
                item["title"] = title.strip()
            description = entry.get("description")
            if isinstance(description, str) and description.strip():
                first_line = description.strip().splitlines()[0].strip()
                item["summary"] = first_line[:_SUMMARY_MAX_CHARS]
            summaries.append(item)
    return {"processes": summaries, "count": len(summaries)}


def handle_list_layers(ctx: CallContext, args: Mapping[str, Any]) -> ToolGenerator:
    """List layers and tables published by a FeatureServer service."""
    service_id = require_str(args, "service_id")
    raw_metadata = yield ctx.client.feature_server(service_id).metadata()
    metadata = (
        raw_metadata
        if isinstance(raw_metadata, FeatureServerMetadata)
        else FeatureServerMetadata.from_dict(raw_metadata)
    )
    layers = [
        {"id": ref.id, "name": ref.name, "geometry_type": ref.geometry_type}
        for ref in metadata.layers
    ]
    tables = [{"id": ref.id, "name": ref.name} for ref in metadata.tables]
    return DispatchOutcome(data={"service_id": service_id, "layers": layers, "tables": tables})


def handle_layer_count(ctx: CallContext, args: Mapping[str, Any]) -> ToolGenerator:
    """Count features matching an optional filter or bounding box without downloading rows."""
    service_id = require_str(args, "service_id")
    layer_id = require_int(args, "layer_id")
    where = str(args["where"]) if args.get("where") is not None else None
    bbox = optional_bbox(args)
    query = Query(where=where, bbox=bbox, aggregation={"return_count_only": True})
    result = yield ctx.client.layer(service_id, layer_id).query(query)
    count = extract_count(f"{service_id}/{layer_id}", result)
    return DispatchOutcome(data={"service_id": service_id, "layer_id": layer_id, "count": count})


def handle_layer_extent(ctx: CallContext, args: Mapping[str, Any]) -> ToolGenerator:
    """Return a FeatureServer layer's bounding extent and spatial reference."""
    service_id = require_str(args, "service_id")
    layer_id = require_int(args, "layer_id")
    schema = yield ctx.client.layer(service_id, layer_id).schema()
    extent = (
        {
            "xmin": schema.extent.xmin,
            "ymin": schema.extent.ymin,
            "xmax": schema.extent.xmax,
            "ymax": schema.extent.ymax,
        }
        if schema.extent is not None
        else None
    )
    payload: dict[str, Any] = {
        "service_id": service_id,
        "layer_id": layer_id,
        "srid": schema.srid,
        "extent": extent,
    }
    if schema.spatial_reference is not None:
        payload["spatialReference"] = dict(schema.spatial_reference)
    return DispatchOutcome(data=payload)


def _parse_statistic_specs(raw_stats: Any) -> list[StatisticSpec]:
    if not isinstance(raw_stats, list) or not raw_stats:
        raise ValueError("Argument 'stats' must be a non-empty list of statistic specs.")
    specs: list[StatisticSpec] = []
    for item in raw_stats:
        if not isinstance(item, Mapping):
            raise ValueError("Each entry in 'stats' must be an object.")
        field = item.get("field")
        stat_type = item.get("statistic_type")
        if not isinstance(field, str) or not isinstance(stat_type, str):
            raise ValueError("Each statistic spec requires string 'field' and 'statistic_type'.")
        out_field = item.get("out_field")
        specs.append(
            StatisticSpec(
                field=field,
                statistic_type=stat_type,  # type: ignore[arg-type]
                out_field=str(out_field) if out_field is not None else None,
            )
        )
    return specs


def handle_layer_statistics(ctx: CallContext, args: Mapping[str, Any]) -> ToolGenerator:
    """Compute server-side summary statistics with optional grouping and bbox."""
    service_id = require_str(args, "service_id")
    layer_id = require_int(args, "layer_id")
    specs = _parse_statistic_specs(args.get("stats"))
    where = str(args["where"]) if args.get("where") is not None else None
    group_by = optional_str_list(args, "group_by")
    base_query = build_statistics_query(specs, group_by=group_by, where=where)
    bbox = optional_bbox(args)
    query = Query(where=base_query.where, bbox=bbox, aggregation=base_query.aggregation)
    result = yield ctx.client.layer(service_id, layer_id).query(query)
    rows = [dict(feature.properties) for feature in result.features]
    return DispatchOutcome(
        data={"service_id": service_id, "layer_id": layer_id, "rows": rows, "protocol": result.protocol}
    )
