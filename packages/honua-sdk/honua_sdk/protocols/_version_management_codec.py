"""Wire-format codec and validation helpers for VersionManagementServer."""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from honua_sdk._http import _encode_path_segment
from honua_sdk.models import ServiceAddress

from ._base import _bool_text, _service_path
from ._version_management_models import (
    AlterVersionOptions,
    CreateVersionOptions,
    HonuaVersionManagementError,
    InspectConflictsResult,
    PostOptions,
    PostResult,
    ReconcileOptions,
    ReconcileResult,
    ResolveConflictsResult,
    VersionConflict,
    VersionConflictFieldDiff,
    VersionConflictResolution,
    VersionInfo,
    VersionInfosEntry,
    VersionInfosResult,
    VersionJobStatus,
    VersionManagementCapabilities,
    VersionManagementServiceInfo,
    VersionMoment,
)

_VALID_ACCESS = frozenset({"private", "protected", "public"})
_VALID_POLICIES = frozenset({"none", "lastWriteWins", "versionWins", "defaultWins"})
_VALID_DETECTION = frozenset({"byAttribute", "byObject"})
_VALID_CHOICES = frozenset({"version", "default", "base"})


def resolve_version_management_path(service_id: str | ServiceAddress, base_url: str | None = None) -> str:
    """Resolve the VersionManagementServer base path for a service identifier."""
    if isinstance(service_id, str) and not service_id.strip():
        raise HonuaVersionManagementError("service_id must be a non-empty string.")
    return _service_path(service_id, "VersionManagementServer", base_url=base_url)


def normalize_guid_segment(raw_guid: str, field_name: str = "version_guid") -> str:
    """Validate a GUID (braced or bare) and return a URL-encoded path segment."""
    if not isinstance(raw_guid, str) or not raw_guid.strip():
        raise HonuaVersionManagementError(f"{field_name} must be a non-empty GUID string.")
    stripped = raw_guid.strip()
    try:
        parsed = uuid.UUID(stripped)
    except ValueError as exc:
        raise HonuaVersionManagementError(f"{field_name} is not a valid GUID: {raw_guid!r}.") from exc
    return _encode_path_segment(str(parsed))


def build_create_form(options: CreateVersionOptions) -> dict[str, str]:
    """Build URL-encoded form parameters for ``POST /create``."""
    name = options.version_name.strip()
    if not name:
        raise HonuaVersionManagementError("version_name must be a non-empty string.")
    if options.access_permission not in _VALID_ACCESS:
        raise HonuaVersionManagementError(f"Unsupported access_permission: {options.access_permission!r}.")
    form: dict[str, str] = {
        "f": "json",
        "versionName": name,
        "accessPermission": options.access_permission,
    }
    if options.description is not None:
        form["description"] = options.description
    return form


def build_alter_form(options: AlterVersionOptions) -> dict[str, str]:
    """Build URL-encoded form parameters for ``POST /versions/{guid}/alter``."""
    form: dict[str, str] = {"f": "json"}
    if options.version_name is not None:
        name = options.version_name.strip()
        if not name:
            raise HonuaVersionManagementError("version_name cannot be blank when provided.")
        form["versionName"] = name
    if options.access_permission is not None:
        if options.access_permission not in _VALID_ACCESS:
            raise HonuaVersionManagementError(f"Unsupported access_permission: {options.access_permission!r}.")
        form["accessPermission"] = options.access_permission
    if options.description is not None:
        form["description"] = options.description
    return form


def build_reconcile_form(options: ReconcileOptions | None) -> dict[str, str]:
    """Build URL-encoded form parameters for ``POST /versions/{guid}/reconcile``."""
    opts = options or ReconcileOptions()
    if opts.conflict_resolution not in _VALID_POLICIES:
        raise HonuaVersionManagementError(f"Unsupported conflict_resolution: {opts.conflict_resolution!r}.")
    if opts.conflict_detection not in _VALID_DETECTION:
        raise HonuaVersionManagementError(f"Unsupported conflict_detection: {opts.conflict_detection!r}.")
    return {
        "f": "json",
        "conflictResolution": opts.conflict_resolution,
        "conflictDetection": opts.conflict_detection,
        "abortIfConflicts": _bool_text(opts.abort_if_conflicts),
        "withPost": _bool_text(opts.with_post),
        "async": _bool_text(opts.async_mode),
    }


def build_resolve_conflicts_form(resolutions: Sequence[VersionConflictResolution]) -> dict[str, str]:
    """Build URL-encoded form parameters for ``POST /versions/{guid}/resolveConflicts``."""
    if not resolutions:
        raise HonuaVersionManagementError("At least one conflict resolution is required.")
    wire_items: list[dict[str, Any]] = []
    for item in resolutions:
        if item.choice not in _VALID_CHOICES:
            raise HonuaVersionManagementError(f"Unsupported conflict choice: {item.choice!r}.")
        wire_items.append({"layerId": item.layer_id, "objectId": item.object_id, "choice": item.choice})
    return {"f": "json", "conflicts": json.dumps(wire_items, separators=(",", ":"))}


def build_post_form(options: PostOptions | None) -> dict[str, str]:
    """Build URL-encoded form parameters for ``POST /versions/{guid}/post``."""
    opts = options or PostOptions()
    return {"f": "json", "async": _bool_text(opts.async_mode)}


def _require_str(payload: Mapping[str, Any], key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str):
        raise HonuaVersionManagementError(f"Expected string field {key!r} in server response.")
    return value


def _optional_str(payload: Mapping[str, Any], key: str) -> str | None:
    value = payload.get(key)
    return value if isinstance(value, str) else None


def _as_int(payload: Mapping[str, Any], key: str, default: int = 0) -> int:
    value = payload.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int):
        raise HonuaVersionManagementError(f"Expected integer field {key!r} in server response.")
    return value


def _as_bool_default_false(payload: Mapping[str, Any], key: str) -> bool:
    if key not in payload:
        return False
    value = payload[key]
    if not isinstance(value, bool):
        raise HonuaVersionManagementError(f"Expected boolean field {key!r} in server response.")
    return value


def _as_bool_default_true(payload: Mapping[str, Any], key: str) -> bool:
    if key not in payload:
        return True
    value = payload[key]
    if not isinstance(value, bool):
        raise HonuaVersionManagementError(f"Expected boolean field {key!r} in server response.")
    return value


def parse_service_info(payload: Mapping[str, Any]) -> VersionManagementServiceInfo:
    """Parse ``GET /VersionManagementServer`` metadata."""
    caps_raw = payload.get("capabilities")
    caps_map: Mapping[str, Any] = caps_raw if isinstance(caps_raw, Mapping) else {}
    capabilities = VersionManagementCapabilities(
        supports_conflict_detection_by_attribute=bool(caps_map.get("supportsConflictDetectionByAttribute", True)),
        supports_partial_post=bool(caps_map.get("supportsPartialPost", False)),
        supports_differences_from_moment=bool(caps_map.get("supportsDifferencesFromMoment", False)),
        supports_differences_with_layers=bool(caps_map.get("supportsDifferencesWithLayers", False)),
        supports_async_reconcile=bool(caps_map.get("supportsAsyncReconcile", True)),
        supports_async_post=bool(caps_map.get("supportsAsyncPost", True)),
        supports_async_differences=bool(caps_map.get("supportsAsyncDifferences", False)),
        supports_out_sr=bool(caps_map.get("supportsOutSR", False)),
        supports_partial_post_operation=bool(caps_map.get("supportsPartialPostOperation", False)),
        supports_version_infos_name_filter=bool(caps_map.get("supportsVersionInfosNameFilter", False)),
        supports_multiple_readers_single_writer_locking=bool(
            caps_map.get("supportsMultipleReadersSingleWriterLocking", False)
        ),
        supports_lock_infos=bool(caps_map.get("supportsLockInfos", False)),
        supports_create_with_moment=bool(caps_map.get("supportsCreateWithMoment", False)),
    )
    return VersionManagementServiceInfo(
        default_version_name=_require_str(payload, "defaultVersionName"),
        default_version_guid=_require_str(payload, "defaultVersionGuid"),
        capabilities=capabilities,
    )


def parse_version_info(payload: Mapping[str, Any]) -> VersionInfo:
    """Parse a single ``VersionInfo`` JSON object."""
    return VersionInfo(
        version_guid=_require_str(payload, "versionGuid"),
        version_name=_require_str(payload, "versionName"),
        owner=_require_str(payload, "owner"),
        access=_require_str(payload, "access"),
        status=_require_str(payload, "status"),
        description=_optional_str(payload, "description"),
        parent_version_guid=_optional_str(payload, "parentVersionGuid"),
        creation_moment=_as_int(payload, "creationMoment", 0),
        modified_moment=_as_int(payload, "modifiedMoment", 0),
    )


def parse_version_list(payload: Mapping[str, Any]) -> tuple[VersionInfo, ...]:
    """Parse ``GET /versions`` response."""
    raw = payload.get("versions", [])
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        raise HonuaVersionManagementError("Expected list field 'versions' in server response.")
    return tuple(parse_version_info(item) for item in raw if isinstance(item, Mapping))


def parse_version_infos(payload: Mapping[str, Any]) -> VersionInfosResult:
    """Parse ``GET /versionInfos`` response."""
    raw = payload.get("versions", [])
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        raise HonuaVersionManagementError("Expected list field 'versions' in server response.")
    entries = tuple(
        VersionInfosEntry(
            version_name=_require_str(item, "versionName"),
            version_guid=_require_str(item, "versionGuid"),
            access=_require_str(item, "access"),
            description=_optional_str(item, "description"),
            creation_date=_as_int(item, "creationDate", 0),
            modified_date=_as_int(item, "modifiedDate", 0),
        )
        for item in raw
        if isinstance(item, Mapping)
    )
    return VersionInfosResult(versions=entries, success=_as_bool_default_true(payload, "success"))


def parse_create_version(payload: Mapping[str, Any]) -> VersionInfo:
    """Parse ``POST /create`` response."""
    info = payload.get("versionInfo")
    if not isinstance(info, Mapping):
        raise HonuaVersionManagementError("Missing 'versionInfo' object in create version response.")
    return parse_version_info(info)


def parse_moment(payload: Mapping[str, Any]) -> VersionMoment:
    """Parse a ``VersionMomentResponse`` JSON object."""
    return VersionMoment(
        success=_as_bool_default_true(payload, "success"),
        moment=_as_int(payload, "moment", 0),
    )


def _parse_field_diffs(raw: Any) -> tuple[VersionConflictFieldDiff, ...]:
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return ()
    return tuple(
        VersionConflictFieldDiff(
            name=_require_str(item, "name"),
            base=_optional_str(item, "base"),
            default=_optional_str(item, "default"),
            version=_optional_str(item, "version"),
        )
        for item in raw
        if isinstance(item, Mapping)
    )


def _parse_conflicts(raw: Any) -> tuple[VersionConflict, ...]:
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return ()
    return tuple(
        VersionConflict(
            layer_id=_as_int(item, "layerId"),
            object_id=_as_int(item, "objectId"),
            conflict_type=_require_str(item, "conflictType"),
            base_attributes=_optional_str(item, "baseAttributes"),
            default_attributes=_optional_str(item, "defaultAttributes"),
            version_attributes=_optional_str(item, "versionAttributes"),
            base_geometry=_optional_str(item, "baseGeometry"),
            default_geometry=_optional_str(item, "defaultGeometry"),
            version_geometry=_optional_str(item, "versionGeometry"),
            field_diffs=_parse_field_diffs(item.get("fieldDiffs")),
        )
        for item in raw
        if isinstance(item, Mapping)
    )


def parse_job_status(payload: Mapping[str, Any]) -> VersionJobStatus:
    """Parse a ``VersionJobResponse`` JSON object."""
    return VersionJobStatus(
        job_id=_require_str(payload, "jobId"),
        kind=_require_str(payload, "kind"),
        status=_require_str(payload, "status"),
        status_url=_require_str(payload, "statusUrl"),
        success=_as_bool_default_true(payload, "success"),
        conflict_count=_as_int(payload, "conflictCount", 0),
        auto_resolved_count=_as_int(payload, "autoResolvedCount", 0),
        can_post=_as_bool_default_false(payload, "canPost"),
        applied_changes=_as_int(payload, "appliedChanges", 0),
        server_generation=_as_int(payload, "serverGeneration", 0),
        blocked_by_conflicts=_as_bool_default_false(payload, "blockedByConflicts"),
        error=_optional_str(payload, "error"),
    )


def parse_reconcile_response(payload: Mapping[str, Any]) -> ReconcileResult | VersionJobStatus:
    """Parse sync ``ReconcileResponse`` or async 202 ``VersionJobResponse``."""
    if "jobId" in payload:
        return parse_job_status(payload)
    return ReconcileResult(
        success=_as_bool_default_true(payload, "success"),
        has_conflicts=_as_bool_default_false(payload, "hasConflicts"),
        can_post=_as_bool_default_false(payload, "canPost"),
        auto_resolved_count=_as_int(payload, "autoResolvedCount", 0),
        posted=_as_bool_default_false(payload, "posted"),
        applied_changes=_as_int(payload, "appliedChanges", 0),
        server_generation=_as_int(payload, "serverGeneration", 0),
        conflicts=_parse_conflicts(payload.get("conflicts")),
    )


def parse_inspect_conflicts(payload: Mapping[str, Any]) -> InspectConflictsResult:
    """Parse ``GET /versions/{guid}/inspectConflicts`` response."""
    return InspectConflictsResult(
        success=_as_bool_default_true(payload, "success"),
        has_conflicts=_as_bool_default_false(payload, "hasConflicts"),
        conflicts=_parse_conflicts(payload.get("conflicts")),
    )


def parse_resolve_conflicts(payload: Mapping[str, Any]) -> ResolveConflictsResult:
    """Parse ``POST /versions/{guid}/resolveConflicts`` response."""
    return ResolveConflictsResult(
        success=_as_bool_default_true(payload, "success"),
        resolved=_as_int(payload, "resolved", 0),
        remaining=_as_int(payload, "remaining", 0),
        can_post=_as_bool_default_false(payload, "canPost"),
    )


def parse_post_response(payload: Mapping[str, Any]) -> PostResult | VersionJobStatus:
    """Parse sync ``PostResponse`` or async 202 ``VersionJobResponse``."""
    if "jobId" in payload:
        return parse_job_status(payload)
    return PostResult(
        success=_as_bool_default_false(payload, "success"),
        applied_changes=_as_int(payload, "appliedChanges", 0),
        server_generation=_as_int(payload, "serverGeneration", 0),
        blocked_by_conflicts=_as_bool_default_false(payload, "blockedByConflicts"),
    )
