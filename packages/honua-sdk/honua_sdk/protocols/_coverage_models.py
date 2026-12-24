"""Typed request and response models for OGC API Coverages and WCS 2.0."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, TypeAlias

from honua_sdk._masked_printing import print_without_credentials
from honua_sdk.raster import geotiff_to_xarray, open_geotiff

from ._base import Params

CoverageScalar: TypeAlias = str | int | float
DEFAULT_COVERAGE_MAX_BYTES = 32 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class CoverageAxisSubset:
    """One axis slice (point or interval) for OGC Coverages ``subset`` or WCS ``SUBSET``."""

    axis: str
    low: CoverageScalar
    high: CoverageScalar | None = None


@dataclass(frozen=True, slots=True)
class CoverageScaleSize:
    """Target output pixel dimensions for OGC API Coverages ``scale-size``."""

    width: int
    height: int


@print_without_credentials
@dataclass(frozen=True, slots=True)
class CoverageAxis:
    """Normalized axis entry from an OGC Coverages domain description."""

    name: str
    lower: CoverageScalar | None = None
    upper: CoverageScalar | None = None
    values: tuple[CoverageScalar, ...] = ()
    resolution: float | None = None
    raw: Any = None


@print_without_credentials
@dataclass(frozen=True, slots=True)
class CoverageDomainSet:
    """Normalized spatial/grid domain metadata from an OGC Coverages collection."""

    collection_id: str
    crs: str | None = None
    bbox: tuple[float, ...] | None = None
    axes: tuple[CoverageAxis, ...] = ()
    grid: Mapping[str, Any] | None = None
    raw: Mapping[str, Any] = field(default_factory=dict)


@print_without_credentials
@dataclass(frozen=True, slots=True)
class CoverageRangeField:
    """Normalized band/field description from an OGC Coverages schema or WCS description."""

    name: str
    title: str | None = None
    description: str | None = None
    data_type: str | None = None
    no_data: tuple[CoverageScalar, ...] = ()
    raw: Mapping[str, Any] = field(default_factory=dict)


@print_without_credentials
@dataclass(frozen=True, slots=True)
class CoverageRangeType:
    """Normalized range-type fields from ``GET /ogc/coverages/collections/{id}/schema``."""

    collection_id: str
    fields: tuple[CoverageRangeField, ...] = ()
    raw: Mapping[str, Any] = field(default_factory=dict)


@print_without_credentials
@dataclass(frozen=True, slots=True)
class CoverageRequest:
    """Typed request options for ``OgcCoveragesClient.get_coverage``."""

    bbox: Sequence[float] | None = None
    bbox_crs: str | None = None
    output_crs: str | None = None
    subsets: Sequence[CoverageAxisSubset] = ()
    datetime: str | None = None
    properties: Sequence[str] = ()
    resolution: float | tuple[float, float] | None = None
    scale_factor: float | None = None
    scale_size: CoverageScaleSize | None = None
    response_format: str = "image/tiff"
    max_response_bytes: int | None = None
    allow_full_coverage: bool = False
    extra_params: Params = None


@print_without_credentials
@dataclass(frozen=True, slots=True)
class CoverageResult:
    """Binary coverage payload and metadata returned by OGC Coverages or WCS 2.0."""

    content: bytes
    content_type: str
    content_disposition: str | None = None
    request_url: str | None = None
    status_code: int = 200
    headers: Mapping[str, str] | None = None

    def open_geotiff(self) -> Any:
        """Open the returned GeoTIFF bytes with :func:`honua_sdk.raster.open_geotiff`."""
        return open_geotiff(self.content)

    def to_xarray(self) -> Any:
        """Decode the returned GeoTIFF bytes with :func:`honua_sdk.raster.geotiff_to_xarray`."""
        return geotiff_to_xarray(self.content)


@print_without_credentials
@dataclass(frozen=True, slots=True)
class WcsCapabilitiesRequest:
    """Optional query filters for WCS 2.0.1 ``GetCapabilities``."""

    accept_versions: Sequence[str] = ()
    sections: Sequence[str] = ()
    accept_formats: Sequence[str] = ()
    extra_params: Params = None


@print_without_credentials
@dataclass(frozen=True, slots=True)
class WcsCapabilities:
    """Parsed WCS 2.0.1 ``GetCapabilities`` document."""

    version: str
    title: str | None
    operations: tuple[str, ...]
    coverage_ids: tuple[str, ...]
    formats: tuple[str, ...]
    crs: tuple[str, ...]
    raw_xml: str


@print_without_credentials
@dataclass(frozen=True, slots=True)
class WcsCoverageDescription:
    """Parsed WCS 2.0.1 ``CoverageDescription`` block."""

    coverage_id: str
    crs: str | None
    axis_labels: tuple[str, ...]
    lower_corner: tuple[CoverageScalar, ...]
    upper_corner: tuple[CoverageScalar, ...]
    fields: tuple[CoverageRangeField, ...]
    no_data: tuple[CoverageScalar, ...]
    raw_xml: str


@print_without_credentials
@dataclass(frozen=True, slots=True)
class WcsGetCoverageRequest:
    """Typed request options for WCS 2.0.1 ``GetCoverage``."""

    bbox: Sequence[float] | None = None
    bbox_crs: str | None = None
    subsets: Sequence[CoverageAxisSubset] = ()
    subsetting_crs: str | None = None
    output_crs: str | None = None
    range_subset: Sequence[str] = ()
    scale_size: Mapping[str, int] | None = None
    scale_factor: float | None = None
    scale_axes: Mapping[str, float] | None = None
    scale_extent: Sequence[CoverageAxisSubset] = ()
    interpolation: str | None = None
    datetime: str | None = None
    response_format: str = "image/tiff"
    max_response_bytes: int | None = None
    allow_full_coverage: bool = False
    extra_params: Params = None
