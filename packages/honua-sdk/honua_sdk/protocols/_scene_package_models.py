"""Offline 3D scene-package manifest, validation, and build models."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any

from honua_sdk._masked_printing import print_without_credentials

from ._base import JsonObject
from ._scene_models import HonuaSceneBounds

CURRENT_PACKAGE_SCHEMA_VERSION = "honua.scene-package.v1"


@dataclass(frozen=True)
class HonuaScenePackageLod:
    """Level-of-detail range for an offline scene package."""

    min_zoom: int | None = None
    max_zoom: int | None = None
    max_geometric_error_meters: float | None = None


@dataclass(frozen=True)
class HonuaScenePackageByteBudget:
    """Package byte budget advertised before download."""

    max_package_bytes: int | None = None
    declared_bytes: int | None = None


@dataclass(frozen=True)
class HonuaScenePackageAsset:
    """File or payload entry in an offline 3D scene package."""

    key: str | None = None
    type: str | None = None
    role: str | None = None
    path: str | None = None
    content_type: str | None = None
    bytes: int | None = None
    sha256: str | None = None
    etag: str | None = None
    required: bool = False


@print_without_credentials
@dataclass(frozen=True)
class HonuaScenePackageManifest:
    """Offline 3D scene package manifest shared by server packaging and runtimes."""

    schema_version: str | None = None
    package_id: str | None = None
    scene_id: str | None = None
    display_name: str | None = None
    edition_gate: str | None = None
    server_revision: str | None = None
    created_at_utc: datetime | None = None
    stale_after_utc: datetime | None = None
    offline_use_expires_at_utc: datetime | None = None
    auth_expires_at_utc: datetime | None = None
    extent: HonuaSceneBounds | None = None
    lod: HonuaScenePackageLod | None = None
    byte_budget: HonuaScenePackageByteBudget | None = None
    attribution: tuple[str, ...] = ()
    assets: tuple[HonuaScenePackageAsset, ...] = ()
    raw_manifest: JsonObject = field(default_factory=dict)

    @staticmethod
    def parse_json(data: str | bytes | Mapping[str, Any]) -> HonuaScenePackageManifest:
        """Parse a JSON manifest document (text, bytes, or pre-parsed mapping)."""
        from ._scene_package_parser import parse_scene_package_manifest  # noqa: PLC0415

        return parse_scene_package_manifest(data)

    def validate(
        self,
        utc_now: datetime,
        available_asset_keys: Iterable[str] | None = None,
    ) -> HonuaScenePackageValidationResult:
        """Validate this manifest, optionally marking missing local assets as partial."""
        from ._scene_package_validation import validate_scene_package_manifest  # noqa: PLC0415

        return validate_scene_package_manifest(self, utc_now, available_asset_keys)


class HonuaScenePackageState(StrEnum):
    """Runtime state derived from manifest validation and local asset availability."""

    READY = "ready"
    STALE = "stale"
    EXPIRED = "expired"
    PARTIAL = "partial"
    INVALID = "invalid"


class HonuaScenePackageValidationSeverity(StrEnum):
    """Severity for manifest validation findings."""

    WARNING = "warning"
    ERROR = "error"


class HonuaScenePackageValidationCodes:
    """Well-known validation issue codes for offline scene package manifests."""

    UNSUPPORTED_SCHEMA_VERSION = "unsupported-schema-version"
    MISSING_PACKAGE_ID = "missing-package-id"
    MISSING_SCENE_ID = "missing-scene-id"
    UNSUPPORTED_EDITION_GATE = "unsupported-edition-gate"
    MISSING_SERVER_REVISION = "missing-server-revision"
    MISSING_CREATED_AT = "missing-created-at"
    MISSING_STALE_AFTER = "missing-stale-after"
    MISSING_OFFLINE_USE_EXPIRY = "missing-offline-use-expiry"
    INVALID_EXPIRY_ORDER = "invalid-expiry-order"
    INVALID_EXTENT = "invalid-extent"
    INVALID_LOD = "invalid-lod"
    INVALID_BYTE_BUDGET = "invalid-byte-budget"
    OVER_BYTE_BUDGET = "over-byte-budget"
    MISSING_ASSETS = "missing-assets"
    NULL_ASSET = "null-asset"
    MISSING_REQUIRED_SCENE_METADATA = "missing-required-scene-metadata"
    MISSING_REQUIRED_ASSET = "missing-required-asset"
    DUPLICATE_ASSET_KEY = "duplicate-asset-key"
    UNSUPPORTED_ASSET_TYPE = "unsupported-asset-type"
    INVALID_ASSET_PATH = "invalid-asset-path"
    INVALID_ASSET_BYTES = "invalid-asset-bytes"
    INVALID_ASSET_HASH = "invalid-asset-hash"
    OFFLINE_USE_EXPIRED = "offline-use-expired"
    AUTH_EXPIRED = "auth-expired"
    STALE = "stale"


@dataclass(frozen=True)
class HonuaScenePackageValidationIssue:
    """A single manifest validation finding."""

    code: str
    message: str
    severity: HonuaScenePackageValidationSeverity = HonuaScenePackageValidationSeverity.ERROR
    asset_key: str | None = None


@dataclass(frozen=True)
class HonuaScenePackageValidationResult:
    """Result of validating an offline scene package manifest."""

    state: HonuaScenePackageState
    issues: tuple[HonuaScenePackageValidationIssue, ...] = ()

    @property
    def is_valid(self) -> bool:
        return not any(
            issue.severity == HonuaScenePackageValidationSeverity.ERROR for issue in self.issues
        )

    @property
    def has_warnings(self) -> bool:
        return any(
            issue.severity == HonuaScenePackageValidationSeverity.WARNING for issue in self.issues
        )


@print_without_credentials
@dataclass(frozen=True)
class HonuaTilesetContent:
    """A single 3D Tiles content reference discovered while walking a tileset.

    The ``uri`` is exactly as authored in the tileset document (relative to the
    document that declared it). ``resolved_path`` is that URI resolved against
    the tileset's own package-relative path, which is the key used for offline
    download and packaging. ``is_tileset`` marks references to nested
    ``tileset.json`` documents (external tilesets) so callers can recurse.
    """

    uri: str
    resolved_path: str
    is_tileset: bool = False


@dataclass(frozen=True)
class HonuaScenePackageBuildAsset:
    """A downloaded asset (tileset, tile content, or metadata) plus its bytes.

    Pairs the manifest :class:`HonuaScenePackageAsset` entry (key, type, path,
    size, SHA-256) with the raw ``content`` so callers can write the bundle to
    disk, a zip, or any offline store.
    """

    asset: HonuaScenePackageAsset
    content: bytes


@dataclass(frozen=True)
class HonuaScenePackageBuildResult:
    """Result of bundling a scene's tileset + tiles into an offline package.

    Combines a generated :class:`HonuaScenePackageManifest` with the downloaded
    asset bytes. The manifest validates (via
    :meth:`HonuaScenePackageManifest.validate`) against the
    ``honua.scene-package.v1`` schema so the produced bundle round-trips through
    the same reader used by offline runtimes.
    """

    manifest: HonuaScenePackageManifest
    assets: tuple[HonuaScenePackageBuildAsset, ...]

    @property
    def total_bytes(self) -> int:
        return sum(len(item.content) for item in self.assets)

    def asset_for(self, key: str) -> HonuaScenePackageBuildAsset | None:
        lowered = key.strip().lower()
        for item in self.assets:
            if item.asset.key and item.asset.key.lower() == lowered:
                return item
        return None
