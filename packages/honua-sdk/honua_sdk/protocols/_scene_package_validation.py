"""Offline 3D scene-package manifest validation."""

from __future__ import annotations

import base64
import binascii
import math
import re
from collections.abc import Iterable
from datetime import datetime

from ._scene_models import (
    HonuaSceneBounds,
    HonuaScenePackageAssetTypes,
    HonuaScenePackageEditionGates,
)
from ._scene_package_models import (
    CURRENT_PACKAGE_SCHEMA_VERSION,
    HonuaScenePackageAsset,
    HonuaScenePackageLod,
    HonuaScenePackageManifest,
    HonuaScenePackageState,
    HonuaScenePackageValidationCodes,
    HonuaScenePackageValidationIssue,
    HonuaScenePackageValidationResult,
    HonuaScenePackageValidationSeverity,
)

_HEX64 = re.compile(r"^[0-9a-fA-F]{64}$")
_SHA256_BYTES = 32
_MAX_LON = 180
_MAX_LAT = 90
_C = HonuaScenePackageValidationCodes


def _is_valid_sha256(sha256: str | None) -> bool:
    if not sha256 or not sha256.strip():
        return False
    value = sha256.strip()
    if _HEX64.match(value):
        return True
    try:
        decoded = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        return False
    return len(decoded) == _SHA256_BYTES


_DRIVE_PREFIX_RE = re.compile(r"^[A-Za-z]:")


def _is_safe_relative_path(path: str | None) -> bool:
    if not path or not path.strip():
        return False
    if "\x00" in path or "\\" in path or path.startswith("/") or _DRIVE_PREFIX_RE.match(path):
        return False
    if "://" in path:
        return False
    segments = [segment for segment in path.split("/") if segment]
    return all(segment not in (".", "..") for segment in segments)


class _IssueSink:
    """Mutable accumulator for validation issues, mirroring the .NET helper set."""

    def __init__(self) -> None:
        self.issues: list[HonuaScenePackageValidationIssue] = []

    def error(self, code: str, message: str, asset_key: str | None = None) -> None:
        self.issues.append(
            HonuaScenePackageValidationIssue(
                code=code,
                message=message,
                severity=HonuaScenePackageValidationSeverity.ERROR,
                asset_key=asset_key,
            )
        )

    def warning(self, code: str, message: str) -> None:
        self.issues.append(
            HonuaScenePackageValidationIssue(
                code=code,
                message=message,
                severity=HonuaScenePackageValidationSeverity.WARNING,
            )
        )


def _validate_identity(manifest: HonuaScenePackageManifest, sink: _IssueSink) -> bool:
    invalid = False
    if manifest.schema_version != CURRENT_PACKAGE_SCHEMA_VERSION:
        sink.error(
            _C.UNSUPPORTED_SCHEMA_VERSION,
            f"Unsupported scene package schema version '{manifest.schema_version or '<missing>'}'.",
        )
        invalid = True
    for value, code, message in (
        (manifest.package_id, _C.MISSING_PACKAGE_ID, "Scene package manifest is missing packageId."),
        (manifest.scene_id, _C.MISSING_SCENE_ID, "Scene package manifest is missing sceneId."),
        (manifest.server_revision, _C.MISSING_SERVER_REVISION, "Scene package manifest is missing serverRevision."),
    ):
        if not (value and value.strip()):
            sink.error(code, message)
            invalid = True
    if not HonuaScenePackageEditionGates.is_supported(manifest.edition_gate):
        sink.error(
            _C.UNSUPPORTED_EDITION_GATE,
            f"Unsupported scene package edition gate '{manifest.edition_gate or '<missing>'}'.",
        )
        invalid = True
    return invalid


def _validate_dates(
    manifest: HonuaScenePackageManifest, utc_now: datetime, sink: _IssueSink
) -> tuple[bool, bool, bool]:
    """Return ``(invalid, expired, stale)`` for the manifest date fields."""
    invalid = False
    stale_at, expires_at = manifest.stale_after_utc, manifest.offline_use_expires_at_utc
    for value, code, field_name in (
        (manifest.created_at_utc, _C.MISSING_CREATED_AT, "createdAtUtc"),
        (stale_at, _C.MISSING_STALE_AFTER, "staleAfterUtc"),
        (expires_at, _C.MISSING_OFFLINE_USE_EXPIRY, "offlineUseExpiresAtUtc"),
    ):
        if value is None:
            sink.error(code, f"Scene package manifest is missing {field_name}.")
            invalid = True

    if stale_at is not None and expires_at is not None and stale_at > expires_at:
        sink.error(_C.INVALID_EXPIRY_ORDER, "staleAfterUtc must be before or equal to offlineUseExpiresAtUtc.")
        invalid = True

    expired, stale = False, False
    if expires_at is not None and utc_now >= expires_at:
        sink.error(_C.OFFLINE_USE_EXPIRED, "Scene package offline use has expired.")
        expired = True
    elif stale_at is not None and utc_now >= stale_at:
        sink.warning(_C.STALE, "Scene package content is stale.")
        stale = True

    if manifest.auth_expires_at_utc is not None and utc_now >= manifest.auth_expires_at_utc:
        sink.warning(_C.AUTH_EXPIRED, "Scene package download or refresh credentials have expired.")
    return invalid, expired, stale


def is_valid_extent(extent: HonuaSceneBounds) -> bool:
    """Whether a package can state *extent*, which must not cross the antimeridian."""
    heights_invalid = (
        (extent.min_height is not None and not math.isfinite(extent.min_height))
        or (extent.max_height is not None and not math.isfinite(extent.max_height))
        or (extent.min_height is not None and extent.max_height is not None and extent.min_height > extent.max_height)
    )
    return not (
        not (-_MAX_LON <= extent.min_longitude <= _MAX_LON)
        or not (-_MAX_LON <= extent.max_longitude <= _MAX_LON)
        or not (-_MAX_LAT <= extent.min_latitude <= _MAX_LAT)
        or not (-_MAX_LAT <= extent.max_latitude <= _MAX_LAT)
        or extent.min_longitude > extent.max_longitude
        or extent.min_latitude > extent.max_latitude
        or heights_invalid
    )


def _validate_extent(extent: HonuaSceneBounds | None, sink: _IssueSink) -> bool:
    if extent is None:
        sink.error(_C.INVALID_EXTENT, "Scene package manifest is missing extent.")
        return True
    invalid = not is_valid_extent(extent)
    if invalid:
        sink.error(_C.INVALID_EXTENT, "Scene package extent must be a valid WGS84 bounding box.")
    return invalid


def _validate_lod(lod: HonuaScenePackageLod | None, sink: _IssueSink) -> bool:
    if lod is None:
        sink.error(_C.INVALID_LOD, "Scene package manifest is missing lod.")
        return True
    invalid = (
        lod.min_zoom is None
        or lod.max_zoom is None
        or lod.min_zoom < 0
        or lod.max_zoom < 0
        or lod.min_zoom > lod.max_zoom
        or (
            lod.max_geometric_error_meters is not None
            and (not math.isfinite(lod.max_geometric_error_meters) or lod.max_geometric_error_meters < 0)
        )
    )
    if invalid:
        sink.error(
            _C.INVALID_LOD,
            "Scene package lod must define a valid zoom range and non-negative geometric error.",
        )
    return invalid


def _validate_byte_budget(manifest: HonuaScenePackageManifest, sink: _IssueSink) -> bool:
    budget = manifest.byte_budget
    if budget is None:
        sink.error(_C.INVALID_BYTE_BUDGET, "Scene package manifest is missing byteBudget.")
        return True
    if (
        budget.max_package_bytes is None
        or budget.declared_bytes is None
        or budget.max_package_bytes <= 0
        or budget.declared_bytes <= 0
    ):
        sink.error(
            _C.INVALID_BYTE_BUDGET,
            "Scene package byteBudget must define positive maxPackageBytes and declaredBytes.",
        )
        return True

    max_package_bytes = budget.max_package_bytes
    total_asset_bytes = 0
    asset_bytes_overflow = False
    for asset in manifest.assets:
        if not asset.bytes or asset.bytes <= 0:
            continue
        if asset.bytes > max_package_bytes or total_asset_bytes > max_package_bytes - asset.bytes:
            asset_bytes_overflow = True
            break
        total_asset_bytes += asset.bytes

    if budget.declared_bytes > max_package_bytes or asset_bytes_overflow or total_asset_bytes > max_package_bytes:
        sink.error(_C.OVER_BYTE_BUDGET, "Scene package declared or asset bytes exceed maxPackageBytes.")
        return True
    return False


def _validate_single_asset(
    asset: HonuaScenePackageAsset,
    seen: set[str],
    sink: _IssueSink,
) -> bool:
    invalid = False
    if asset.key is None or not asset.key.strip():
        sink.error(_C.MISSING_REQUIRED_ASSET, "Scene package asset is missing key.", asset.key)
        invalid = True
    elif asset.key.lower() in seen:
        sink.error(_C.DUPLICATE_ASSET_KEY, "Scene package asset key is duplicated.", asset.key)
        invalid = True
    else:
        seen.add(asset.key.lower())

    if not HonuaScenePackageAssetTypes.is_supported(asset.type):
        sink.error(
            _C.UNSUPPORTED_ASSET_TYPE,
            f"Unsupported scene package asset type '{asset.type or '<missing>'}'.",
            asset.key,
        )
        invalid = True
    if not _is_safe_relative_path(asset.path):
        sink.error(_C.INVALID_ASSET_PATH, "Scene package asset path must be package-local and relative.", asset.key)
        invalid = True
    if asset.bytes is None or asset.bytes <= 0:
        sink.error(_C.INVALID_ASSET_BYTES, "Scene package asset bytes must be positive.", asset.key)
        invalid = True
    if not _is_valid_sha256(asset.sha256):
        sink.error(
            _C.INVALID_ASSET_HASH,
            "Scene package asset sha256 must be a base16 or base64 SHA-256 digest.",
            asset.key,
        )
        invalid = True
    return invalid


def _validate_assets(
    manifest: HonuaScenePackageManifest,
    available: set[str] | None,
    sink: _IssueSink,
) -> tuple[bool, bool]:
    """Return ``(invalid, partial)`` for the manifest asset entries."""
    if not manifest.assets:
        sink.error(_C.MISSING_ASSETS, "Scene package manifest has no assets.")
        return True, False

    invalid = False
    partial = False
    seen: set[str] = set()
    has_required_scene_metadata = False
    for asset in manifest.assets:
        invalid |= _validate_single_asset(asset, seen, sink)
        if asset.required and (asset.type or "").lower() == HonuaScenePackageAssetTypes.SCENE_METADATA:
            has_required_scene_metadata = True
        if (
            asset.required
            and available is not None
            and asset.key
            and asset.key.strip()
            and asset.key.lower() not in available
        ):
            sink.error(
                _C.MISSING_REQUIRED_ASSET,
                "Required scene package asset is missing from local storage.",
                asset.key,
            )
            partial = True

    if not has_required_scene_metadata:
        sink.error(
            _C.MISSING_REQUIRED_SCENE_METADATA,
            "Scene package manifest must include a required scene-metadata asset.",
        )
        invalid = True

    return invalid, partial


def validate_scene_package_manifest(
    manifest: HonuaScenePackageManifest,
    utc_now: datetime,
    available_asset_keys: Iterable[str] | None = None,
) -> HonuaScenePackageValidationResult:
    """Validate a manifest, mirroring HonuaScenePackageManifestValidator semantics."""
    sink = _IssueSink()
    available = (
        None
        if available_asset_keys is None
        else {key.lower() for key in available_asset_keys if key and key.strip()}
    )

    invalid = _validate_identity(manifest, sink)
    date_invalid, expired, stale = _validate_dates(manifest, utc_now, sink)
    invalid |= date_invalid
    invalid |= _validate_extent(manifest.extent, sink)
    invalid |= _validate_lod(manifest.lod, sink)
    invalid |= _validate_byte_budget(manifest, sink)
    asset_invalid, partial = _validate_assets(manifest, available, sink)
    invalid |= asset_invalid

    if invalid:
        state = HonuaScenePackageState.INVALID
    elif partial:
        state = HonuaScenePackageState.PARTIAL
    elif expired:
        state = HonuaScenePackageState.EXPIRED
    elif stale:
        state = HonuaScenePackageState.STALE
    else:
        state = HonuaScenePackageState.READY

    return HonuaScenePackageValidationResult(state=state, issues=tuple(sink.issues))
