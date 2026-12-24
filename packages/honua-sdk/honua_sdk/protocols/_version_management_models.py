"""Data models and errors for Honua VersionManagementServer (Branch Versioning)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from honua_sdk._masked_printing import print_without_credentials
from honua_sdk.errors import HonuaError

DEFAULT_VERSION_GUID = "{BD3F4817-9A00-41AC-B0CC-58F78DBAE0A1}"
DEFAULT_VERSION_NAME = "sde.DEFAULT"

VersionAccessLevel = Literal["private", "protected", "public"]
VersionReconcilePolicy = Literal["none", "lastWriteWins", "versionWins", "defaultWins"]
VersionConflictDetectionMode = Literal["byAttribute", "byObject"]
VersionConflictChoice = Literal["version", "default", "base"]
VersionJobState = Literal["pending", "running", "succeeded", "failed", "lockContended"]
TERMINAL_VERSION_JOB_STATES: frozenset[str] = frozenset({"succeeded", "failed", "lockContended"})


class HonuaVersionManagementError(HonuaError):
    """Typed client-boundary validation or response failure for VersionManagementServer."""


@dataclass(frozen=True, slots=True)
class VersionManagementCapabilities:
    """Capabilities advertised by a VersionManagementServer service."""

    supports_conflict_detection_by_attribute: bool = True
    supports_partial_post: bool = False
    supports_differences_from_moment: bool = False
    supports_differences_with_layers: bool = False
    supports_async_reconcile: bool = True
    supports_async_post: bool = True
    supports_async_differences: bool = False
    supports_out_sr: bool = False
    supports_partial_post_operation: bool = False
    supports_version_infos_name_filter: bool = False
    supports_multiple_readers_single_writer_locking: bool = False
    supports_lock_infos: bool = False
    supports_create_with_moment: bool = False


@dataclass(frozen=True, slots=True)
class VersionManagementServiceInfo:
    """Root metadata for a VersionManagementServer endpoint."""

    default_version_name: str
    default_version_guid: str
    capabilities: VersionManagementCapabilities


@dataclass(frozen=True, slots=True)
class VersionInfo:
    """Metadata for a single branch version."""

    version_guid: str
    version_name: str
    owner: str
    access: str
    status: str
    description: str | None = None
    parent_version_guid: str | None = None
    creation_moment: int = 0
    modified_moment: int = 0


@dataclass(frozen=True, slots=True)
class VersionInfosEntry:
    """Compact branch version entry returned by ``/versionInfos``."""

    version_name: str
    version_guid: str
    access: str
    description: str | None = None
    creation_date: int = 0
    modified_date: int = 0


@dataclass(frozen=True, slots=True)
class VersionInfosResult:
    """Response from ``/versionInfos`` including DEFAULT and visible versions."""

    versions: tuple[VersionInfosEntry, ...]
    success: bool = True


@dataclass(frozen=True, slots=True)
class CreateVersionOptions:
    """Parameters for creating a branch version."""

    version_name: str
    access_permission: VersionAccessLevel = "private"
    description: str | None = None


@dataclass(frozen=True, slots=True)
class AlterVersionOptions:
    """Metadata fields to alter on an existing branch version."""

    version_name: str | None = None
    access_permission: VersionAccessLevel | None = None
    description: str | None = None


@dataclass(frozen=True, slots=True)
class StopEditingOptions:
    """Parameters controlling whether ``stopEditing`` saves or discards branch edits."""

    save_edits: bool = True


@dataclass(frozen=True, slots=True)
class VersionMoment:
    """Session or lifecycle moment returned by VersionManagementServer."""

    success: bool
    moment: int


@dataclass(frozen=True, slots=True)
class VersionConflictFieldDiff:
    """Single attribute field comparison across base, default, and branch versions."""

    name: str
    base: str | None = None
    default: str | None = None
    version: str | None = None


@dataclass(frozen=True, slots=True)
class VersionConflict:
    """Pending reconcile conflict on a feature in a branch version."""

    layer_id: int
    object_id: int
    conflict_type: str
    base_attributes: str | None = None
    default_attributes: str | None = None
    version_attributes: str | None = None
    base_geometry: str | None = None
    default_geometry: str | None = None
    version_geometry: str | None = None
    field_diffs: tuple[VersionConflictFieldDiff, ...] = ()


@dataclass(frozen=True, slots=True)
class VersionConflictResolution:
    """Manual resolution choice for one pending branch conflict."""

    layer_id: int
    object_id: int
    choice: VersionConflictChoice


@dataclass(frozen=True, slots=True)
class ReconcileOptions:
    """Parameters controlling branch reconciliation against DEFAULT."""

    conflict_resolution: VersionReconcilePolicy = "none"
    conflict_detection: VersionConflictDetectionMode = "byAttribute"
    abort_if_conflicts: bool = False
    with_post: bool = False
    async_mode: bool = False


@dataclass(frozen=True, slots=True)
class ReconcileResult:
    """Result of a synchronous branch reconcile operation."""

    success: bool
    has_conflicts: bool
    can_post: bool
    auto_resolved_count: int
    posted: bool
    applied_changes: int
    server_generation: int
    conflicts: tuple[VersionConflict, ...] = ()


@dataclass(frozen=True, slots=True)
class InspectConflictsResult:
    """Pending conflict set returned by ``/inspectConflicts``."""

    success: bool
    has_conflicts: bool
    conflicts: tuple[VersionConflict, ...] = ()


@dataclass(frozen=True, slots=True)
class ResolveConflictsResult:
    """Summary returned after submitting manual conflict resolutions."""

    success: bool
    resolved: int
    remaining: int
    can_post: bool


@dataclass(frozen=True, slots=True)
class PostOptions:
    """Parameters controlling branch post onto DEFAULT."""

    async_mode: bool = False


@dataclass(frozen=True, slots=True)
class PostResult:
    """Result of a synchronous branch post operation."""

    success: bool
    applied_changes: int
    server_generation: int
    blocked_by_conflicts: bool


@print_without_credentials
@dataclass(frozen=True, slots=True)
class VersionJobStatus:
    """Status snapshot for an asynchronous reconcile or post job."""

    job_id: str
    kind: str
    status: str
    status_url: str
    success: bool = True
    conflict_count: int = 0
    auto_resolved_count: int = 0
    can_post: bool = False
    applied_changes: int = 0
    server_generation: int = 0
    blocked_by_conflicts: bool = False
    error: str | None = None

    @property
    def is_terminal(self) -> bool:
        """Whether the job has reached a terminal state."""
        return self.status in TERMINAL_VERSION_JOB_STATES


@dataclass(frozen=True, slots=True)
class VersionSession:
    """Active read or edit session handle yielded by context managers."""

    version_guid: str
    mode: Literal["read", "edit"]
    start_moment: int
    save_edits: bool | None = None
