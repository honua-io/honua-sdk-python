"""Feature-shaped model dataclasses (GeoServices and protocol-neutral)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from honua_sdk._masked_printing import print_without_credentials

from ._edits import _object_id_field
from ._geometry import geometry_to_geo_interface, geometry_to_shapely
from ._helpers import _optional_str
from ._protocols import QueryProtocol

if TYPE_CHECKING:  # pragma: no cover - typing only
    from shapely.geometry.base import BaseGeometry

    from ._query import DegradedReason

# Sentinel distinguishing "not yet computed" from a cached ``None`` geometry.
_UNSET: Any = object()
_MAX_REPR_KEYS = 5


def _bounded_keys(mapping: Mapping[str, Any]) -> str:
    keys = tuple(mapping.keys())
    shown = ", ".join(repr(key) for key in keys[:_MAX_REPR_KEYS])
    extra = len(keys) - _MAX_REPR_KEYS
    return f"{{{shown}, ... +{extra} more}}" if extra > 0 else f"{{{shown}}}"


@dataclass(frozen=True)
class Feature:
    """FeatureServer feature with attributes and optional geometry.

    Returned by GeoServices FeatureServer endpoints (``FeatureServerClient``
    and its async sibling) via :meth:`FeatureSet.features`. Uses the
    GeoServices ``attributes``/``geometry`` shape verbatim. For the
    protocol-neutral feature shape used by :meth:`Source.query`, see
    :class:`QueryFeature` instead. ``spatial_reference`` is the one that the
    response states for its coordinates.
    """

    attributes: Mapping[str, Any]
    geometry: Mapping[str, Any] | None = None
    raw: Mapping[str, Any] = field(default_factory=dict)
    object_id_field: str | None = None
    has_z: bool = False
    has_m: bool = False
    spatial_reference: Mapping[str, Any] | None = None

    @classmethod
    def from_dict(
        cls, payload: Mapping[str, Any], *, object_id_field: str | None = None,
    ) -> "Feature":
        attributes = payload.get("attributes")
        geometry = payload.get("geometry")
        return cls(
            attributes=dict(attributes) if isinstance(attributes, Mapping) else {},
            geometry=dict(geometry) if isinstance(geometry, Mapping) else None,
            raw=dict(payload),
            object_id_field=object_id_field,
        )

    @property
    def object_id(self) -> int | None:
        key = _object_id_field(self.attributes, self.object_id_field or "OBJECTID")
        value = self.attributes.get(key) if key is not None else None
        return int(value) if value is not None else None

    def __repr__(self) -> str:
        return f"Feature(attributes={_bounded_keys(self.attributes)}, has_geometry={self.geometry is not None!r})"

    @property
    def __geo_interface__(self) -> dict[str, Any] | None:
        """GeoJSON-mapping view of this feature's geometry (``None`` if absent).

        Implements the de-facto ``__geo_interface__`` protocol so the feature
        plugs directly into Shapely (``shapely.geometry.shape(feature)``) and
        the wider Python geospatial ecosystem. Handles both the GeoServices JSON
        (FeatureServer) and GeoJSON (OGC/STAC) geometry encodings.
        """
        return geometry_to_geo_interface(
            self.geometry,
            default_has_z=self.has_z,
            default_has_m=self.has_m,
        )

    def to_shapely(self) -> "BaseGeometry | None":
        """Return this feature's geometry as a Shapely geometry.

        The typed analogue of the scripting API ``feature.SHAPE`` / the web GIS Python API
        geometry object: a GP tool gets Shapely geometry directly from the
        feature without dropping to ``result.raw``. Returns ``None`` when the
        feature has no geometry. Raises :class:`ImportError` with an install
        hint when the optional ``shapely`` dependency is absent.
        """
        return geometry_to_shapely(
            self.geometry,
            default_has_z=self.has_z,
            default_has_m=self.has_m,
        )

    @property
    def geometry_shape(self) -> "BaseGeometry | None":
        """Cached Shapely geometry for this feature (see :meth:`to_shapely`)."""
        cached = self.__dict__.get("_geometry_shape", _UNSET)
        if cached is _UNSET:
            cached = self.to_shapely()
            object.__setattr__(self, "_geometry_shape", cached)
        return cached


@dataclass(frozen=True)
class FeatureSet:
    """Typed FeatureServer query response."""

    features: tuple[Feature, ...]
    fields: tuple[Mapping[str, Any], ...] = ()
    geometry_type: str | None = None
    spatial_reference: Mapping[str, Any] | None = None
    exceeded_transfer_limit: bool = False
    raw: Mapping[str, Any] = field(default_factory=dict)
    has_z: bool = False
    has_m: bool = False

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "FeatureSet":
        raw_features = payload.get("features")
        raw_fields = payload.get("fields")
        spatial_reference = payload.get("spatialReference")
        has_z = bool(payload.get("hasZ", False))
        has_m = bool(payload.get("hasM", False))
        object_id_field = _optional_str(payload.get("objectIdFieldName"))
        reference = dict(spatial_reference) if isinstance(spatial_reference, Mapping) else None
        return cls(
            features=tuple(
                replace(
                    Feature.from_dict(feature, object_id_field=object_id_field),
                    has_z=has_z,
                    has_m=has_m,
                    spatial_reference=reference,
                )
                for feature in raw_features or []
                if isinstance(feature, Mapping)
            ),
            fields=tuple(dict(field) for field in raw_fields or [] if isinstance(field, Mapping)),
            geometry_type=_optional_str(payload.get("geometryType")),
            spatial_reference=reference,
            exceeded_transfer_limit=bool(payload.get("exceededTransferLimit", False)),
            raw=dict(payload),
            has_z=has_z,
            has_m=has_m,
        )


@print_without_credentials
@dataclass(frozen=True)
class FeatureQuery:
    """Protocol-neutral feature query request.

    Attributes:
        source: Source identifier (service id / collection id / entity set).
        protocol: Canonical query protocol literal.
        layer_id: FeatureServer / OData layer index when required.
        where: SQL-style ``WHERE`` clause (FeatureServer / OData).
        filter: CQL2-text filter (OGC Features).
        bbox: ``(minx, miny, maxx, maxy)`` envelope spatial filter.
        spatial_filter: Free-form spatial-filter mapping (arbitrary geometry +
            relationship + SR + optional distance) translated to GeoServices
            ``geometry``/``geometryType``/``spatialRel``/``inSR`` params on the
            FeatureServer path. See :mod:`honua_sdk._geoservices_query`.
        fields: Attribute selection.
        return_geometry: Whether to include geometry in the response.
        out_statistics: Statistic definitions. FeatureServer computes them
            (``outStatistics``). Over OGC API Features and OData the SDK
            computes them from every matching row.
        group_by: Group-by fields for statistics.
        return_distinct_values: Request distinct rows (``returnDistinctValues``).
        return_count_only: Request only the matching count (``returnCountOnly``).
        page_size: Per-request page size for paginated protocols.
        limit: Maximum features collected across all pages.
        extra_params: Free-form per-protocol query parameter overrides.
        service_url: Explicit FeatureServer service URL; source remains the logical identity.
    """

    source: str
    protocol: QueryProtocol | str = "feature-server"
    layer_id: int | None = None
    where: str | None = None
    filter: str | None = None
    bbox: str | Sequence[int | float] | None = None
    spatial_filter: Mapping[str, Any] | None = None
    fields: str | Sequence[str] | None = None
    return_geometry: bool = True
    out_statistics: Sequence[Mapping[str, Any]] | None = None
    group_by: str | Sequence[str] | None = None
    return_distinct_values: bool = False
    return_count_only: bool = False
    page_size: int | None = None
    limit: int | None = None
    extra_params: Mapping[str, Any] = field(default_factory=dict)
    service_url: str | None = None


class _GeoServicesAttributes(dict[str, Any]):
    """Keep layer identity metadata out of the feature's wire attributes."""

    object_id_field: str


@dataclass(frozen=True)
class QueryFeature:
    """Protocol-neutral feature returned by the shared query API.

    Returned by :meth:`Source.query`, :meth:`Source.stream`, and the
    underlying :meth:`HonuaClient.query` / :meth:`AsyncHonuaClient.query`
    facade across every protocol (FeatureServer, OGC Features, STAC,
    OData). Uses GeoJSON-shaped ``properties`` + ``geometry``. For the
    raw GeoServices ``attributes``/``geometry`` shape, see :class:`Feature`.

    Attributes:
        id: Stable feature identifier from the underlying protocol.
        properties: GeoJSON-shaped attribute mapping.
        geometry: Optional GeoJSON-shaped geometry mapping.
        protocol: Canonical protocol literal the feature was served from.
        source: Identifier of the source that produced the feature.
        raw: Free-form mapping preserving the underlying protocol payload.
        spatial_reference: Coordinate system of the geometry, as the response or file states it.
            With a ``wkid`` or ``wkt`` the coordinates are x, y. With a ``uri`` they are in the
            axis order that the system defines. ``{"state": "unknown"}`` means that the system is
            not known, and ``None`` that nothing states it.
    """

    id: str | int | None
    properties: Mapping[str, Any]
    geometry: Mapping[str, Any] | None = None
    protocol: str = ""
    source: str = ""
    raw: Mapping[str, Any] = field(default_factory=dict)
    spatial_reference: Mapping[str, Any] | None = None

    def __repr__(self) -> str:
        geometry_type = self.geometry.get("type") if isinstance(self.geometry, Mapping) else None
        if geometry_type is None and isinstance(self.geometry, Mapping):
            geometry_type = "shape"
        return (
            f"QueryFeature(id={self.id!r}, properties={_bounded_keys(self.properties)}, "
            f"geometry={geometry_type!r}, protocol={self.protocol!r}, source={self.source!r})"
        )

    @property
    def __geo_interface__(self) -> dict[str, Any] | None:
        """GeoJSON-mapping view of this feature's geometry (``None`` if absent).

        Implements the de-facto ``__geo_interface__`` protocol so the feature
        plugs directly into Shapely and the wider Python geospatial ecosystem.
        Handles both GeoServices JSON (FeatureServer) and GeoJSON (OGC/STAC) sources.
        """
        return geometry_to_geo_interface(self.geometry)

    def to_shapely(self) -> "BaseGeometry | None":
        """Return this feature's geometry as a Shapely geometry.

        The typed analogue of the scripting API ``feature.SHAPE`` / the web GIS Python API
        geometry object. Returns ``None`` when the feature carries no geometry.
        Raises :class:`ImportError` with an install hint when the optional
        ``shapely`` dependency is absent.
        """
        return geometry_to_shapely(self.geometry)

    @property
    def geometry_shape(self) -> "BaseGeometry | None":
        """Cached Shapely geometry for this feature (see :meth:`to_shapely`)."""
        cached = self.__dict__.get("_geometry_shape", _UNSET)
        if cached is _UNSET:
            cached = self.to_shapely()
            object.__setattr__(self, "_geometry_shape", cached)
        return cached


@dataclass(frozen=True)
class FeatureQueryResult:
    """Collected result returned by the shared query API.

    Pagination signals (``exceeded_transfer_limit``, ``total_count``,
    ``pages_seen``) are populated from the underlying protocol response
    when available:

    * GeoServices FeatureServer surfaces ``exceededTransferLimit`` on each
      page, ``count`` for count queries and ``spatialReference`` when available.
    * OGC Features / STAC surface ``numberMatched`` (total) and
      ``numberReturned``; ``exceeded_transfer_limit`` is derived from a
      ``next`` link being present on the last page walked.
    * OData surfaces ``@odata.count`` (total) and ``@odata.nextLink``
      (drives ``exceeded_transfer_limit``).

    When the protocol does not expose a signal the field defaults to a
    safe value (``False`` / ``None``) — never silently fabricated.

    ``degraded`` says when the SDK computed the answer itself, such as
    statistics over OGC API Features and OData.
    """

    features: tuple[QueryFeature, ...]
    protocol: str
    source: str
    query: FeatureQuery
    exceeded_transfer_limit: bool = False
    total_count: int | None = None
    pages_seen: int = 0
    spatial_reference: Mapping[str, Any] | None = None
    degraded: "tuple[DegradedReason, ...]" = ()
