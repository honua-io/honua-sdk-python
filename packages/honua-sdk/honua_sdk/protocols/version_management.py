"""Branch Versioning (VersionManagementServer) protocol clients for Honua Server."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator, Sequence
from contextlib import asynccontextmanager, contextmanager

from honua_sdk._client_protocol import SupportsAsyncRequest, SupportsSyncRequest, client_base_url
from honua_sdk.models import ServiceAddress

from ._base import _AsyncProtocol, _bool_text, _SyncProtocol
from ._version_management_codec import (
    build_alter_form,
    build_create_form,
    build_post_form,
    build_reconcile_form,
    build_resolve_conflicts_form,
    normalize_guid_segment,
    parse_create_version,
    parse_inspect_conflicts,
    parse_job_status,
    parse_moment,
    parse_post_response,
    parse_reconcile_response,
    parse_resolve_conflicts,
    parse_service_info,
    parse_version_info,
    parse_version_infos,
    parse_version_list,
    resolve_version_management_path,
)
from ._version_management_models import (
    DEFAULT_VERSION_GUID,
    DEFAULT_VERSION_NAME,
    TERMINAL_VERSION_JOB_STATES,
    AlterVersionOptions,
    CreateVersionOptions,
    HonuaVersionManagementError,
    InspectConflictsResult,
    PostOptions,
    PostResult,
    ReconcileOptions,
    ReconcileResult,
    ResolveConflictsResult,
    StopEditingOptions,
    VersionAccessLevel,
    VersionConflict,
    VersionConflictChoice,
    VersionConflictDetectionMode,
    VersionConflictFieldDiff,
    VersionConflictResolution,
    VersionInfo,
    VersionInfosEntry,
    VersionInfosResult,
    VersionJobState,
    VersionJobStatus,
    VersionManagementCapabilities,
    VersionManagementServiceInfo,
    VersionMoment,
    VersionReconcilePolicy,
    VersionSession,
)

__all__ = [
    "DEFAULT_VERSION_GUID",
    "DEFAULT_VERSION_NAME",
    "TERMINAL_VERSION_JOB_STATES",
    "AlterVersionOptions",
    "AsyncVersionManagementClient",
    "CreateVersionOptions",
    "HonuaVersionManagementError",
    "InspectConflictsResult",
    "PostOptions",
    "PostResult",
    "ReconcileOptions",
    "ReconcileResult",
    "ResolveConflictsResult",
    "StopEditingOptions",
    "VersionAccessLevel",
    "VersionConflict",
    "VersionConflictChoice",
    "VersionConflictDetectionMode",
    "VersionConflictFieldDiff",
    "VersionConflictResolution",
    "VersionInfo",
    "VersionInfosEntry",
    "VersionInfosResult",
    "VersionJobState",
    "VersionJobStatus",
    "VersionManagementCapabilities",
    "VersionManagementClient",
    "VersionManagementServiceInfo",
    "VersionMoment",
    "VersionReconcilePolicy",
    "VersionSession",
]


def _version_infos_params(owner_filter: str | None) -> dict[str, str]:
    params: dict[str, str] = {"f": "json"}
    if owner_filter is not None and owner_filter.strip():
        params["ownerFilter"] = owner_filter.strip()
    return params


def _version_name_form(version_name: str) -> dict[str, str]:
    cleaned = version_name.strip()
    if not cleaned:
        raise HonuaVersionManagementError("version_name must be a non-empty string.")
    return {"f": "json", "versionName": cleaned}


def _require_success(reply: VersionMoment, action: str) -> VersionMoment:
    if not reply.success:
        raise HonuaVersionManagementError(f"The server did not {action} of the version.")
    return reply


# gen_sync: begin VersionManagementClient from AsyncVersionManagementClient
# AUTO-GENERATED from AsyncVersionManagementClient by scripts/gen_sync.py — do not edit by hand.
class VersionManagementClient(_SyncProtocol):
    """Synchronous client for Honua ``VersionManagementServer`` branch versioning."""

    def __init__(self, client: SupportsSyncRequest, service_id: str | ServiceAddress) -> None:
        super().__init__(client)
        self.service_id = service_id
        self.path = resolve_version_management_path(service_id, base_url=str(client_base_url(client)))

    def _version_path(self, version_guid: str, suffix: str = "") -> str:
        segment = normalize_guid_segment(version_guid)
        base = f"{self.path}/versions/{segment}"
        return f"{base}/{suffix}" if suffix else base

    def service_info(self) -> VersionManagementServiceInfo:
        """Fetch VersionManagementServer root metadata and capabilities."""
        return parse_service_info(self._json("GET", self.path, params={"f": "json"}))

    def list_versions(self) -> tuple[VersionInfo, ...]:
        """List branch versions visible to the caller."""
        return parse_version_list(self._json("GET", f"{self.path}/versions", params={"f": "json"}))

    def version_infos(self, *, owner_filter: str | None = None) -> VersionInfosResult:
        """List DEFAULT and visible branch versions in compact GeoServices format."""
        params = _version_infos_params(owner_filter)
        return parse_version_infos(self._json("GET", f"{self.path}/versionInfos", params=params))

    def get_version(self, version_guid: str) -> VersionInfo:
        """Fetch metadata for a single branch version by GUID."""
        return parse_version_info(self._json("GET", self._version_path(version_guid), params={"f": "json"}))

    def create_version(self, options: CreateVersionOptions) -> VersionInfo:
        """Create a new branch version."""
        form = build_create_form(options)
        return parse_create_version(self._json("POST", f"{self.path}/create", data=form))

    def delete_version(self, version_guid: str) -> VersionMoment:
        """Delete a branch version by GUID."""
        path = self._version_path(version_guid, "delete")
        return parse_moment(self._json("POST", path, data={"f": "json"}))

    def delete_version_by_name(self, version_name: str) -> VersionMoment:
        """Delete a branch version by owner-qualified or caller-scoped name."""
        form = _version_name_form(version_name)
        return parse_moment(self._json("POST", f"{self.path}/delete", data=form))

    def alter_version(self, version_guid: str, options: AlterVersionOptions) -> VersionMoment:
        """Alter a branch version's name, access level, or description."""
        form = build_alter_form(options)
        return parse_moment(self._json("POST", self._version_path(version_guid, "alter"), data=form))

    def start_reading(self, version_guid: str) -> VersionMoment:
        """Begin a read session against a branch version."""
        path = self._version_path(version_guid, "startReading")
        return parse_moment(self._json("POST", path, data={"f": "json"}))

    def stop_reading(self, version_guid: str) -> VersionMoment:
        """End a read session against a branch version."""
        path = self._version_path(version_guid, "stopReading")
        return parse_moment(self._json("POST", path, data={"f": "json"}))

    def start_editing(self, version_guid: str) -> VersionMoment:
        """Begin an edit session against a branch version."""
        path = self._version_path(version_guid, "startEditing")
        return parse_moment(self._json("POST", path, data={"f": "json"}))

    def stop_editing(self, version_guid: str, options: StopEditingOptions | None = None) -> VersionMoment:
        """End an edit session against a branch version."""
        opts = options or StopEditingOptions()
        form = {"f": "json", "saveEdits": _bool_text(opts.save_edits)}
        return parse_moment(self._json("POST", self._version_path(version_guid, "stopEditing"), data=form))

    def reconcile(
        self,
        version_guid: str,
        options: ReconcileOptions | None = None,
    ) -> ReconcileResult | VersionJobStatus:
        """Reconcile a branch version against DEFAULT (sync result or job handle)."""
        form = build_reconcile_form(options)
        path = self._version_path(version_guid, "reconcile")
        return parse_reconcile_response(self._json("POST", path, data=form))

    def inspect_conflicts(self, version_guid: str) -> InspectConflictsResult:
        """Retrieve pending reconcile conflicts for a branch version."""
        path = self._version_path(version_guid, "inspectConflicts")
        return parse_inspect_conflicts(self._json("GET", path, params={"f": "json"}))

    def resolve_conflicts(
        self,
        version_guid: str,
        resolutions: Sequence[VersionConflictResolution],
    ) -> ResolveConflictsResult:
        """Submit manual conflict resolutions for a branch version."""
        form = build_resolve_conflicts_form(resolutions)
        path = self._version_path(version_guid, "resolveConflicts")
        return parse_resolve_conflicts(self._json("POST", path, data=form))

    def post(self, version_guid: str, options: PostOptions | None = None) -> PostResult | VersionJobStatus:
        """Post a reconciled branch version's edits onto DEFAULT."""
        form = build_post_form(options)
        return parse_post_response(self._json("POST", self._version_path(version_guid, "post"), data=form))

    def job_status(self, version_guid: str, job_id: str) -> VersionJobStatus:
        """Poll the status of an synchronous reconcile or post job."""
        job_segment = normalize_guid_segment(job_id, field_name="job_id")
        path = self._version_path(version_guid, f"jobs/{job_segment}")
        return parse_job_status(self._json("GET", path, params={"f": "json"}))

    @contextmanager
    def read_session(self, version_guid: str) -> Iterator[VersionSession]:
        """Manage a branch version read session with guaranteed ``stop_reading`` teardown."""
        started = _require_success(self.start_reading(version_guid), "start the read session")
        session = VersionSession(version_guid=version_guid, mode="read", start_moment=started.moment)
        try:
            yield session
        finally:
            self.stop_reading(version_guid)

    @contextmanager
    def edit_session(self, version_guid: str, *, save_edits: bool = True) -> Iterator[VersionSession]:
        """Manage a branch edit session; discards edits if an exception escapes.

        Raises:
            HonuaVersionManagementError: The server did not start the session, or did not save the edits.
        """
        started = _require_success(self.start_editing(version_guid), "start the edit session")
        session = VersionSession(
            version_guid=version_guid,
            mode="edit",
            start_moment=started.moment,
            save_edits=save_edits,
        )
        succeeded = False
        try:
            yield session
            succeeded = True
        finally:
            stopped = self.stop_editing(
                version_guid, StopEditingOptions(save_edits=save_edits if succeeded else False)
            )
        _require_success(stopped, "save the edits" if save_edits else "end the edit session")
# gen_sync: end VersionManagementClient


class AsyncVersionManagementClient(_AsyncProtocol):
    """Asynchronous client for Honua ``VersionManagementServer`` branch versioning."""

    def __init__(self, client: SupportsAsyncRequest, service_id: str | ServiceAddress) -> None:
        super().__init__(client)
        self.service_id = service_id
        self.path = resolve_version_management_path(service_id, base_url=str(client_base_url(client)))

    def _version_path(self, version_guid: str, suffix: str = "") -> str:
        segment = normalize_guid_segment(version_guid)
        base = f"{self.path}/versions/{segment}"
        return f"{base}/{suffix}" if suffix else base

    async def service_info(self) -> VersionManagementServiceInfo:
        """Fetch VersionManagementServer root metadata and capabilities."""
        return parse_service_info(await self._json("GET", self.path, params={"f": "json"}))

    async def list_versions(self) -> tuple[VersionInfo, ...]:
        """List branch versions visible to the caller."""
        return parse_version_list(await self._json("GET", f"{self.path}/versions", params={"f": "json"}))

    async def version_infos(self, *, owner_filter: str | None = None) -> VersionInfosResult:
        """List DEFAULT and visible branch versions in compact GeoServices format."""
        params = _version_infos_params(owner_filter)
        return parse_version_infos(await self._json("GET", f"{self.path}/versionInfos", params=params))

    async def get_version(self, version_guid: str) -> VersionInfo:
        """Fetch metadata for a single branch version by GUID."""
        return parse_version_info(await self._json("GET", self._version_path(version_guid), params={"f": "json"}))

    async def create_version(self, options: CreateVersionOptions) -> VersionInfo:
        """Create a new branch version."""
        form = build_create_form(options)
        return parse_create_version(await self._json("POST", f"{self.path}/create", data=form))

    async def delete_version(self, version_guid: str) -> VersionMoment:
        """Delete a branch version by GUID."""
        path = self._version_path(version_guid, "delete")
        return parse_moment(await self._json("POST", path, data={"f": "json"}))

    async def delete_version_by_name(self, version_name: str) -> VersionMoment:
        """Delete a branch version by owner-qualified or caller-scoped name."""
        form = _version_name_form(version_name)
        return parse_moment(await self._json("POST", f"{self.path}/delete", data=form))

    async def alter_version(self, version_guid: str, options: AlterVersionOptions) -> VersionMoment:
        """Alter a branch version's name, access level, or description."""
        form = build_alter_form(options)
        return parse_moment(await self._json("POST", self._version_path(version_guid, "alter"), data=form))

    async def start_reading(self, version_guid: str) -> VersionMoment:
        """Begin a read session against a branch version."""
        path = self._version_path(version_guid, "startReading")
        return parse_moment(await self._json("POST", path, data={"f": "json"}))

    async def stop_reading(self, version_guid: str) -> VersionMoment:
        """End a read session against a branch version."""
        path = self._version_path(version_guid, "stopReading")
        return parse_moment(await self._json("POST", path, data={"f": "json"}))

    async def start_editing(self, version_guid: str) -> VersionMoment:
        """Begin an edit session against a branch version."""
        path = self._version_path(version_guid, "startEditing")
        return parse_moment(await self._json("POST", path, data={"f": "json"}))

    async def stop_editing(self, version_guid: str, options: StopEditingOptions | None = None) -> VersionMoment:
        """End an edit session against a branch version."""
        opts = options or StopEditingOptions()
        form = {"f": "json", "saveEdits": _bool_text(opts.save_edits)}
        return parse_moment(await self._json("POST", self._version_path(version_guid, "stopEditing"), data=form))

    async def reconcile(
        self,
        version_guid: str,
        options: ReconcileOptions | None = None,
    ) -> ReconcileResult | VersionJobStatus:
        """Reconcile a branch version against DEFAULT (sync result or async job handle)."""
        form = build_reconcile_form(options)
        path = self._version_path(version_guid, "reconcile")
        return parse_reconcile_response(await self._json("POST", path, data=form))

    async def inspect_conflicts(self, version_guid: str) -> InspectConflictsResult:
        """Retrieve pending reconcile conflicts for a branch version."""
        path = self._version_path(version_guid, "inspectConflicts")
        return parse_inspect_conflicts(await self._json("GET", path, params={"f": "json"}))

    async def resolve_conflicts(
        self,
        version_guid: str,
        resolutions: Sequence[VersionConflictResolution],
    ) -> ResolveConflictsResult:
        """Submit manual conflict resolutions for a branch version."""
        form = build_resolve_conflicts_form(resolutions)
        path = self._version_path(version_guid, "resolveConflicts")
        return parse_resolve_conflicts(await self._json("POST", path, data=form))

    async def post(self, version_guid: str, options: PostOptions | None = None) -> PostResult | VersionJobStatus:
        """Post a reconciled branch version's edits onto DEFAULT."""
        form = build_post_form(options)
        return parse_post_response(await self._json("POST", self._version_path(version_guid, "post"), data=form))

    async def job_status(self, version_guid: str, job_id: str) -> VersionJobStatus:
        """Poll the status of an asynchronous reconcile or post job."""
        job_segment = normalize_guid_segment(job_id, field_name="job_id")
        path = self._version_path(version_guid, f"jobs/{job_segment}")
        return parse_job_status(await self._json("GET", path, params={"f": "json"}))

    @asynccontextmanager
    async def read_session(self, version_guid: str) -> AsyncIterator[VersionSession]:
        """Manage an async branch version read session with guaranteed ``stop_reading`` teardown."""
        started = _require_success(await self.start_reading(version_guid), "start the read session")
        session = VersionSession(version_guid=version_guid, mode="read", start_moment=started.moment)
        try:
            yield session
        finally:
            await self.stop_reading(version_guid)

    @asynccontextmanager
    async def edit_session(self, version_guid: str, *, save_edits: bool = True) -> AsyncIterator[VersionSession]:
        """Manage an async branch edit session; discards edits if an exception escapes.

        Raises:
            HonuaVersionManagementError: The server did not start the session, or did not save the edits.
        """
        started = _require_success(await self.start_editing(version_guid), "start the edit session")
        session = VersionSession(
            version_guid=version_guid,
            mode="edit",
            start_moment=started.moment,
            save_edits=save_edits,
        )
        succeeded = False
        try:
            yield session
            succeeded = True
        finally:
            stopped = await self.stop_editing(
                version_guid, StopEditingOptions(save_edits=save_edits if succeeded else False)
            )
        _require_success(stopped, "save the edits" if save_edits else "end the edit session")
