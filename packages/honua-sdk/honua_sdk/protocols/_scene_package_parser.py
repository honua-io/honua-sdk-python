"""Offline 3D scene-package manifest JSON parsing."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

from honua_sdk._json_parse_errors import JSON_PARSE_ERRORS

from ._scene_models import HonuaSceneBounds, HonuaScenePackageError
from ._scene_package_models import (
    HonuaScenePackageAsset,
    HonuaScenePackageByteBudget,
    HonuaScenePackageLod,
    HonuaScenePackageManifest,
)
from ._scene_parse_helpers import (
    _get_bool,
    _get_float,
    _get_int,
    _get_str,
    _get_value,
    _parse_attribution,
    _parse_bounds,
    _parse_datetime,
)


def _parse_package_bounds(root: Any) -> HonuaSceneBounds | None:
    extent = _get_value(root, "extent")
    if isinstance(extent, Mapping):
        return _parse_bounds({"bounds": extent})
    return None


def _parse_manifest_document(data: str | bytes | Mapping[str, Any]) -> Mapping[str, Any]:
    if isinstance(data, Mapping):
        document: Any = data
    else:
        try:
            text = data.decode("utf-8") if isinstance(data, bytes) else data
        except UnicodeDecodeError as exc:
            raise HonuaScenePackageError("Offline scene package manifest was not valid UTF-8.") from exc
        if not text or not text.strip():
            raise HonuaScenePackageError("Offline scene package manifest JSON is required.")
        try:
            document = json.loads(text)
        except (*JSON_PARSE_ERRORS, RecursionError) as exc:
            raise HonuaScenePackageError("Offline scene package manifest JSON was malformed.") from exc
    if not isinstance(document, Mapping):
        raise HonuaScenePackageError("Offline scene package manifest JSON did not contain an object.")
    return document


def _parse_manifest_lod(document: Mapping[str, Any]) -> HonuaScenePackageLod | None:
    lod_raw = _get_value(document, "lod")
    if not isinstance(lod_raw, Mapping):
        return None
    return HonuaScenePackageLod(
        min_zoom=_get_int(lod_raw, "minZoom"),
        max_zoom=_get_int(lod_raw, "maxZoom"),
        max_geometric_error_meters=_get_float(lod_raw, "maxGeometricErrorMeters"),
    )


def _parse_manifest_byte_budget(document: Mapping[str, Any]) -> HonuaScenePackageByteBudget | None:
    budget_raw = _get_value(document, "byteBudget")
    if not isinstance(budget_raw, Mapping):
        return None
    return HonuaScenePackageByteBudget(
        max_package_bytes=_get_int(budget_raw, "maxPackageBytes"),
        declared_bytes=_get_int(budget_raw, "declaredBytes"),
    )


def _parse_manifest_assets(document: Mapping[str, Any]) -> tuple[HonuaScenePackageAsset, ...]:
    assets_raw = _get_value(document, "assets")
    if not isinstance(assets_raw, Sequence) or isinstance(assets_raw, (str, bytes)):
        return ()
    assets: list[HonuaScenePackageAsset] = []
    for asset in assets_raw:
        if not isinstance(asset, Mapping):
            continue
        assets.append(
            HonuaScenePackageAsset(
                key=_get_str(asset, "key"),
                type=_get_str(asset, "type"),
                role=_get_str(asset, "role"),
                path=_get_str(asset, "path"),
                content_type=_get_str(asset, "contentType"),
                bytes=_get_int(asset, "bytes"),
                sha256=_get_str(asset, "sha256"),
                etag=_get_str(asset, "etag", "eTag"),
                required=_get_bool(asset, "required") or False,
            )
        )
    return tuple(assets)


def parse_scene_package_manifest(
    data: str | bytes | Mapping[str, Any],
) -> HonuaScenePackageManifest:
    """Parse a UTF-8 JSON manifest document into the typed model."""
    document = _parse_manifest_document(data)
    return HonuaScenePackageManifest(
        schema_version=_get_str(document, "schemaVersion"),
        package_id=_get_str(document, "packageId"),
        scene_id=_get_str(document, "sceneId"),
        display_name=_get_str(document, "displayName"),
        edition_gate=_get_str(document, "editionGate"),
        server_revision=_get_str(document, "serverRevision"),
        created_at_utc=_parse_datetime(document, "createdAtUtc"),
        stale_after_utc=_parse_datetime(document, "staleAfterUtc"),
        offline_use_expires_at_utc=_parse_datetime(document, "offlineUseExpiresAtUtc"),
        auth_expires_at_utc=_parse_datetime(document, "authExpiresAtUtc"),
        extent=_parse_package_bounds(document),
        lod=_parse_manifest_lod(document),
        byte_budget=_parse_manifest_byte_budget(document),
        attribution=_parse_attribution(document),
        assets=_parse_manifest_assets(document),
        raw_manifest=dict(document),
    )
