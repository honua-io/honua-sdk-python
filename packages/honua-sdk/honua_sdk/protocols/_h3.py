"""Typed H3 hexagonal spatial aggregation models and request builders."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from honua_sdk._client_protocol import SupportsAsyncRequest, SupportsSyncRequest
from honua_sdk._http import encode_path_segment
from honua_sdk._masked_printing import print_without_credentials
from honua_sdk._query import ogc_pagination_signals
from honua_sdk._responses import required_rows

from ._base import FeatureId, JsonObject, Params, _params

H3_MIN_RESOLUTION = 0
H3_MAX_RESOLUTION = 15
H3_MAX_K_RING_DISTANCE = 20

H3StatisticType = Literal["count", "sum", "min", "max", "avg", "stddev", "var"]
H3HttpMethod = Literal["GET", "POST"]

_VALID_STATISTIC_TYPES = frozenset({"count", "sum", "min", "max", "avg", "stddev", "var"})
_CELL_INDEX_KEYS = ("cellIndex", "cell_index", "h3Index", "h3_index")
_COUNT_KEYS = ("count", "feature_count", "featureCount")


def validate_h3_resolution(resolution: int) -> int:
    """Validate an H3 resolution in the closed server range ``[0, 15]``."""
    if isinstance(resolution, bool) or not isinstance(resolution, int):
        raise ValueError(f"resolution must be an integer between {H3_MIN_RESOLUTION} and {H3_MAX_RESOLUTION}.")
    if resolution < H3_MIN_RESOLUTION or resolution > H3_MAX_RESOLUTION:
        raise ValueError(
            f"resolution must be between {H3_MIN_RESOLUTION} and {H3_MAX_RESOLUTION}; got {resolution}."
        )
    return resolution


def _validate_k_ring_distance(k_ring_distance: int | None) -> int | None:
    if k_ring_distance is None:
        return None
    if isinstance(k_ring_distance, bool) or not isinstance(k_ring_distance, int):
        raise ValueError("k_ring_distance must be a non-negative integer.")
    if k_ring_distance < 0 or k_ring_distance > H3_MAX_K_RING_DISTANCE:
        raise ValueError(
            f"k_ring_distance must be between 0 and {H3_MAX_K_RING_DISTANCE}; got {k_ring_distance}."
        )
    return k_ring_distance


@dataclass(frozen=True)
class H3StatisticDefinition:
    """Statistic specification for FeatureServer ``queryH3`` ``outStatistics``."""

    statistic_type: H3StatisticType
    on_statistic_field: str
    out_statistic_field_name: str

    def __post_init__(self) -> None:
        if self.statistic_type not in _VALID_STATISTIC_TYPES:
            raise ValueError(
                f"statistic_type must be one of {sorted(_VALID_STATISTIC_TYPES)!r}; got {self.statistic_type!r}."
            )
        if not self.on_statistic_field.strip():
            raise ValueError("on_statistic_field must be a non-empty string.")
        if not self.out_statistic_field_name.strip():
            raise ValueError("out_statistic_field_name must be a non-empty string.")

    def to_dict(self) -> JsonObject:
        """Serialize to the GeoServices ``outStatistics`` entry shape."""
        return {
            "statisticType": self.statistic_type,
            "onStatisticField": self.on_statistic_field.strip(),
            "outStatisticFieldName": self.out_statistic_field_name.strip(),
        }


@print_without_credentials
@dataclass(frozen=True)
class H3QueryOptions:
    """Optional parameters for GeoServices FeatureServer ``queryH3``."""

    where: str | None = None
    k_ring_distance: int | None = None
    out_statistics: Sequence[H3StatisticDefinition] | None = None
    response_format: str = "json"
    method: H3HttpMethod = "GET"
    extra_params: Params = None

    def __post_init__(self) -> None:
        _validate_k_ring_distance(self.k_ring_distance)
        if self.method not in ("GET", "POST"):
            raise ValueError(f"method must be 'GET' or 'POST'; got {self.method!r}.")


@dataclass(frozen=True)
class H3Cell:
    """One H3 hexagonal cell returned by OGC API Features ``/h3`` or FeatureServer ``queryH3``."""

    cell_index: str
    count: int | None = None
    geometry: JsonObject | None = None
    properties: Mapping[str, Any] = field(default_factory=dict)


def _extract_cell_index(attrs: Mapping[str, Any]) -> str:
    for key in _CELL_INDEX_KEYS:
        value = attrs.get(key)
        if value is not None and not isinstance(value, bool) and isinstance(value, (str, int)):
            text = str(value).strip()
            if text:
                return text
    return ""


def _extract_count(attrs: Mapping[str, Any]) -> int | None:
    for key in _COUNT_KEYS:
        value = attrs.get(key)
        if isinstance(value, int) and not isinstance(value, bool):
            return value
        if isinstance(value, float) and value.is_integer():
            return int(value)
    return None


def _parse_cell(attrs: Mapping[str, Any], geometry: Any) -> H3Cell:
    props = dict(attrs)
    geom = dict(geometry) if isinstance(geometry, Mapping) else None
    return H3Cell(
        cell_index=_extract_cell_index(props),
        count=_extract_count(props),
        geometry=geom,
        properties=props,
    )


def _feature_to_cell(feature: Mapping[str, Any], attr_key: str) -> H3Cell:
    raw_attrs = feature.get(attr_key)
    attrs: Mapping[str, Any] = raw_attrs if isinstance(raw_attrs, Mapping) else {}
    return _parse_cell(attrs, feature.get("geometry"))


def _is_cut_short(payload: Mapping[str, Any], returned_count: int) -> bool:
    """Whether an OGC response says that the layer has more cells than it holds."""
    matched_count, has_next_page = ogc_pagination_signals(payload)
    has_more = matched_count is not None and matched_count > returned_count
    return payload.get("truncated") is True or has_next_page or has_more


@dataclass(frozen=True)
class H3AggregationResult:
    """Typed result of an H3 hexagonal spatial aggregation query."""

    resolution: int
    cells: tuple[H3Cell, ...]
    number_returned: int
    exceeded_transfer_limit: bool = False
    raw: Mapping[str, Any] = field(default_factory=dict)

    @classmethod
    def from_ogc_response(cls, payload: Mapping[str, Any], *, resolution: int) -> "H3AggregationResult":
        """Parse an OGC API Features ``/h3`` GeoJSON FeatureCollection response."""
        items = required_rows(payload, "features")
        cells = tuple(_feature_to_cell(feature, "properties") for feature in items if isinstance(feature, Mapping))
        returned = payload.get("numberReturned")
        count = returned if isinstance(returned, int) and not isinstance(returned, bool) else len(cells)
        return cls(
            resolution=resolution,
            cells=cells,
            number_returned=count,
            exceeded_transfer_limit=_is_cut_short(payload, count),
            raw=dict(payload),
        )

    @classmethod
    def from_featureserver_response(cls, payload: Mapping[str, Any], *, resolution: int) -> "H3AggregationResult":
        """Parse a GeoServices FeatureServer ``queryH3`` QueryResponse."""
        items = required_rows(payload, "features")
        cells = tuple(_feature_to_cell(feature, "attributes") for feature in items if isinstance(feature, Mapping))
        exceeded = bool(payload.get("exceededTransferLimit", False))
        return cls(
            resolution=resolution,
            cells=cells,
            number_returned=len(cells),
            exceeded_transfer_limit=exceeded,
            raw=dict(payload),
        )


def build_ogc_h3_params(resolution: int, extra_params: Params = None) -> dict[str, Any]:
    """Build query parameters for OGC API Features ``GET /ogc/features/collections/{id}/h3``."""
    validated = validate_h3_resolution(resolution)
    return _params({"resolution": validated}, extra_params)


def build_featureserver_h3_params(resolution: int, options: H3QueryOptions | None = None) -> dict[str, Any]:
    """Build query/form parameters for FeatureServer ``queryH3``."""
    validated = validate_h3_resolution(resolution)
    opts = options or H3QueryOptions()
    base: dict[str, Any] = {
        "f": opts.response_format,
        "resolution": validated,
    }
    if opts.where is not None:
        base["where"] = opts.where
    if opts.k_ring_distance is not None:
        base["kRingDistance"] = opts.k_ring_distance
    if opts.out_statistics:
        base["outStatistics"] = json.dumps(
            [item.to_dict() for item in opts.out_statistics],
            separators=(",", ":"),
        )
    return _params(base, opts.extra_params)


def _ogc_h3_path(collection_id: FeatureId) -> str:
    return f"/ogc/features/collections/{encode_path_segment(str(collection_id))}/h3"


class _SyncOgcH3Mixin:
    """Synchronous OGC API Features ``/h3`` aggregation mixin."""

    client: SupportsSyncRequest

    def h3(
        self,
        collection_id: FeatureId,
        resolution: int,
        *,
        extra_params: Mapping[str, Any] | None = None,
    ) -> "H3AggregationResult":
        """Aggregate features in *collection_id* into H3 hexagonal cells at *resolution*."""
        validated = validate_h3_resolution(resolution)
        payload = self.client._request_json(
            "GET",
            _ogc_h3_path(collection_id),
            params=build_ogc_h3_params(validated, extra_params=extra_params),
        )
        return H3AggregationResult.from_ogc_response(payload, resolution=validated)

    def query_h3(
        self,
        collection_id: FeatureId,
        resolution: int,
        *,
        extra_params: Mapping[str, Any] | None = None,
    ) -> "H3AggregationResult":
        """Alias for :meth:`h3` matching FeatureServer and cross-SDK naming."""
        return self.h3(collection_id, resolution, extra_params=extra_params)


class _SyncOgcCollectionH3Mixin:
    """Collection-bound synchronous OGC API Features ``/h3`` aggregation mixin."""

    client: SupportsSyncRequest
    collection_id: FeatureId

    def h3(
        self,
        resolution: int,
        *,
        extra_params: Mapping[str, Any] | None = None,
    ) -> "H3AggregationResult":
        """Aggregate features in this collection into H3 hexagonal cells at *resolution*."""
        validated = validate_h3_resolution(resolution)
        payload = self.client._request_json(
            "GET",
            _ogc_h3_path(self.collection_id),
            params=build_ogc_h3_params(validated, extra_params=extra_params),
        )
        return H3AggregationResult.from_ogc_response(payload, resolution=validated)

    def query_h3(
        self,
        resolution: int,
        *,
        extra_params: Mapping[str, Any] | None = None,
    ) -> "H3AggregationResult":
        """Alias for :meth:`h3` matching FeatureServer and cross-SDK naming."""
        return self.h3(resolution, extra_params=extra_params)


class _AsyncOgcH3Mixin:
    """Asynchronous OGC API Features ``/h3`` aggregation mixin."""

    client: SupportsAsyncRequest

    async def h3(
        self,
        collection_id: FeatureId,
        resolution: int,
        *,
        extra_params: Mapping[str, Any] | None = None,
    ) -> "H3AggregationResult":
        """Aggregate features in *collection_id* into H3 hexagonal cells at *resolution*."""
        validated = validate_h3_resolution(resolution)
        payload = await self.client._request_json(
            "GET",
            _ogc_h3_path(collection_id),
            params=build_ogc_h3_params(validated, extra_params=extra_params),
        )
        return H3AggregationResult.from_ogc_response(payload, resolution=validated)

    async def query_h3(
        self,
        collection_id: FeatureId,
        resolution: int,
        *,
        extra_params: Mapping[str, Any] | None = None,
    ) -> "H3AggregationResult":
        """Alias for :meth:`h3` matching FeatureServer and cross-SDK naming."""
        return await self.h3(collection_id, resolution, extra_params=extra_params)


class _AsyncOgcCollectionH3Mixin:
    """Collection-bound asynchronous OGC API Features ``/h3`` aggregation mixin."""

    client: SupportsAsyncRequest
    collection_id: FeatureId

    async def h3(
        self,
        resolution: int,
        *,
        extra_params: Mapping[str, Any] | None = None,
    ) -> "H3AggregationResult":
        """Aggregate features in this collection into H3 hexagonal cells at *resolution*."""
        validated = validate_h3_resolution(resolution)
        payload = await self.client._request_json(
            "GET",
            _ogc_h3_path(self.collection_id),
            params=build_ogc_h3_params(validated, extra_params=extra_params),
        )
        return H3AggregationResult.from_ogc_response(payload, resolution=validated)

    async def query_h3(
        self,
        resolution: int,
        *,
        extra_params: Mapping[str, Any] | None = None,
    ) -> "H3AggregationResult":
        """Alias for :meth:`h3` matching FeatureServer and cross-SDK naming."""
        return await self.h3(resolution, extra_params=extra_params)
