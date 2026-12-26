"""Canonical query-input and query-result model dataclasses."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Generic, TypeVar, cast

from honua_sdk._arguments import field_names, whole_numbers
from honua_sdk._masked_printing import print_without_credentials
from honua_sdk.errors import HonuaInvalidArgumentError

from ._helpers import _first_present, _mapping_value, _optional_int, _optional_str
from ._protocols import (
    Capability,
    Protocol,
    normalize_capability,
    normalize_protocol,
)

if TYPE_CHECKING:
    import geopandas as gpd

    from ._features import FeatureQueryResult

T = TypeVar("T")


@dataclass(frozen=True)
class Pagination:
    """Pagination options shared by queryable source protocols.

    Attributes:
        limit: Maximum features to return across all pages.
        page_size: Per-request page size for paginated protocols.
        offset: Starting offset for the first page (when supported).
    """

    limit: int | None = None
    page_size: int | None = None
    offset: int | None = None

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "Pagination":
        return cls(
            limit=_optional_int(payload.get("limit")),
            page_size=_optional_int(_first_present(payload, "pageSize", "page_size")),
            offset=_optional_int(payload.get("offset")),
        )


def _feature_ids(ids: Any) -> tuple[int, ...] | None:
    """Return the ids to select, or ``None`` for no id filter. An unreadable selection raises."""
    if ids is None:
        return None
    return whole_numbers("ids", ids)


@print_without_credentials
@dataclass(frozen=True)
class Query:
    """Cross-SDK query model with Pythonic field names.

    Filter routing
    --------------

    Pick exactly one of three forms, matched to the target protocol:

    * ``where`` — SQL-style ``WHERE`` clause for SQL protocols
      (GeoServices FeatureServer, OData). On OGC Features this raises
      :class:`ValueError` at routing time, because silently forwarding SQL
      syntax to a CQL endpoint is a footgun that masks bugs.
    * ``cql_filter`` — CQL2-text filter for OGC Features. STAC collection
      items accept no filter, and CQL2-text is not valid for FeatureServer /
      OData, so there the query is refused.
    * ``where_as_cql=True`` — escape hatch for protocol-agnostic callers
      that have already verified the ``where`` string is valid CQL2-text.
      With the flag set, ``where`` is forwarded to the CQL ``filter``
      field on OGC Features without raising. The flag is a no-op on SQL-style
      protocols (``where`` still routes to SQL ``where``).

    When both ``where`` and ``cql_filter`` are set on a CQL-based
    protocol, ``cql_filter`` wins.

    Attributes:
        where: SQL-style filter for FeatureServer/OData endpoints.
        cql_filter: CQL2-text filter for OGC Features.
        where_as_cql: When True, forwards ``where`` to CQL endpoints without raising.
        spatial_filter: Free-form spatial-filter mapping (geometry, relation, SR).
        bbox: ``(minx, miny, maxx, maxy)`` spatial filter; comma-string also accepted.
        fields: Field selector; ``["*"]`` or ``"*"`` selects all.
        ids: Feature/object IDs to filter by. Any iterable of whole numbers, one
            number, or comma-separated text. Stored as a tuple. An empty iterable
            matches no rows, and a value that names no ID raises :class:`ValueError`.
        order_by: Sort specification forwarded to the protocol.
        pagination: :class:`Pagination` options (``limit``, ``page_size``, ...).
        aggregation: Protocol-neutral aggregation request mapping.
        include_geometry: Whether to include geometry in the response.
        crs: Output coordinate reference system (EPSG code or WKID). An OData source accepts
            only the one that its Layer is stored in.
        extra_params: Free-form per-protocol query parameter overrides.

    Running a query raises
    :class:`~honua_sdk.errors.HonuaCapabilityNotSupportedError` when the
    source's protocol cannot carry one of these options.
    """

    where: str | None = None
    cql_filter: str | None = None
    where_as_cql: bool = False
    spatial_filter: Mapping[str, Any] | None = None
    bbox: str | Sequence[int | float] | None = None
    fields: str | Sequence[str] | None = None
    ids: Sequence[int] | None = None
    order_by: str | Sequence[str] | None = None
    pagination: Pagination = field(default_factory=Pagination)
    aggregation: Mapping[str, Any] | None = None
    include_geometry: bool = True
    crs: int | str | None = None
    extra_params: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        pagination = self.pagination
        if isinstance(pagination, Mapping):
            pagination = Pagination.from_dict(pagination)
        object.__setattr__(self, "pagination", pagination)
        object.__setattr__(self, "ids", _feature_ids(self.ids))
        object.__setattr__(self, "fields", field_names("fields", self.fields))
        object.__setattr__(self, "order_by", field_names("order_by", self.order_by))
        object.__setattr__(self, "spatial_filter", dict(self.spatial_filter) if self.spatial_filter else None)
        object.__setattr__(self, "aggregation", dict(self.aggregation) if self.aggregation else None)
        if not isinstance(self.extra_params, Mapping):
            raise HonuaInvalidArgumentError(
                f"`extra_params` must be a mapping, not {type(self.extra_params).__name__}."
            )
        object.__setattr__(self, "extra_params", dict(self.extra_params))

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "Query":
        pagination = _first_present(payload, "pagination", "page")
        raw_include_geom = _first_present(payload, "includeGeometry", "include_geometry")
        return cls(
            where=_optional_str(payload.get("where")),
            cql_filter=_optional_str(_first_present(payload, "cqlFilter", "cql_filter")),
            where_as_cql=bool(_first_present(payload, "whereAsCql", "where_as_cql") or False),
            spatial_filter=_mapping_value(_first_present(payload, "spatialFilter", "spatial_filter")),
            bbox=_first_present(payload, "bbox", "boundingBox", "bounding_box"),
            fields=payload.get("fields"),
            ids=payload.get("ids"),
            order_by=_first_present(payload, "orderBy", "order_by"),
            pagination=Pagination.from_dict(pagination) if isinstance(pagination, Mapping) else Pagination(),
            aggregation=_mapping_value(payload.get("aggregation")),
            include_geometry=bool(raw_include_geom) if raw_include_geom is not None else True,
            crs=payload.get("crs"),
            extra_params=_mapping_value(_first_present(payload, "extraParams", "extra_params")) or {},
        )

    @property
    def limit(self) -> int | None:
        return self.pagination.limit

    @property
    def page_size(self) -> int | None:
        return self.pagination.page_size

    @property
    def offset(self) -> int | None:
        return self.pagination.offset


@dataclass(frozen=True)
class DegradedReason:
    """Reason a result used a lower-fidelity path for a requested capability.

    ``capability`` and ``protocol`` are normalized to their canonical
    Literal form in ``__post_init__`` via :func:`normalize_capability` /
    :func:`normalize_protocol`, so aliases passed at construction time are
    accepted but stored values always match the strict types.
    """

    capability: Capability | str
    protocol: Protocol | str
    source_id: str | None = None
    reason: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "capability", normalize_capability(self.capability))
        object.__setattr__(self, "protocol", normalize_protocol(self.protocol))


@dataclass(frozen=True, slots=True)
class ReadVerification:
    """Completeness record produced when reading a layer with ``verify=True``."""

    expected: int
    received: int
    duplicates: int
    changed_during_read: bool
    complete: bool


@dataclass(frozen=True)
class Result(Generic[T]):
    """Collected result returned by the canonical Source/Query API.

    Generic over the feature element type ``T`` (defaults to
    :class:`QueryFeature` at call sites). ``raw_legacy`` exposes the
    underlying :class:`FeatureQueryResult` (the protocol-neutral query
    result the canonical facade is built on) for callers that need the
    unprocessed protocol response — e.g. inspecting ``pages_seen`` or the
    original ``query`` envelope. ``raw`` remains a free-form mapping
    reserved for protocol-specific extension fields.

    Attributes:
        features: Tuple of result features (type parameter ``T``).
        exceeded_transfer_limit: True when the server signalled more pages remain.
        total_count: Server-reported total count when available.
        aggregate_rows: Aggregate result rows when an aggregation was requested.
        extent: Result extent mapping (``xmin``/``ymin``/``xmax``/``ymax``).
        fields: Field schema entries returned by the protocol.
        degraded: Reasons this result fell back to a lower-fidelity path.
        protocol: Canonical protocol literal the result was served from.
        source_id: Identifier of the source that produced the result.
        query: The :class:`Query` instance that produced this result.
        raw: Free-form mapping for protocol-specific extension fields.
        raw_legacy: Underlying :class:`FeatureQueryResult` envelope, when available.
    """

    features: tuple[T, ...] = ()
    exceeded_transfer_limit: bool = False
    total_count: int | None = None
    aggregate_rows: tuple[Mapping[str, Any], ...] = ()
    extent: Mapping[str, Any] | None = None
    fields: tuple[Mapping[str, Any], ...] = ()
    degraded: tuple[DegradedReason, ...] = ()
    protocol: str = ""
    source_id: str = ""
    query: Query | None = None
    raw: Mapping[str, Any] = field(default_factory=dict)
    raw_legacy: "FeatureQueryResult | None" = None
    verification: ReadVerification | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "features", tuple(self.features))
        object.__setattr__(self, "aggregate_rows", tuple(dict(row) for row in self.aggregate_rows))
        object.__setattr__(self, "fields", tuple(dict(field) for field in self.fields))
        object.__setattr__(self, "extent", dict(self.extent) if self.extent is not None else None)
        object.__setattr__(self, "degraded", tuple(self.degraded))
        object.__setattr__(self, "raw", dict(self.raw))

    def __repr__(self) -> str:
        return (
            f"Result(features=<{len(self.features)} feature(s)>, "
            f"exceeded_transfer_limit={self.exceeded_transfer_limit!r}, "
            f"total_count={self.total_count!r}, "
            f"aggregate_rows=<{len(self.aggregate_rows)}>, "
            f"fields=<{len(self.fields)}>, "
            f"protocol={self.protocol!r}, source_id={self.source_id!r})"
        )

    def to_geodataframe(self, *, source: str | None = None) -> "gpd.GeoDataFrame":
        """Convert this result's features to a GeoPandas ``GeoDataFrame``.

        Feature attributes become columns and each feature's geometry
        (via its ``__geo_interface__`` bridge) becomes the geometry column. The
        CRS is the one that the response or the local file states. GeoJSON that
        states none gets its default ``EPSG:4326``, or no CRS when the query asked
        for one. The CRS of any other data without one is unknown, so the frame
        has none.

        Pass ``source="arrow"`` (or omit ``source`` when ``raw["arrow_table"]``
        is attached) to convert through the Arrow/GeoArrow fast path in
        :mod:`honua_sdk.geopandas`.

        Requires the optional ``geopandas`` extra
        (``pip install honua-sdk[geopandas]``); raises :class:`ImportError` with
        an install hint when it is absent.
        """
        from honua_sdk.geopandas import arrow_to_geodataframe, result_to_geodataframe

        if source is None:
            if "arrow_table" in self.raw:
                return cast("gpd.GeoDataFrame", arrow_to_geodataframe(self.raw["arrow_table"]))
            return cast("gpd.GeoDataFrame", result_to_geodataframe(self))

        mode = source.strip().lower()
        if mode == "arrow":
            if "arrow_table" not in self.raw:
                raise ValueError(
                    "Result does not carry an Arrow table; call HonuaClient.query_arrow(...) "
                    "or Source.to_geodataframe(..., source='arrow') instead."
                )
            return cast("gpd.GeoDataFrame", arrow_to_geodataframe(self.raw["arrow_table"]))
        if mode in {"features", "geojson", "result"}:
            return cast("gpd.GeoDataFrame", result_to_geodataframe(self))
        raise ValueError(
            f"Unsupported Result.to_geodataframe source {source!r}. "
            "Expected one of: 'arrow', 'features', 'geojson', 'result'."
        )

    def explore(self, *, renderer: str = "auto", **kwargs: Any) -> Any:
        """Render an interactive notebook map preview via ``lonboard`` or ``GeoDataFrame.explore()``."""
        from honua_sdk._notebook import explore_result

        return explore_result(self, renderer=renderer, **kwargs)

    def _repr_html_(self) -> str:
        from honua_sdk._notebook import render_result_html

        return render_result_html(self)
