"""Wire-format codec and validation helpers for VersionManagementServer."""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from honua_sdk._http import encode_path_segment
from honua_sdk.models import ServiceAddress

from ._base import _bool_text, _service_path
from ._json_parsers import bool_default_false, bool_default_true, opt_str, req_int, req_str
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
    return encode_path_segment(str(parsed))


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
        default_version_name=req_str(payload, "defaultVersionName", HonuaVersionManagementError),
        default_version_guid=req_str(payload, "defaultVersionGuid", HonuaVersionManagementError),
        capabilities=capabilities,
    )


def parse_version_info(payload: Mapping[str, Any]) -> VersionInfo:
    """Parse a single ``VersionInfo`` JSON object."""
    err = HonuaVersionManagementError
    return VersionInfo(
        version_guid=req_str(payload, "versionGuid", err),
        version_name=req_str(payload, "versionName", err),
        owner=req_str(payload, "owner", err),
        access=req_str(payload, "access", err),
        status=req_str(payload, "status", err),
        description=opt_str(payload, "description"),
        parent_version_guid=opt_str(payload, "parentVersionGuid"),
        creation_moment=req_int(payload, "creationMoment", err),
        modified_moment=req_int(payload, "modifiedMoment", err),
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
    err = HonuaVersionManagementError
    entries = tuple(
        VersionInfosEntry(
            version_name=req_str(item, "versionName", err),
            version_guid=req_str(item, "versionGuid", err),
            access=req_str(item, "access", err),
            description=opt_str(item, "description"),
            creation_date=req_int(item, "creationDate", err),
            modified_date=req_int(item, "modifiedDate", err),
        )
        for item in raw
        if isinstance(item, Mapping)
    )
    return VersionInfosResult(versions=entries, success=bool_default_true(payload, "success", err))


def parse_create_version(payload: Mapping[str, Any]) -> VersionInfo:
    """Parse ``POST /create`` response."""
    info = payload.get("versionInfo")
    if not isinstance(info, Mapping):
        raise HonuaVersionManagementError("Missing 'versionInfo' object in create version response.")
    return parse_version_info(info)


def parse_moment(payload: Mapping[str, Any]) -> VersionMoment:
    """Parse a ``VersionMomentResponse`` JSON object."""
    err = HonuaVersionManagementError
    return VersionMoment(
        success=bool_default_true(payload, "success", err),
        moment=req_int(payload, "moment", err),
    )


def _parse_field_diffs(raw: Any) -> tuple[VersionConflictFieldDiff, ...]:
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return ()
    err = HonuaVersionManagementError
    return tuple(
        VersionConflictFieldDiff(
            name=req_str(item, "name", err),
            base=opt_str(item, "base"),
            default=opt_str(item, "default"),
            version=opt_str(item, "version"),
        )
        for item in raw
        if isinstance(item, Mapping)
    )


def _parse_conflicts(raw: Any) -> tuple[VersionConflict, ...]:
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return ()
    err = HonuaVersionManagementError
    return tuple(
        VersionConflict(
            layer_id=req_int(item, "layerId", err),
            object_id=req_int(item, "objectId", err),
            conflict_type=req_str(item, "conflictType", err),
            base_attributes=opt_str(item, "baseAttributes"),
            default_attributes=opt_str(item, "defaultAttributes"),
            version_attributes=opt_str(item, "versionAttributes"),
            base_geometry=opt_str(item, "baseGeometry"),
            default_geometry=opt_str(item, "defaultGeometry"),
            version_geometry=opt_str(item, "versionGeometry"),
            field_diffs=_parse_field_diffs(item.get("fieldDiffs")),
        )
        for item in raw
        if isinstance(item, Mapping)
    )


def parse_job_status(payload: Mapping[str, Any]) -> VersionJobStatus:
    """Parse a ``VersionJobResponse`` JSON object."""
    err = HonuaVersionManagementError
    return VersionJobStatus(
        job_id=req_str(payload, "jobId", err),
        kind=req_str(payload, "kind", err),
        status=req_str(payload, "status", err),
        status_url=req_str(payload, "statusUrl", err),
        success=bool_default_true(payload, "success", err),
        conflict_count=req_int(payload, "conflictCount", err),
        auto_resolved_count=req_int(payload, "autoResolvedCount", err),
        can_post=bool_default_false(payload, "canPost", err),
        applied_changes=req_int(payload, "appliedChanges", err),
        server_generation=req_int(payload, "serverGeneration", err),
        blocked_by_conflicts=bool_default_false(payload, "blockedByConflicts", err),
        error=opt_str(payload, "error"),
    )


def parse_reconcile_response(payload: Mapping[str, Any]) -> ReconcileResult | VersionJobStatus:
    """Parse sync ``ReconcileResponse`` or async 202 ``VersionJobResponse``."""
    if "jobId" in payload:
        return parse_job_status(payload)
    err = HonuaVersionManagementError
    return ReconcileResult(
        success=bool_default_true(payload, "success", err),
        has_conflicts=bool_default_false(payload, "hasConflicts", err),
        can_post=bool_default_false(payload, "canPost", err),
        auto_resolved_count=req_int(payload, "autoResolvedCount", err),
        posted=bool_default_false(payload, "posted", err),
        applied_changes=req_int(payload, "appliedChanges", err),
        server_generation=req_int(payload, "serverGeneration", err),
        conflicts=_parse_conflicts(payload.get("conflicts")),
    )


def parse_inspect_conflicts(payload: Mapping[str, Any]) -> InspectConflictsResult:
    """Parse ``GET /versions/{guid}/inspectConflicts`` response."""
    err = HonuaVersionManagementError
    return InspectConflictsResult(
        success=bool_default_true(payload, "success", err),
        has_conflicts=bool_default_false(payload, "hasConflicts", err),
        conflicts=_parse_conflicts(payload.get("conflicts")),
    )


def parse_resolve_conflicts(payload: Mapping[str, Any]) -> ResolveConflictsResult:
    """Parse ``POST /versions/{guid}/resolveConflicts`` response."""
    err = HonuaVersionManagementError
    return ResolveConflictsResult(
        success=bool_default_true(payload, "success", err),
        resolved=req_int(payload, "resolved", err),
        remaining=req_int(payload, "remaining", err),
        can_post=bool_default_false(payload, "canPost", err),
    )


def parse_post_response(payload: Mapping[str, Any]) -> PostResult | VersionJobStatus:
    """Parse sync ``PostResponse`` or async 202 ``VersionJobResponse``."""
    if "jobId" in payload:
        return parse_job_status(payload)
    err = HonuaVersionManagementError
    return PostResult(
        success=bool_default_false(payload, "success", err),
        applied_changes=req_int(payload, "appliedChanges", err),
        server_generation=req_int(payload, "serverGeneration", err),
        blocked_by_conflicts=bool_default_false(payload, "blockedByConflicts", err),
    )


def require_success(reply: VersionMoment, action: str) -> VersionMoment:
    """Return *reply*, or raise when it states that the server did not carry out *action*."""
    if not reply.success:
        raise HonuaVersionManagementError(f"The server did not {action} of the version.")
    return reply
