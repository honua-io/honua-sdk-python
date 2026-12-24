"""Core 3D scene metadata, resolution, and elevation data models."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime

from honua_sdk._masked_printing import print_without_credentials
from honua_sdk.errors import HonuaError

from . import _scene_contracts as _sc
from ._base import JsonObject
from ._scene_contracts import HonuaSceneAccessSessionAffordance


class HonuaSceneCapabilities:
    """Well-known scene capability identifiers advertised by scene metadata."""

    THREE_D_TILES = "3d-tiles"
    TERRAIN = "terrain"
    ELEVATION_PROFILE = "elevation-profile"
    I3S = "i3s"
    COPC = "copc"


class HonuaSceneAccessModes:
    """Well-known access modes for scene render endpoints."""

    PUBLIC = "public"
    SIGNED_URL = "signed-url"
    PROXY = "proxy"
    HEADERS = "headers"

    _SUPPORTED = frozenset({PUBLIC, SIGNED_URL, PROXY, HEADERS})

    @classmethod
    def is_supported(cls, mode: str | None) -> bool:
        return mode is not None and mode.lower() in cls._SUPPORTED


class HonuaScenePackageAssetTypes:
    """Cacheable asset types for offline 3D scene packages."""

    SCENE_METADATA = "scene-metadata"
    THREE_D_TILESET = "3d-tileset"
    THREE_D_TILE_CONTENT = "3d-tile-content"
    TERRAIN_TILE = "terrain-tile"
    TEXTURE = "texture"
    ELEVATION_PROFILE = "elevation-profile"
    LICENSE_ATTRIBUTION = "license-attribution"

    _SUPPORTED = frozenset(
        {
            SCENE_METADATA,
            THREE_D_TILESET,
            THREE_D_TILE_CONTENT,
            TERRAIN_TILE,
            TEXTURE,
            ELEVATION_PROFILE,
            LICENSE_ATTRIBUTION,
        }
    )

    @classmethod
    def is_supported(cls, asset_type: str | None) -> bool:
        return asset_type is not None and asset_type.lower() in cls._SUPPORTED


class HonuaScenePackageEditionGates:
    """Edition gates advertised by offline scene packages."""

    COMMUNITY = "community"
    PRO = "pro"
    ENTERPRISE = "enterprise"

    _SUPPORTED = frozenset({COMMUNITY, PRO, ENTERPRISE})

    @classmethod
    def is_supported(cls, edition_gate: str | None) -> bool:
        return edition_gate is not None and edition_gate.lower() in cls._SUPPORTED


class HonuaSceneError(HonuaError):
    """Raised when a scene request fails or a scene response is malformed."""


class HonuaScenePackageError(HonuaError):
    """Raised when an offline scene-package manifest cannot be parsed."""


@dataclass(frozen=True)
class HonuaSceneAuthRequirements:
    """Authentication requirements for a scene or endpoint."""

    requires_authentication: bool = False
    schemes: tuple[str, ...] = ()
    policy: str | None = None

    @classmethod
    def none(cls) -> HonuaSceneAuthRequirements:
        return cls()


@dataclass(frozen=True)
class HonuaSceneCoordinate:
    """WGS84 scene coordinate used for suggested camera centers."""

    latitude: float
    longitude: float
    height: float | None = None


@dataclass(frozen=True)
class HonuaSceneBounds:
    """Spatial extent of a scene in WGS84 degrees, optionally with a height range."""

    min_longitude: float
    min_latitude: float
    max_longitude: float
    max_latitude: float
    min_height: float | None = None
    max_height: float | None = None


@dataclass(frozen=True)
class HonuaSceneAccessCachePolicy:
    """Cache policy advertised for a resolved scene access envelope."""

    public: bool | None = None
    max_age_seconds: int | None = None
    stale_while_revalidate_seconds: int | None = None
    no_store: bool = False


@dataclass(frozen=True)
class HonuaSceneAccessEnvelope:
    """Renderer-safe access metadata for resolved scene URLs."""

    mode: str
    refresh_after: datetime | None = None
    expires_at: datetime | None = None
    cors_mode: str | None = None
    cache: HonuaSceneAccessCachePolicy = field(default_factory=HonuaSceneAccessCachePolicy)
    custom_headers_allowed: bool = False
    revocation_key: str | None = None

    @property
    def is_supported_mode(self) -> bool:
        return HonuaSceneAccessModes.is_supported(self.mode)

    @property
    def is_browser_safe(self) -> bool:
        return self.mode.lower() in (
            HonuaSceneAccessModes.PUBLIC,
            HonuaSceneAccessModes.SIGNED_URL,
            HonuaSceneAccessModes.PROXY,
        )

    def is_expired(self, utc_now: datetime) -> bool:
        return self.expires_at is not None and utc_now >= self.expires_at

    def should_refresh(self, utc_now: datetime) -> bool:
        return self.refresh_after is not None and utc_now >= self.refresh_after


@print_without_credentials
@dataclass(frozen=True)
class HonuaSceneEndpoint:
    """URL and format metadata for a scene resource such as a 3D Tiles root or terrain provider."""

    kind: str
    url: str
    media_type: str | None = None
    format: str | None = None
    requires_authentication: bool = False
    headers: Mapping[str, str] = field(default_factory=dict)
    access: HonuaSceneAccessEnvelope | None = None
    endpoint_format: str | None = None
    access_session: HonuaSceneAccessSessionAffordance | None = None


@print_without_credentials
@dataclass(frozen=True)
class HonuaSceneLink:
    """Related link advertised by scene metadata."""

    rel: str
    href: str
    type: str | None = None
    title: str | None = None


@print_without_credentials
@dataclass(frozen=True)
class HonuaSceneSummary:
    """Summary metadata for a scene in a catalog list response."""

    id: str
    name: str
    description: str | None = None
    bounds: HonuaSceneBounds | None = None
    capabilities: tuple[str, ...] = ()
    attribution: tuple[str, ...] = ()
    auth: HonuaSceneAuthRequirements = field(default_factory=HonuaSceneAuthRequirements.none)
    updated_at: datetime | None = None
    raw_response: JsonObject = field(default_factory=dict)
    serving_format: str | None = None
    content_kind: str | None = None


@print_without_credentials
@dataclass(frozen=True)
class HonuaSceneMetadata:
    """Detailed metadata for a single scene."""

    id: str
    name: str
    description: str | None = None
    tileset: HonuaSceneEndpoint | None = None
    terrain: HonuaSceneEndpoint | None = None
    center: HonuaSceneCoordinate | None = None
    bounds: HonuaSceneBounds | None = None
    capabilities: tuple[str, ...] = ()
    attribution: tuple[str, ...] = ()
    auth: HonuaSceneAuthRequirements = field(default_factory=HonuaSceneAuthRequirements.none)
    links: tuple[HonuaSceneLink, ...] = ()
    updated_at: datetime | None = None
    raw_response: JsonObject = field(default_factory=dict)
    serving_format: str | None = None
    content_kind: str | None = None


@print_without_credentials
@dataclass(frozen=True)
class HonuaSceneResolution:
    """Render-ready scene URLs resolved by the server for a specific client request."""

    scene_id: str
    tileset_url: str | None = None
    terrain_url: str | None = None
    endpoints: tuple[HonuaSceneEndpoint, ...] = ()
    capabilities: tuple[str, ...] = ()
    auth: HonuaSceneAuthRequirements = field(default_factory=HonuaSceneAuthRequirements.none)
    expires_at: datetime | None = None
    access: HonuaSceneAccessEnvelope | None = None
    raw_response: JsonObject = field(default_factory=dict)
    serving_format: str | None = None
    content_kind: str | None = None

    def select_endpoint(
        self,
        *,
        kind: str | None = None,
        endpoint_format: str | None = None,
    ) -> HonuaSceneEndpoint | None:
        return _sc._select_resolution_endpoint(self.endpoints, kind=kind, endpoint_format=endpoint_format)


@print_without_credentials
@dataclass(frozen=True)
class ElevationSourceMetadata:
    """Source metadata returned with an elevation value or profile response."""

    raster_ids: tuple[int, ...] = ()
    raster_count: int = 0
    source_srid: int | None = None
    source_crs: str | None = None
    pixel_type: str | None = None
    no_data_value: float | None = None
    vertical_unit: str | None = None
    vertical_datum: str | None = None
    vertical_unit_assumption: str | None = None
    band: int = 1
    raw_response: JsonObject = field(default_factory=dict)


@print_without_credentials
@dataclass(frozen=True)
class ElevationValue:
    """Result of sampling elevation at a single coordinate."""

    dataset_id: str
    layer_id: int
    elevation: float | None
    no_data: bool
    out_of_bounds: bool
    x: float
    y: float
    query_srid: int | None
    mosaic_rule: str
    source: ElevationSourceMetadata
    raw_response: JsonObject = field(default_factory=dict)


@dataclass(frozen=True)
class ElevationProfileSample:
    """A single ordered distance/elevation sample along a profile line."""

    distance_meters: float
    elevation: float | None
    no_data: bool


@print_without_credentials
@dataclass(frozen=True)
class ElevationProfile:
    """Result of sampling elevation along a line geometry."""

    dataset_id: str
    layer_id: int
    sample_count: int
    line_length_meters: float
    line_srid: int
    mosaic_rule: str
    is_all_no_data: bool
    samples: tuple[ElevationProfileSample, ...]
    source: ElevationSourceMetadata
    raw_response: JsonObject = field(default_factory=dict)
