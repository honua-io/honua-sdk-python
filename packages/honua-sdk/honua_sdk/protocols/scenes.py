"""Honua 3D scene metadata, elevation, and offline-package clients.

This module mirrors the .NET ``Honua.Sdk.Scenes`` / ``Honua.Sdk.Abstractions.Scenes``
surface for the Python SDK. It is **data-access focused** -- it discovers scene
metadata, resolves render-ready tileset/terrain endpoint URLs, queries the
server elevation HTTP API, and parses + validates offline scene-package
manifests. It does **not** perform any 3D rendering.

Reach the sync clients via :meth:`HonuaClient.scenes` /
:meth:`HonuaClient.elevation` and the async variants via
:meth:`AsyncHonuaClient.scenes` / :meth:`AsyncHonuaClient.elevation`.

The wire contract (field names, capability identifiers, package asset types,
SHA-256 validation, expiry/auth/stale semantics) matches the .NET reference
implementation so that scene metadata, elevation responses, and offline
package manifests parse identically across SDKs.
"""

# ruff: noqa: E501, PLR0913

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

import httpx

from honua_sdk._http import _encode_path_segment

from . import _scene_dispatch as _sd
from . import _scene_open as _so
from . import _scene_transport as _st
from ._base import (
    BinaryResponse,
    JsonObject,
    Params,
    _AsyncProtocol,
    _params,
    _SyncProtocol,
)
from ._scene_access import AsyncSceneAccessSession, SceneAccessSession
from ._scene_contracts import (
    HonuaSceneAccessSessionAffordance,
    SceneAccessSessionOptions,
    SceneEndpointFetchOptions,
)
from ._scene_models import (
    ElevationProfile,
    ElevationProfileSample,
    ElevationSourceMetadata,
    ElevationValue,
    HonuaSceneAccessCachePolicy,
    HonuaSceneAccessEnvelope,
    HonuaSceneAccessModes,
    HonuaSceneAuthRequirements,
    HonuaSceneBounds,
    HonuaSceneCapabilities,
    HonuaSceneCoordinate,
    HonuaSceneEndpoint,
    HonuaSceneError,
    HonuaSceneLink,
    HonuaSceneMetadata,
    HonuaScenePackageAssetTypes,
    HonuaScenePackageEditionGates,
    HonuaScenePackageError,
    HonuaSceneResolution,
    HonuaSceneSummary,
)
from ._scene_open import AsyncOpenedScene, OpenedScene, OpenSceneOptions
from ._scene_package_models import (
    CURRENT_PACKAGE_SCHEMA_VERSION,
    HonuaScenePackageAsset,
    HonuaScenePackageBuildAsset,
    HonuaScenePackageBuildResult,
    HonuaScenePackageByteBudget,
    HonuaScenePackageLod,
    HonuaScenePackageManifest,
    HonuaScenePackageState,
    HonuaScenePackageValidationCodes,
    HonuaScenePackageValidationIssue,
    HonuaScenePackageValidationResult,
    HonuaScenePackageValidationSeverity,
    HonuaTilesetContent,
)
from ._scene_package_parser import parse_scene_package_manifest
from ._scene_package_validation import validate_scene_package_manifest
from ._scene_parse_helpers import _enumerate_scene_items
from ._scene_parsers import (
    _ensure_capabilities,
    parse_elevation_profile,
    parse_elevation_value,
    parse_scene_metadata,
    parse_scene_resolution,
    parse_scene_summary,
)
from ._scene_tileset import (
    _SCENE_METADATA_KEY,
    _TILESET_KEY,
    _content_type_for_path,
    _initial_tileset_queue,
    _normalize_scene_relative_path,
    _resolve_tileset_relative_path,
    _scene_metadata_bytes,
    _sha256_hex,
    _tile_asset_key,
    _tile_asset_type,
    enumerate_tileset_contents,
)
from ._typed_responses import TilesetDocument

for _reexported in (
    ElevationProfile,
    ElevationProfileSample,
    ElevationSourceMetadata,
    ElevationValue,
    HonuaSceneAccessCachePolicy,
    HonuaSceneAccessEnvelope,
    HonuaSceneAccessModes,
    HonuaSceneAuthRequirements,
    HonuaSceneBounds,
    HonuaSceneCapabilities,
    HonuaSceneCoordinate,
    HonuaSceneEndpoint,
    HonuaSceneError,
    HonuaSceneLink,
    HonuaSceneMetadata,
    HonuaScenePackageAsset,
    HonuaScenePackageAssetTypes,
    HonuaScenePackageBuildAsset,
    HonuaScenePackageBuildResult,
    HonuaScenePackageByteBudget,
    HonuaScenePackageEditionGates,
    HonuaScenePackageError,
    HonuaScenePackageLod,
    HonuaScenePackageManifest,
    HonuaScenePackageState,
    HonuaScenePackageValidationCodes,
    HonuaScenePackageValidationIssue,
    HonuaScenePackageValidationResult,
    HonuaScenePackageValidationSeverity,
    HonuaSceneResolution,
    HonuaSceneSummary,
    HonuaTilesetContent,
    enumerate_tileset_contents,
    parse_elevation_profile,
    parse_elevation_value,
    parse_scene_metadata,
    parse_scene_package_manifest,
    parse_scene_resolution,
    parse_scene_summary,
    validate_scene_package_manifest,
):
    _reexported.__module__ = __name__
del _reexported

__all__ = [
    "CURRENT_PACKAGE_SCHEMA_VERSION",
    "AsyncElevationClient",
    "AsyncSceneClient",
    "ElevationClient",
    "ElevationProfile",
    "ElevationProfileSample",
    "ElevationSourceMetadata",
    "ElevationValue",
    "HonuaSceneAccessCachePolicy",
    "HonuaSceneAccessEnvelope",
    "HonuaSceneAccessModes",
    "HonuaSceneAuthRequirements",
    "HonuaSceneBounds",
    "HonuaSceneCapabilities",
    "HonuaSceneCoordinate",
    "HonuaSceneEndpoint",
    "HonuaSceneError",
    "HonuaSceneLink",
    "HonuaSceneMetadata",
    "HonuaScenePackageAsset",
    "HonuaScenePackageAssetTypes",
    "HonuaScenePackageBuildAsset",
    "HonuaScenePackageBuildResult",
    "HonuaScenePackageByteBudget",
    "HonuaScenePackageEditionGates",
    "HonuaScenePackageError",
    "HonuaScenePackageLod",
    "HonuaScenePackageManifest",
    "HonuaScenePackageState",
    "HonuaScenePackageValidationCodes",
    "HonuaScenePackageValidationIssue",
    "HonuaScenePackageValidationResult",
    "HonuaScenePackageValidationSeverity",
    "HonuaSceneResolution",
    "HonuaSceneSummary",
    "HonuaTilesetContent",
    "SceneClient",
    "enumerate_tileset_contents",
    "parse_elevation_profile",
    "parse_elevation_value",
    "parse_scene_metadata",
    "parse_scene_package_manifest",
    "parse_scene_resolution",
    "parse_scene_summary",
    "validate_scene_package_manifest",
]

_KEEP_PRIVATE_EXPORTS = (
    _resolve_tileset_relative_path,
)


def _scene_list_params(
    capabilities: Sequence[str] | None,
    include_disabled: bool | None,
    response_format: str,
    extra_params: Params,
) -> dict[str, Any]:
    params: dict[str, Any] = {"f": response_format}
    if capabilities:
        params["capabilities"] = ",".join(item for item in capabilities if item)
    if include_disabled is not None:
        params["includeDisabled"] = "true" if include_disabled else "false"
    return _params(params, extra_params)


def _scene_resolve_params(
    required_capabilities: Sequence[str] | None,
    include_terrain: bool,
    response_format: str,
    extra_params: Params,
) -> dict[str, Any]:
    params: dict[str, Any] = {
        "f": response_format,
        "includeTerrain": "true" if include_terrain else "false",
    }
    if required_capabilities:
        params["capabilities"] = ",".join(item for item in required_capabilities if item)
    return _params(params, extra_params)


# Elevation request params


def _elevation_value_params(
    x: float,
    y: float,
    srid: str | int | None,
    mosaic_rule: str | None,
    extra_params: Params,
) -> dict[str, Any]:
    params: dict[str, Any] = {"x": x, "y": y}
    if srid is not None:
        params["srid"] = srid
    if mosaic_rule is not None:
        params["mosaicRule"] = mosaic_rule
    return _params(params, extra_params)


def _elevation_profile_params(
    line: str,
    *,
    sample_count: int | None,
    interval: float | None,
    srid: str | int | None,
    mosaic_rule: str | None,
    extra_params: Params,
) -> dict[str, Any]:
    params: dict[str, Any] = {"line": line}
    if sample_count is not None:
        params["sampleCount"] = sample_count
    if interval is not None:
        params["interval"] = interval
    if srid is not None:
        params["srid"] = srid
    if mosaic_rule is not None:
        params["mosaicRule"] = mosaic_rule
    return _params(params, extra_params)


def _tile_build_asset(content: HonuaTilesetContent, payload: bytes) -> HonuaScenePackageBuildAsset:
    path = urlsplit(content.resolved_path).path or content.resolved_path
    return HonuaScenePackageBuildAsset(
        asset=_build_manifest_asset(
            key=_tile_asset_key(content.resolved_path),
            asset_type=_tile_asset_type(content),
            path=path,
            content=payload,
        ),
        content=payload,
    )


def _build_manifest_asset(
    *,
    key: str,
    asset_type: str,
    path: str,
    content: bytes,
    role: str | None = None,
    required: bool = False,
) -> HonuaScenePackageAsset:
    return HonuaScenePackageAsset(
        key=key,
        type=asset_type,
        role=role,
        path=path,
        content_type=_content_type_for_path(path),
        bytes=len(content),
        sha256=_sha256_hex(content),
        required=required,
    )


def _assemble_scene_package(
    *,
    scene: HonuaSceneMetadata,
    scene_metadata_bytes: bytes,
    tileset_bytes: bytes,
    tile_assets: Sequence[HonuaScenePackageBuildAsset],
    package_id: str,
    edition_gate: str,
    server_revision: str,
    created_at_utc: datetime,
    stale_after_utc: datetime,
    offline_use_expires_at_utc: datetime,
    auth_expires_at_utc: datetime | None,
    max_package_bytes: int | None,
) -> HonuaScenePackageBuildResult:
    metadata_asset = HonuaScenePackageBuildAsset(
        asset=_build_manifest_asset(
            key=_SCENE_METADATA_KEY,
            asset_type=HonuaScenePackageAssetTypes.SCENE_METADATA,
            path="scene.json",
            content=scene_metadata_bytes,
            role="scene-metadata",
            required=True,
        ),
        content=scene_metadata_bytes,
    )
    tileset_asset = HonuaScenePackageBuildAsset(
        asset=_build_manifest_asset(
            key=_TILESET_KEY,
            asset_type=HonuaScenePackageAssetTypes.THREE_D_TILESET,
            path="tileset.json",
            content=tileset_bytes,
            role="primary-tileset",
            required=True,
        ),
        content=tileset_bytes,
    )
    assets: list[HonuaScenePackageBuildAsset] = [metadata_asset, tileset_asset, *tile_assets]

    declared_bytes = sum(len(item.content) for item in assets)
    budget = HonuaScenePackageByteBudget(
        max_package_bytes=max_package_bytes if max_package_bytes is not None else declared_bytes,
        declared_bytes=declared_bytes,
    )
    manifest = HonuaScenePackageManifest(
        schema_version=CURRENT_PACKAGE_SCHEMA_VERSION,
        package_id=package_id,
        scene_id=scene.id,
        display_name=scene.name,
        edition_gate=edition_gate,
        server_revision=server_revision,
        created_at_utc=created_at_utc,
        stale_after_utc=stale_after_utc,
        offline_use_expires_at_utc=offline_use_expires_at_utc,
        auth_expires_at_utc=auth_expires_at_utc,
        extent=scene.bounds,
        lod=HonuaScenePackageLod(min_zoom=0, max_zoom=0),
        byte_budget=budget,
        attribution=scene.attribution,
        assets=tuple(item.asset for item in assets),
    )
    return HonuaScenePackageBuildResult(manifest=manifest, assets=tuple(assets))


_DEFAULT_PACKAGE_TTL_DAYS = 30
_DEFAULT_STALE_FRACTION = 0.5


@dataclass(frozen=True)
class _PackageBuildContext:
    """Resolved, transport-independent inputs for building an offline package."""

    package_id: str
    edition_gate: str
    server_revision: str
    created_at_utc: datetime
    stale_after_utc: datetime
    offline_use_expires_at_utc: datetime
    auth_expires_at_utc: datetime | None
    max_package_bytes: int | None
    max_tilesets: int


def _resolve_package_context(
    scene_id: str,
    *,
    package_id: str | None,
    edition_gate: str,
    server_revision: str | None,
    created_at_utc: datetime | None,
    stale_after_utc: datetime | None,
    offline_use_expires_at_utc: datetime | None,
    auth_expires_at_utc: datetime | None,
    max_package_bytes: int | None,
    max_tilesets: int,
) -> _PackageBuildContext:
    if not HonuaScenePackageEditionGates.is_supported(edition_gate):
        raise ValueError(f"Unsupported scene package edition gate '{edition_gate}'.")
    if max_tilesets <= 0:
        raise ValueError("max_tilesets must be positive.")
    created = created_at_utc or datetime.now(tz=UTC)
    if created.tzinfo is None:
        created = created.replace(tzinfo=UTC)
    expires = offline_use_expires_at_utc or (created + timedelta(days=_DEFAULT_PACKAGE_TTL_DAYS))
    stale = stale_after_utc or (created + (expires - created) * _DEFAULT_STALE_FRACTION)
    return _PackageBuildContext(
        package_id=package_id or f"pkg_{_require_scene_id(scene_id)}_{int(created.timestamp())}",
        edition_gate=edition_gate,
        server_revision=server_revision or created.strftime("%Y%m%d%H%M%S"),
        created_at_utc=created,
        stale_after_utc=stale,
        offline_use_expires_at_utc=expires,
        auth_expires_at_utc=auth_expires_at_utc,
        max_package_bytes=max_package_bytes,
        max_tilesets=max_tilesets,
    )


# Clients

_DEFAULT_SCENE_ROOT = "/api/scenes"
_DEFAULT_TILESET_ROOT = "/scenes"
_DEFAULT_ELEVATION_ROOT = "/elevation"


def _require_scene_id(scene_id: str) -> str:
    if not scene_id or not scene_id.strip():
        raise ValueError("Scene id is required.")
    return scene_id.strip()


def _require_dataset_id(dataset_id: str) -> str:
    if not dataset_id or not dataset_id.strip():
        raise ValueError("Dataset id is required.")
    return dataset_id.strip()


def _tileset_path(scene_id: str) -> str:
    return f"{_DEFAULT_TILESET_ROOT}/{_encode_path_segment(scene_id)}/tileset.json"


def _scene_asset_path(scene_id: str, asset_path: str) -> str:
    cleaned = asset_path.strip()
    if not cleaned:
        raise ValueError("Scene asset path is required.")
    query = ""
    split = urlsplit(cleaned)
    if split.scheme or split.netloc:
        raise ValueError(f"Scene asset path {asset_path!r} must be a relative path.")
    if split.query:
        query = f"?{split.query}"
        cleaned = split.path
    normalized = _normalize_scene_relative_path(cleaned.lstrip("/"), original=asset_path)
    segments = "/".join(_encode_path_segment(segment) for segment in normalized.split("/"))
    return f"{_DEFAULT_TILESET_ROOT}/{_encode_path_segment(scene_id)}/{segments}{query}"


class SceneClient(_SyncProtocol):
    """Synchronous Honua scene metadata discovery + render-endpoint resolution.

    Reach this via :meth:`HonuaClient.scenes`. Use it to list scenes, fetch a
    single scene's metadata (tileset/terrain endpoints, 3D extent incl.
    min/max height, suggested camera center, capabilities), and resolve
    render-ready tileset/terrain URLs. This is a data-access client; it does
    not render 3D content.
    """

    root = _DEFAULT_SCENE_ROOT

    def list_scenes(
        self,
        *,
        capabilities: Sequence[str] | None = None,
        include_disabled: bool | None = None,
        response_format: str = "json",
        extra_params: Params = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> list[HonuaSceneSummary]:
        params = _scene_list_params(capabilities, include_disabled, response_format, extra_params)
        response = self._json("GET", self.root, params=params, timeout=timeout, extra_headers=extra_headers)
        return [parse_scene_summary(item) for item in _enumerate_scene_items(response)]

    def get_scene(
        self,
        scene_id: str,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> HonuaSceneMetadata:
        resolved = _require_scene_id(scene_id)
        path = f"{self.root}/{_encode_path_segment(resolved)}"
        response = self._json("GET", path, params={"f": "json"}, timeout=timeout, extra_headers=extra_headers)
        return parse_scene_metadata(response)

    def resolve_scene(
        self,
        scene_id: str,
        *,
        required_capabilities: Sequence[str] | None = None,
        include_terrain: bool = True,
        response_format: str = "json",
        extra_params: Params = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> HonuaSceneResolution:
        resolved = _require_scene_id(scene_id)
        path = f"{self.root}/{_encode_path_segment(resolved)}/resolve"
        params = _scene_resolve_params(required_capabilities, include_terrain, response_format, extra_params)
        response = self._json("GET", path, params=params, timeout=timeout, extra_headers=extra_headers)
        resolution = parse_scene_resolution(response, resolved)
        _ensure_capabilities(resolution.scene_id, resolution.capabilities, required_capabilities)
        return resolution

    def get_tileset(
        self,
        scene_id: str,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> JsonObject:
        """Fetch a scene's root ``tileset.json`` (3D Tiles) document.

        Returns the parsed JSON document. Use :func:`enumerate_tileset_contents`
        to walk its content references.
        """
        resolved = _require_scene_id(scene_id)
        return self._json(
            "GET", _tileset_path(resolved), timeout=timeout, extra_headers=extra_headers
        )

    def get_tileset_document(
        self,
        scene_id: str,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> TilesetDocument:
        """Fetch a scene's root ``tileset.json`` as a typed :class:`TilesetDocument`."""
        payload = self.get_tileset(scene_id, timeout=timeout, extra_headers=extra_headers)
        return TilesetDocument.from_dict(payload, contents=enumerate_tileset_contents(payload))

    def fetch_tile(
        self,
        scene_id: str,
        asset_path: str,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> BinaryResponse:
        """Fetch a single scene asset (tile content or nested tileset) by path.

        ``asset_path`` is the package-relative path of the asset (e.g.
        ``"tiles/0.b3dm"`` or ``"sub/tileset.json"``), typically a
        :attr:`HonuaTilesetContent.resolved_path` from
        :func:`enumerate_tileset_contents`. Returns the raw bytes plus the
        selected HTTP cache/ETag metadata.
        """
        resolved = _require_scene_id(scene_id)
        return self._binary_response(
            _scene_asset_path(resolved, asset_path), timeout=timeout, extra_headers=extra_headers
        )

    def build_offline_package(
        self,
        scene_id: str,
        *,
        edition_gate: str = HonuaScenePackageEditionGates.COMMUNITY,
        package_id: str | None = None,
        server_revision: str | None = None,
        created_at_utc: datetime | None = None,
        stale_after_utc: datetime | None = None,
        offline_use_expires_at_utc: datetime | None = None,
        auth_expires_at_utc: datetime | None = None,
        max_package_bytes: int | None = None,
        max_tilesets: int = 64,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> HonuaScenePackageBuildResult:
        """Bundle a scene's metadata, tileset, and tiles into an offline package.

        Fetches the scene metadata and root ``tileset.json``, walks the tileset
        (recursing into nested external tilesets up to ``max_tilesets``),
        downloads every referenced tile/content asset, and produces a
        ``honua.scene-package.v1`` :class:`HonuaScenePackageManifest` (with
        per-asset SHA-256 + byte sizes) alongside the downloaded bytes. The
        result validates against :meth:`HonuaScenePackageManifest.validate`.
        """
        resolved = _require_scene_id(scene_id)
        context = _resolve_package_context(
            resolved,
            package_id=package_id,
            edition_gate=edition_gate,
            server_revision=server_revision,
            created_at_utc=created_at_utc,
            stale_after_utc=stale_after_utc,
            offline_use_expires_at_utc=offline_use_expires_at_utc,
            auth_expires_at_utc=auth_expires_at_utc,
            max_package_bytes=max_package_bytes,
            max_tilesets=max_tilesets,
        )

        scene = self.get_scene(resolved, timeout=timeout, extra_headers=extra_headers)
        scene_metadata_bytes = _scene_metadata_bytes(scene)

        tileset_response = self.fetch_tile(
            resolved, "tileset.json", timeout=timeout, extra_headers=extra_headers
        )
        tileset_bytes = tileset_response.content

        tile_assets: list[HonuaScenePackageBuildAsset] = []
        seen_paths: set[str] = set()
        pending = _initial_tileset_queue(tileset_bytes)
        processed_tilesets = 1
        while pending:
            content = pending.pop(0)
            if content.resolved_path in seen_paths:
                continue
            seen_paths.add(content.resolved_path)
            response = self.fetch_tile(
                resolved, content.resolved_path, timeout=timeout, extra_headers=extra_headers
            )
            tile_assets.append(_tile_build_asset(content, response.content))
            if content.is_tileset and processed_tilesets < context.max_tilesets:
                processed_tilesets += 1
                pending.extend(
                    enumerate_tileset_contents(
                        json.loads(response.content.decode("utf-8")),
                        base_path=content.resolved_path,
                    )
                )

        return _assemble_scene_package(
            scene=scene,
            scene_metadata_bytes=scene_metadata_bytes,
            tileset_bytes=tileset_bytes,
            tile_assets=tile_assets,
            package_id=context.package_id,
            edition_gate=context.edition_gate,
            server_revision=context.server_revision,
            created_at_utc=context.created_at_utc,
            stale_after_utc=context.stale_after_utc,
            offline_use_expires_at_utc=context.offline_use_expires_at_utc,
            auth_expires_at_utc=context.auth_expires_at_utc,
            max_package_bytes=context.max_package_bytes,
        )

    def acquire_access_session(self, target: HonuaSceneEndpoint | HonuaSceneResolution | HonuaSceneAccessSessionAffordance, options: SceneAccessSessionOptions | None = None) -> SceneAccessSession:
        return _sd._acquire_sync_session_for_protocol(self, target, {"error_cls": HonuaSceneError, "options": options or SceneAccessSessionOptions()})

    def fetch_endpoint_asset(self, endpoint: HonuaSceneEndpoint, options: SceneEndpointFetchOptions | None = None) -> BinaryResponse:
        return _sd._fetch_scene_endpoint_sync(self, endpoint, {"error_cls": HonuaSceneError, "options": options})

    def fetch_endpoint_json(self, endpoint: HonuaSceneEndpoint, options: SceneEndpointFetchOptions | None = None) -> JsonObject:
        return _st._parse_json_document(self.fetch_endpoint_asset(endpoint, options).content, HonuaSceneError)

    def open_scene(self, scene_id: str, options: OpenSceneOptions | None = None) -> OpenedScene:
        """Resolve *scene_id*, acquire a scoped session when needed, and return an :class:`OpenedScene`."""
        cfg = {"options": options, "endpoint_cls": HonuaSceneEndpoint, "error_cls": HonuaSceneError, "enumerate_contents": enumerate_tileset_contents}
        return _so.open_scene_sync(self, scene_id, cfg)


class ElevationClient(_SyncProtocol):
    """Synchronous Honua elevation HTTP API wrapper.

    Reach this via :meth:`HonuaClient.elevation`. Mirrors the server
    ``/elevation/{datasetId}/value`` and ``/elevation/{datasetId}/profile``
    endpoints, returning typed :class:`ElevationValue` /
    :class:`ElevationProfile` models.
    """

    root = _DEFAULT_ELEVATION_ROOT

    def value(
        self,
        dataset_id: str,
        *,
        x: float,
        y: float,
        srid: str | int | None = None,
        mosaic_rule: str | None = None,
        extra_params: Params = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> ElevationValue:
        resolved = _require_dataset_id(dataset_id)
        path = f"{self.root}/{_encode_path_segment(resolved)}/value"
        params = _elevation_value_params(x, y, srid, mosaic_rule, extra_params)
        response = self._json("GET", path, params=params, timeout=timeout, extra_headers=extra_headers)
        return parse_elevation_value(response)

    def profile(
        self,
        dataset_id: str,
        *,
        line: str,
        sample_count: int | None = None,
        interval: float | None = None,
        srid: str | int | None = None,
        mosaic_rule: str | None = None,
        extra_params: Params = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> ElevationProfile:
        resolved = _require_dataset_id(dataset_id)
        path = f"{self.root}/{_encode_path_segment(resolved)}/profile"
        params = _elevation_profile_params(
            line,
            sample_count=sample_count,
            interval=interval,
            srid=srid,
            mosaic_rule=mosaic_rule,
            extra_params=extra_params,
        )
        response = self._json("GET", path, params=params, timeout=timeout, extra_headers=extra_headers)
        return parse_elevation_profile(response)


class AsyncSceneClient(_AsyncProtocol):
    """Async Honua scene metadata discovery + render-endpoint resolution."""

    root = _DEFAULT_SCENE_ROOT

    async def list_scenes(
        self,
        *,
        capabilities: Sequence[str] | None = None,
        include_disabled: bool | None = None,
        response_format: str = "json",
        extra_params: Params = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> list[HonuaSceneSummary]:
        params = _scene_list_params(capabilities, include_disabled, response_format, extra_params)
        response = await self._json("GET", self.root, params=params, timeout=timeout, extra_headers=extra_headers)
        return [parse_scene_summary(item) for item in _enumerate_scene_items(response)]

    async def get_scene(
        self,
        scene_id: str,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> HonuaSceneMetadata:
        resolved = _require_scene_id(scene_id)
        path = f"{self.root}/{_encode_path_segment(resolved)}"
        response = await self._json("GET", path, params={"f": "json"}, timeout=timeout, extra_headers=extra_headers)
        return parse_scene_metadata(response)

    async def resolve_scene(
        self,
        scene_id: str,
        *,
        required_capabilities: Sequence[str] | None = None,
        include_terrain: bool = True,
        response_format: str = "json",
        extra_params: Params = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> HonuaSceneResolution:
        resolved = _require_scene_id(scene_id)
        path = f"{self.root}/{_encode_path_segment(resolved)}/resolve"
        params = _scene_resolve_params(required_capabilities, include_terrain, response_format, extra_params)
        response = await self._json("GET", path, params=params, timeout=timeout, extra_headers=extra_headers)
        resolution = parse_scene_resolution(response, resolved)
        _ensure_capabilities(resolution.scene_id, resolution.capabilities, required_capabilities)
        return resolution

    async def get_tileset(
        self,
        scene_id: str,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> JsonObject:
        """Fetch a scene's root ``tileset.json`` (3D Tiles) document."""
        resolved = _require_scene_id(scene_id)
        return await self._json(
            "GET", _tileset_path(resolved), timeout=timeout, extra_headers=extra_headers
        )

    async def get_tileset_document(
        self,
        scene_id: str,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> TilesetDocument:
        """Fetch a scene's root ``tileset.json`` as a typed :class:`TilesetDocument`."""
        payload = await self.get_tileset(scene_id, timeout=timeout, extra_headers=extra_headers)
        return TilesetDocument.from_dict(payload, contents=enumerate_tileset_contents(payload))

    async def fetch_tile(
        self,
        scene_id: str,
        asset_path: str,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> BinaryResponse:
        """Fetch a single scene asset (tile content or nested tileset) by path."""
        resolved = _require_scene_id(scene_id)
        return await self._binary_response(
            _scene_asset_path(resolved, asset_path), timeout=timeout, extra_headers=extra_headers
        )

    async def build_offline_package(
        self,
        scene_id: str,
        *,
        edition_gate: str = HonuaScenePackageEditionGates.COMMUNITY,
        package_id: str | None = None,
        server_revision: str | None = None,
        created_at_utc: datetime | None = None,
        stale_after_utc: datetime | None = None,
        offline_use_expires_at_utc: datetime | None = None,
        auth_expires_at_utc: datetime | None = None,
        max_package_bytes: int | None = None,
        max_tilesets: int = 64,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> HonuaScenePackageBuildResult:
        """Bundle a scene's metadata, tileset, and tiles into an offline package.

        Async counterpart of :meth:`SceneClient.build_offline_package`.
        """
        resolved = _require_scene_id(scene_id)
        context = _resolve_package_context(
            resolved,
            package_id=package_id,
            edition_gate=edition_gate,
            server_revision=server_revision,
            created_at_utc=created_at_utc,
            stale_after_utc=stale_after_utc,
            offline_use_expires_at_utc=offline_use_expires_at_utc,
            auth_expires_at_utc=auth_expires_at_utc,
            max_package_bytes=max_package_bytes,
            max_tilesets=max_tilesets,
        )

        scene = await self.get_scene(resolved, timeout=timeout, extra_headers=extra_headers)
        scene_metadata_bytes = _scene_metadata_bytes(scene)

        tileset_response = await self.fetch_tile(
            resolved, "tileset.json", timeout=timeout, extra_headers=extra_headers
        )
        tileset_bytes = tileset_response.content

        tile_assets: list[HonuaScenePackageBuildAsset] = []
        seen_paths: set[str] = set()
        pending = _initial_tileset_queue(tileset_bytes)
        processed_tilesets = 1
        while pending:
            content = pending.pop(0)
            if content.resolved_path in seen_paths:
                continue
            seen_paths.add(content.resolved_path)
            response = await self.fetch_tile(
                resolved, content.resolved_path, timeout=timeout, extra_headers=extra_headers
            )
            tile_assets.append(_tile_build_asset(content, response.content))
            if content.is_tileset and processed_tilesets < context.max_tilesets:
                processed_tilesets += 1
                pending.extend(
                    enumerate_tileset_contents(
                        json.loads(response.content.decode("utf-8")),
                        base_path=content.resolved_path,
                    )
                )

        return _assemble_scene_package(
            scene=scene,
            scene_metadata_bytes=scene_metadata_bytes,
            tileset_bytes=tileset_bytes,
            tile_assets=tile_assets,
            package_id=context.package_id,
            edition_gate=context.edition_gate,
            server_revision=context.server_revision,
            created_at_utc=context.created_at_utc,
            stale_after_utc=context.stale_after_utc,
            offline_use_expires_at_utc=context.offline_use_expires_at_utc,
            auth_expires_at_utc=context.auth_expires_at_utc,
            max_package_bytes=context.max_package_bytes,
        )

    async def acquire_access_session(self, target: HonuaSceneEndpoint | HonuaSceneResolution | HonuaSceneAccessSessionAffordance, options: SceneAccessSessionOptions | None = None) -> AsyncSceneAccessSession:
        return await _sd._acquire_async_session_for_protocol(self, target, {"error_cls": HonuaSceneError, "options": options or SceneAccessSessionOptions()})

    async def fetch_endpoint_asset(self, endpoint: HonuaSceneEndpoint, options: SceneEndpointFetchOptions | None = None) -> BinaryResponse:
        return await _sd._fetch_scene_endpoint_async(self, endpoint, {"error_cls": HonuaSceneError, "options": options})

    async def fetch_endpoint_json(self, endpoint: HonuaSceneEndpoint, options: SceneEndpointFetchOptions | None = None) -> JsonObject:
        return _st._parse_json_document((await self.fetch_endpoint_asset(endpoint, options)).content, HonuaSceneError)

    async def open_scene(self, scene_id: str, options: OpenSceneOptions | None = None) -> AsyncOpenedScene:
        """Resolve *scene_id*, acquire a scoped session when needed, and return an :class:`AsyncOpenedScene`."""
        cfg = {"options": options, "endpoint_cls": HonuaSceneEndpoint, "error_cls": HonuaSceneError, "enumerate_contents": enumerate_tileset_contents}
        return await _so.open_scene_async(self, scene_id, cfg)


class AsyncElevationClient(_AsyncProtocol):
    """Async Honua elevation HTTP API wrapper."""

    root = _DEFAULT_ELEVATION_ROOT

    async def value(
        self,
        dataset_id: str,
        *,
        x: float,
        y: float,
        srid: str | int | None = None,
        mosaic_rule: str | None = None,
        extra_params: Params = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> ElevationValue:
        resolved = _require_dataset_id(dataset_id)
        path = f"{self.root}/{_encode_path_segment(resolved)}/value"
        params = _elevation_value_params(x, y, srid, mosaic_rule, extra_params)
        response = await self._json("GET", path, params=params, timeout=timeout, extra_headers=extra_headers)
        return parse_elevation_value(response)

    async def profile(
        self,
        dataset_id: str,
        *,
        line: str,
        sample_count: int | None = None,
        interval: float | None = None,
        srid: str | int | None = None,
        mosaic_rule: str | None = None,
        extra_params: Params = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> ElevationProfile:
        resolved = _require_dataset_id(dataset_id)
        path = f"{self.root}/{_encode_path_segment(resolved)}/profile"
        params = _elevation_profile_params(
            line,
            sample_count=sample_count,
            interval=interval,
            srid=srid,
            mosaic_rule=mosaic_rule,
            extra_params=extra_params,
        )
        response = await self._json("GET", path, params=params, timeout=timeout, extra_headers=extra_headers)
        return parse_elevation_profile(response)
