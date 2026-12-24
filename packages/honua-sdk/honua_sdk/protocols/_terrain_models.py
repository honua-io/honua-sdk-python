"""Data models and errors for Honua Terrain (Terrain-RGB and Quantized-Mesh)."""

from __future__ import annotations

from dataclasses import dataclass

from honua_sdk._masked_printing import print_without_credentials
from honua_sdk.errors import HonuaError

TERRAIN_RGB_OFFSET_METERS = -10000.0
TERRAIN_RGB_SCALE_METERS = 0.1
TERRAIN_RGB_NODATA_SENTINEL = -10000.0
QUANTIZED_MESH_MEDIA_TYPE = "application/vnd.quantized-mesh"
OCT_VERTEX_NORMALS_EXTENSION = "octvertexnormals"
QUANTIZED_MESH_NORMALS_MEDIA_TYPE = f"{QUANTIZED_MESH_MEDIA_TYPE}; extensions={OCT_VERTEX_NORMALS_EXTENSION}"


class HonuaTerrainError(HonuaError):
    """Typed client-boundary validation or response failure for Terrain endpoints."""


@dataclass(frozen=True, slots=True)
class TerrainEncodingMetadata:
    """Terrain-RGB pixel encoding specification."""

    encoding_type: str = "mapbox-terrain-rgb"
    formula: str = "elevationMeters = -10000 + ((R * 256 * 256 + G * 256 + B) * 0.1)"
    units: str = "meters"
    tile_size: int = 256


@dataclass(frozen=True, slots=True)
class TerrainExtentMetadata:
    """Spatial bounding box of the backing raster source."""

    xmin: float
    ymin: float
    xmax: float
    ymax: float
    srid: int | None = None


@dataclass(frozen=True, slots=True)
class TerrainSourceMetadata:
    """Catalog and CRS details for a terrain dataset's source rasters."""

    dataset_id: str
    layer_id: int
    raster_ids: tuple[int, ...] = ()
    raster_count: int = 0
    source_crs: str | None = None
    source_srid: int | None = None
    source_extent: TerrainExtentMetadata | None = None
    pixel_type: str | None = None
    band_count: int | None = None
    vertical_unit: str | None = None
    vertical_datum: str | None = None
    vertical_unit_assumption: str = "Source values are encoded as meters when no vertical unit is declared."


@dataclass(frozen=True, slots=True)
class TerrainNoDataMetadata:
    """NoData sentinel semantics for Terrain-RGB tiles."""

    source_no_data_value: float | None = None
    terrain_rgb_sentinel_meters: float = TERRAIN_RGB_NODATA_SENTINEL
    terrain_rgb_sentinel: tuple[int, int, int] = (0, 0, 0)
    semantics: str = ""


@dataclass(frozen=True, slots=True)
class TerrainCoverageMetadata:
    """Geographic bounds and zoom coverage of a terrain dataset."""

    wgs84_bounds: tuple[float, float, float, float] | None = None
    min_zoom: int = 0
    max_zoom: int = 0
    raster_count: int = 0
    has_coverage: bool = False


@print_without_credentials
@dataclass(frozen=True, slots=True)
class TerrainCapabilityStatus:
    """Availability status of one terrain serving format."""

    capability: str
    format: str
    available: bool
    status: str
    href: str | None = None
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class TerrainCapabilitiesMetadata:
    """Combined availability for Terrain-RGB and Quantized-Mesh formats."""

    terrain_rgb: TerrainCapabilityStatus
    quantized_mesh: TerrainCapabilityStatus


@print_without_credentials
@dataclass(frozen=True, slots=True)
class TerrainLinkMetadata:
    """Cross-format discovery link in terrain manifests."""

    rel: str
    href: str
    media_type: str
    format: str
    title: str


@print_without_credentials
@dataclass(frozen=True, slots=True)
class TerrainMetadata:
    """TileJSON 3.0 manifest returned by ``GET /terrain/{datasetId}/tile.json``."""

    tilejson: str
    scheme: str
    tiles: tuple[str, ...]
    min_zoom: int
    max_zoom: int
    format: str
    encoding: TerrainEncodingMetadata
    source: TerrainSourceMetadata
    no_data: TerrainNoDataMetadata
    coverage: TerrainCoverageMetadata
    capabilities: TerrainCapabilitiesMetadata
    links: tuple[TerrainLinkMetadata, ...]
    supported: bool
    unsupported_reasons: tuple[str, ...] = ()
    name: str | None = None
    description: str | None = None
    attribution: str | None = None
    bounds: tuple[float, float, float, float] | None = None
    center: tuple[float, float, float] | None = None


@dataclass(frozen=True, slots=True)
class QuantizedMeshTileRange:
    """Available geographic TMS tile rectangle for one zoom level."""

    start_x: int
    start_y: int
    end_x: int
    end_y: int


@print_without_credentials
@dataclass(frozen=True, slots=True)
class QuantizedMeshLayerMetadata:
    """Cesium quantized-mesh-1.0 manifest returned by ``GET /terrain/{datasetId}/layer.json``."""

    tilejson: str
    version: str
    format: str
    scheme: str
    crs: str
    min_zoom: int
    max_zoom: int
    tiles: tuple[str, ...]
    extensions: tuple[str, ...]
    available: tuple[tuple[QuantizedMeshTileRange, ...], ...]
    coverage: TerrainCoverageMetadata
    capabilities: TerrainCapabilitiesMetadata
    links: tuple[TerrainLinkMetadata, ...]
    source: TerrainSourceMetadata
    supported: bool
    unsupported_reasons: tuple[str, ...] = ()
    name: str | None = None
    description: str | None = None
    attribution: str | None = None
    bounds: tuple[float, float, float, float] | None = None


@dataclass(frozen=True, slots=True)
class TerrainTileCoord:
    """Tile address ``(z, x, y)`` for Terrain-RGB XYZ or Quantized-Mesh TMS requests."""

    z: int
    x: int
    y: int


@dataclass(frozen=True, slots=True)
class QuantizedMeshTileOptions:
    """Optional extensions and request overrides for ``.terrain`` tile fetches."""

    extensions: tuple[str, ...] = ()
    timeout: float | None = None


@dataclass(frozen=True, slots=True)
class ElevationPointQuery:
    """Point query parameters for ``GET /elevation/{datasetId}/value``."""

    x: float
    y: float
    srid: str | int | None = None
    mosaic_rule: str | None = None


@dataclass(frozen=True, slots=True)
class ElevationProfileQuery:
    """LineString profile query parameters for ``GET /elevation/{datasetId}/profile``."""

    line: str
    sample_count: int | None = None
    interval: float | None = None
    srid: str | int | None = None
    mosaic_rule: str | None = None
