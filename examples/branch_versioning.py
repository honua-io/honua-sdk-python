"""Runnable offline walkthrough of Branch Versioning (``VersionManagementClient``).

Uses ``httpx.MockTransport`` to demonstrate branch creation, read/edit sessions,
reconciliation, conflict inspection and manual resolution, posting to DEFAULT,
and async job polling without requiring a live server.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qs

import httpx

from honua_sdk import HonuaClient
from honua_sdk.protocols.version_management import (
    DEFAULT_VERSION_GUID,
    AlterVersionOptions,
    CreateVersionOptions,
    PostOptions,
    PostResult,
    ReconcileOptions,
    ReconcileResult,
    VersionConflictResolution,
    VersionJobStatus,
    VersionManagementClient,
)

_BASE = "/rest/services/parcels/VersionManagementServer"
_GUID = "11111111-2222-3333-4444-555555555555"
_BRACED_GUID = f"{{{_GUID}}}"
_JOB_ID = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"

_CONFLICT = {
    "layerId": 0,
    "objectId": 42,
    "conflictType": "attribute",
    "baseAttributes": '{"status":"open"}',
    "defaultAttributes": '{"status":"closed"}',
    "versionAttributes": '{"status":"pending"}',
    "fieldDiffs": [{"name": "status", "base": "open", "default": "closed", "version": "pending"}],
}

_VERSION_INFO = {
    "versionGuid": _BRACED_GUID,
    "versionName": "alice.field_survey",
    "owner": "alice",
    "access": "private",
    "status": "active",
    "description": "Field survey edits",
    "parentVersionGuid": DEFAULT_VERSION_GUID,
    "creationMoment": 1700000000000,
    "modifiedMoment": 1700000100000,
}

_STATIC_ROUTES: dict[tuple[str, str], dict[str, Any]] = {
    ("GET", _BASE): {
        "defaultVersionName": "sde.DEFAULT",
        "defaultVersionGuid": DEFAULT_VERSION_GUID,
        "capabilities": {
            "supportsConflictDetectionByAttribute": True,
            "supportsAsyncReconcile": True,
            "supportsAsyncPost": True,
        },
    },
    ("GET", f"{_BASE}/versions"): {"versions": [_VERSION_INFO]},
    ("POST", f"{_BASE}/create"): {"success": True, "versionInfo": _VERSION_INFO},
    ("POST", f"{_BASE}/versions/{_GUID}/alter"): {"success": True, "moment": 1700000150000},
    ("POST", f"{_BASE}/versions/{_GUID}/delete"): {"success": True, "moment": 1700000300000},
    ("GET", f"{_BASE}/versions/{_GUID}/inspectConflicts"): {
        "success": True,
        "hasConflicts": True,
        "conflicts": [_CONFLICT],
    },
    ("POST", f"{_BASE}/versions/{_GUID}/resolveConflicts"): {
        "success": True,
        "resolved": 1,
        "remaining": 0,
        "canPost": True,
    },
    ("GET", f"{_BASE}/versions/{_GUID}/jobs/{_JOB_ID}"): {
        "success": True,
        "jobId": _JOB_ID,
        "kind": "post",
        "status": "succeeded",
        "statusUrl": f"https://demo.honua.example{_BASE}/versions/{_GUID}/jobs/{_JOB_ID}",
        "canPost": True,
        "appliedChanges": 3,
        "serverGeneration": 56,
    },
}


@dataclass(frozen=True)
class BranchVersioningSummary:
    """Structured receipt produced by :func:`run_example`."""

    default_version_name: str
    created_version_name: str
    version_guid: str
    edit_start_moment: int
    conflicts_found: int
    conflicts_remaining: int
    posted_changes: int
    async_job_status: str


def _parse_form(request: httpx.Request) -> dict[str, str]:
    parsed = parse_qs(request.content.decode("utf-8"), keep_blank_values=True)
    return {key: values[0] for key, values in parsed.items()}


def _dispatch_dynamic(path: str, form: dict[str, str]) -> httpx.Response:
    if path.endswith(("/startReading", "/stopReading", "/startEditing", "/stopEditing")):
        return httpx.Response(200, json={"success": True, "moment": 1700000200000})
    if path == f"{_BASE}/versions/{_GUID}/reconcile":
        return httpx.Response(
            200,
            json={
                "success": True,
                "hasConflicts": True,
                "canPost": False,
                "autoResolvedCount": 0,
                "posted": False,
                "appliedChanges": 0,
                "serverGeneration": 55,
                "conflicts": [_CONFLICT],
            },
        )
    if path == f"{_BASE}/versions/{_GUID}/post":
        if form.get("async") == "true":
            return httpx.Response(
                202,
                json={
                    "success": True,
                    "jobId": _JOB_ID,
                    "kind": "post",
                    "status": "pending",
                    "statusUrl": f"https://demo.honua.example{_BASE}/versions/{_GUID}/jobs/{_JOB_ID}",
                },
            )
        return httpx.Response(
            200,
            json={"success": True, "appliedChanges": 3, "serverGeneration": 56, "blockedByConflicts": False},
        )
    return httpx.Response(404, json={"error": {"code": 404, "message": f"No mock route for {path}"}})


def build_mock_transport() -> httpx.MockTransport:
    """Build an ``httpx.MockTransport`` backing the VersionManagementServer workflow."""

    def handler(request: httpx.Request) -> httpx.Response:
        static_body = _STATIC_ROUTES.get((request.method, request.url.path))
        if static_body is not None:
            return httpx.Response(200, json=static_body)
        form = _parse_form(request) if request.method == "POST" else {}
        return _dispatch_dynamic(request.url.path, form)

    return httpx.MockTransport(handler)


def _reconcile_and_resolve(vm: VersionManagementClient, version_guid: str) -> tuple[int, int]:
    outcome = vm.reconcile(
        version_guid,
        ReconcileOptions(conflict_resolution="none", conflict_detection="byAttribute"),
    )
    if not isinstance(outcome, ReconcileResult) or not outcome.has_conflicts:
        return 0, 0
    pending = vm.inspect_conflicts(version_guid)
    resolutions = [
        VersionConflictResolution(layer_id=item.layer_id, object_id=item.object_id, choice="version")
        for item in pending.conflicts
    ]
    resolved = vm.resolve_conflicts(version_guid, resolutions)
    return len(pending.conflicts), resolved.remaining


def run_example(transport: httpx.BaseTransport | None = None) -> BranchVersioningSummary:
    """Execute the end-to-end branch versioning workflow against a mock transport."""
    active_transport = transport or build_mock_transport()
    with HonuaClient("https://demo.honua.example", transport=active_transport) as client:
        vm = VersionManagementClient(client, "parcels")
        info = vm.service_info()
        created = vm.create_version(CreateVersionOptions(version_name="field_survey", description="Field survey edits"))
        vm.alter_version(created.version_guid, AlterVersionOptions(access_permission="protected"))

        with vm.read_session(created.version_guid):
            pass
        with vm.edit_session(created.version_guid, save_edits=True) as edit_session:
            edit_moment = edit_session.start_moment

        conflicts_found, conflicts_remaining = _reconcile_and_resolve(vm, created.version_guid)
        posted = vm.post(created.version_guid, PostOptions(async_mode=False))
        applied_changes = posted.applied_changes if isinstance(posted, PostResult) else 0

        async_post = vm.post(created.version_guid, PostOptions(async_mode=True))
        job_status = (
            vm.job_status(created.version_guid, async_post.job_id).status
            if isinstance(async_post, VersionJobStatus)
            else "none"
        )
        vm.delete_version(created.version_guid)

    return BranchVersioningSummary(
        default_version_name=info.default_version_name,
        created_version_name=created.version_name,
        version_guid=created.version_guid,
        edit_start_moment=edit_moment,
        conflicts_found=conflicts_found,
        conflicts_remaining=conflicts_remaining,
        posted_changes=applied_changes,
        async_job_status=job_status,
    )


def format_summary(summary: BranchVersioningSummary) -> str:
    """Format a :class:`BranchVersioningSummary` for terminal output."""
    return "\n".join(
        [
            f"Default version: {summary.default_version_name}",
            f"Created branch: {summary.created_version_name} ({summary.version_guid})",
            f"Edit session start moment: {summary.edit_start_moment}",
            f"Conflicts inspected: {summary.conflicts_found}, remaining: {summary.conflicts_remaining}",
            f"Sync post applied changes: {summary.posted_changes}",
            f"Async post job status: {summary.async_job_status}",
        ]
    )


def main() -> int:
    """Run the offline branch versioning example."""
    print(format_summary(run_example()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
