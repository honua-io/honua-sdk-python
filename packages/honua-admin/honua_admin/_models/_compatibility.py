"""Version, capabilities, and compatibility-evaluation admin models."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ._base import (
    _RELEASE_CHANNEL_ORDER,
    MINIMUM_SUPPORTED_CONTROL_PLANE_API_MAJOR,
    MINIMUM_SUPPORTED_CONTROL_PLANE_BASE_PATH,
    MINIMUM_SUPPORTED_SERVER_RELEASE_CHANNEL,
    MINIMUM_SUPPORTED_SERVER_VERSION,
    _extract_fields,
    _parse_version_components,
    _snake_keys,
    _to_snake,
)


@dataclass(frozen=True, slots=True)
class AdminVersionResponse:
    version: str
    metadata_api_version: str
    server_time: str | None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AdminVersionResponse:
        d = _snake_keys(data)
        return cls(**_extract_fields(cls, d))


@dataclass(frozen=True, slots=True)
class AdminCapabilitiesResponse:
    metadata_api_versions: list[str] = field(default_factory=list)
    resource_kinds: list[str] = field(default_factory=list)
    manifest_supported: bool = False
    manifest_dry_run_supported: bool = False
    manifest_prune_supported: bool = False
    compatibility: AdminCompatibilityMetadata | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AdminCapabilitiesResponse:
        d = _snake_keys(data)
        d.setdefault("metadata_api_versions", [])
        d.setdefault("resource_kinds", [])
        d.setdefault("manifest_supported", False)
        d.setdefault("manifest_dry_run_supported", False)
        d.setdefault("manifest_prune_supported", False)
        compatibility = d.get("compatibility")
        d["compatibility"] = (
            AdminCompatibilityMetadata.from_dict(compatibility)
            if isinstance(compatibility, dict)
            else None
        )
        return cls(**_extract_fields(cls, d))


@dataclass(frozen=True, slots=True)
class AdminControlPlaneApiCompatibility:
    major: int = 0
    base_path: str = ""
    deprecated: bool = False

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AdminControlPlaneApiCompatibility:
        d = _snake_keys(data)
        return cls(**_extract_fields(cls, d))


@dataclass(frozen=True, slots=True)
class AdminMetadataSchemaCompatibility:
    version: str
    deprecated: bool = False

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AdminMetadataSchemaCompatibility:
        d = _snake_keys(data)
        return cls(**_extract_fields(cls, d))


@dataclass(frozen=True, slots=True)
class AdminCompatibilityFeatureFlags:
    metadata_resources: bool = False
    manifest_export: bool = False
    manifest_apply: bool = False
    manifest_dry_run: bool = False
    manifest_prune: bool = False

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AdminCompatibilityFeatureFlags:
        d = _snake_keys(data)
        d.setdefault("metadata_resources", False)
        d.setdefault("manifest_export", False)
        d.setdefault("manifest_apply", False)
        d.setdefault("manifest_dry_run", False)
        d.setdefault("manifest_prune", False)
        return cls(**_extract_fields(cls, d))

    def supports(self, feature: str) -> bool:
        return bool(getattr(self, _to_snake(feature).replace("-", "_"), False))


@dataclass(frozen=True, slots=True)
class AdminCompatibilityMetadata:
    server_version: str = ""
    release_channel: str = ""
    control_plane_api: AdminControlPlaneApiCompatibility = field(
        default_factory=AdminControlPlaneApiCompatibility
    )
    metadata_schemas: list[AdminMetadataSchemaCompatibility] = field(default_factory=list)
    features: AdminCompatibilityFeatureFlags = field(default_factory=AdminCompatibilityFeatureFlags)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AdminCompatibilityMetadata:
        d = _snake_keys(data)
        control_plane_api = d.get("control_plane_api")
        metadata_schemas = d.get("metadata_schemas", [])
        features = d.get("features")
        d["control_plane_api"] = (
            AdminControlPlaneApiCompatibility.from_dict(control_plane_api)
            if isinstance(control_plane_api, dict)
            else AdminControlPlaneApiCompatibility(
                major=0,
                base_path="",
                deprecated=False,
            )
        )
        d["metadata_schemas"] = [
            AdminMetadataSchemaCompatibility.from_dict(item)
            for item in metadata_schemas
            if isinstance(item, dict)
        ]
        d["features"] = (
            AdminCompatibilityFeatureFlags.from_dict(features)
            if isinstance(features, dict)
            else AdminCompatibilityFeatureFlags(
                metadata_resources=False,
                manifest_export=False,
                manifest_apply=False,
                manifest_dry_run=False,
                manifest_prune=False,
            )
        )
        return cls(**_extract_fields(cls, d))


@dataclass(frozen=True, slots=True)
class AdminCompatibilityBaseline:
    minimum_server_version: str = MINIMUM_SUPPORTED_SERVER_VERSION
    control_plane_api_major: int = MINIMUM_SUPPORTED_CONTROL_PLANE_API_MAJOR
    base_path: str = MINIMUM_SUPPORTED_CONTROL_PLANE_BASE_PATH
    minimum_release_channel: str = MINIMUM_SUPPORTED_SERVER_RELEASE_CHANNEL


@dataclass(frozen=True, slots=True)
class AdminCompatibilityCheckResult:
    supported: bool
    baseline: AdminCompatibilityBaseline
    compatibility: AdminCompatibilityMetadata | None
    reasons: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def get_release_channel_rank(channel: str | None) -> int | None:
    if channel is None:
        return None
    return _RELEASE_CHANNEL_ORDER.get(channel.lower())



def _check_server_version(
    compatibility: AdminCompatibilityMetadata,
    baseline: AdminCompatibilityBaseline,
    reasons: list[str],
) -> None:
    actual_version = _parse_version_components(compatibility.server_version)
    minimum_version_text = baseline.minimum_server_version
    minimum_version = _parse_version_components(minimum_version_text)
    if actual_version is None:
        reasons.append(f"Server version {compatibility.server_version!r} could not be parsed.")
    elif minimum_version is None:
        reasons.append("SDK minimum supported server version baseline could not be parsed.")
    elif actual_version < minimum_version:
        reasons.append(
            f"Server version {compatibility.server_version!r} is below required {minimum_version_text!r}."
        )


def _check_control_plane_api(
    compatibility: AdminCompatibilityMetadata,
    baseline: AdminCompatibilityBaseline,
    reasons: list[str],
) -> None:
    if compatibility.control_plane_api.major != baseline.control_plane_api_major:
        reasons.append(
            f"Server control-plane API major {compatibility.control_plane_api.major} does not match "
            f"required {baseline.control_plane_api_major}."
        )
    if compatibility.control_plane_api.base_path != baseline.base_path:
        reasons.append(
            f"Server control-plane base path {compatibility.control_plane_api.base_path!r} does not match "
            f"required {baseline.base_path!r}."
        )


def _check_release_channel(
    compatibility: AdminCompatibilityMetadata,
    baseline: AdminCompatibilityBaseline,
    warnings: list[str],
) -> None:
    if compatibility.control_plane_api.deprecated:
        warnings.append("Server control-plane API major is marked deprecated.")
    actual_rank = get_release_channel_rank(compatibility.release_channel)
    minimum_rank = get_release_channel_rank(baseline.minimum_release_channel)
    if actual_rank is None:
        warnings.append(f"Server release channel {compatibility.release_channel!r} is unknown.")
    elif minimum_rank is None or actual_rank < minimum_rank:
        warnings.append(
            f"Server release channel {compatibility.release_channel!r} is below recommended "
            f"{baseline.minimum_release_channel!r}."
        )


def evaluate_admin_compatibility(
    compatibility: AdminCompatibilityMetadata | None,
    baseline: AdminCompatibilityBaseline | None = None,
) -> AdminCompatibilityCheckResult:
    """Evaluate a server compatibility contract against the SDK baseline."""
    baseline = baseline or AdminCompatibilityBaseline()
    reasons: list[str] = []
    warnings: list[str] = []
    if compatibility is None:
        reasons.append("Server did not return a compatibility contract.")
        return AdminCompatibilityCheckResult(
            supported=False,
            baseline=baseline,
            compatibility=None,
            reasons=reasons,
            warnings=warnings,
        )
    _check_server_version(compatibility, baseline, reasons)
    _check_control_plane_api(compatibility, baseline, reasons)
    _check_release_channel(compatibility, baseline, warnings)
    return AdminCompatibilityCheckResult(
        supported=not reasons,
        baseline=baseline,
        compatibility=compatibility,
        reasons=reasons,
        warnings=warnings,
    )
