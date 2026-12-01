"""Tests for VersionManagementClient and AsyncVersionManagementClient."""

from __future__ import annotations

import asyncio
import json
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk.errors import HonuaHttpError
from honua_sdk.models import ServiceAddress
from honua_sdk.protocols.version_management import (
    DEFAULT_VERSION_GUID,
    AlterVersionOptions,
    AsyncVersionManagementClient,
    CreateVersionOptions,
    HonuaVersionManagementError,
    PostOptions,
    PostResult,
    ReconcileOptions,
    ReconcileResult,
    VersionConflictResolution,
    VersionJobStatus,
    VersionManagementClient,
)

_GUID = "11111111-2222-3333-4444-555555555555"
_BRACED_GUID = "{11111111-2222-3333-4444-555555555555}"
_JOB_ID = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"

_SERVICE_INFO = {
    "defaultVersionName": "sde.DEFAULT",
    "defaultVersionGuid": DEFAULT_VERSION_GUID,
    "capabilities": {
        "supportsConflictDetectionByAttribute": True,
        "supportsAsyncReconcile": True,
        "supportsAsyncPost": True,
        "supportsMultipleReadersSingleWriterLocking": False,
    },
}

_VERSION_INFO = {
    "versionGuid": _BRACED_GUID,
    "versionName": "alice.field_edit",
    "owner": "alice",
    "access": "private",
    "status": "active",
    "description": "Field survey edits",
    "parentVersionGuid": DEFAULT_VERSION_GUID,
    "creationMoment": 1700000000000,
    "modifiedMoment": 1700000100000,
}

_CONFLICT_ITEM = {
    "layerId": 0,
    "objectId": 42,
    "conflictType": "attribute",
    "baseAttributes": '{"status":"open"}',
    "defaultAttributes": '{"status":"closed"}',
    "versionAttributes": '{"status":"pending"}',
    "baseGeometry": "POINT(0 0)",
    "defaultGeometry": "POINT(0 0)",
    "versionGeometry": "POINT(1 1)",
    "fieldDiffs": [{"name": "status", "base": "open", "default": "closed", "version": "pending"}],
}


def _form_dict(request: httpx.Request) -> dict[str, str]:
    parsed = parse_qs(request.content.decode("utf-8"), keep_blank_values=True)
    return {k: v[0] for k, v in parsed.items()}


def _make_router() -> tuple[list[tuple[str, str, dict[str, str]]], Any]:
    calls: list[tuple[str, str, dict[str, str]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        form = _form_dict(request) if request.method == "POST" else dict(request.url.params)
        calls.append((request.method, path, form))

        base = "/rest/services/parcels/VersionManagementServer"
        if path == base and request.method == "GET":
            return httpx.Response(200, json=_SERVICE_INFO)
        if path == f"{base}/versions" and request.method == "GET":
            return httpx.Response(200, json={"versions": [_VERSION_INFO]})
        if path == f"{base}/versionInfos" and request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "versions": [
                        {
                            "versionName": "sde.DEFAULT",
                            "versionGuid": DEFAULT_VERSION_GUID,
                            "description": "Default",
                            "creationDate": 0,
                            "modifiedDate": 0,
                            "access": "public",
                        },
                        {
                            "versionName": "alice.field_edit",
                            "versionGuid": _BRACED_GUID,
                            "description": "Field survey edits",
                            "creationDate": 1700000000000,
                            "modifiedDate": 1700000100000,
                            "access": "private",
                        },
                    ],
                },
            )
        if path == f"{base}/versions/{_GUID}" and request.method == "GET":
            return httpx.Response(200, json=_VERSION_INFO)
        if path == f"{base}/create" and request.method == "POST":
            return httpx.Response(200, json={"success": True, "versionInfo": _VERSION_INFO})
        if path in {f"{base}/delete", f"{base}/versions/{_GUID}/delete", f"{base}/versions/{_GUID}/alter"}:
            return httpx.Response(200, json={"success": True, "moment": 1700000200000})
        if path.endswith(("/startReading", "/stopReading", "/startEditing", "/stopEditing")):
            return httpx.Response(200, json={"success": True, "moment": 17})
        if path == f"{base}/versions/{_GUID}/reconcile":
            if form.get("async") == "true":
                return httpx.Response(
                    202,
                    json={
                        "success": True,
                        "jobId": _JOB_ID,
                        "kind": "reconcile",
                        "status": "running",
                        "statusUrl": f"https://example.test{base}/versions/{_GUID}/jobs/{_JOB_ID}",
                        "conflictCount": 0,
                        "autoResolvedCount": 0,
                        "canPost": False,
                    },
                )
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "hasConflicts": True,
                    "canPost": False,
                    "autoResolvedCount": 1,
                    "posted": False,
                    "appliedChanges": 0,
                    "serverGeneration": 55,
                    "conflicts": [_CONFLICT_ITEM],
                },
            )
        if path == f"{base}/versions/{_GUID}/inspectConflicts":
            return httpx.Response(200, json={"success": True, "hasConflicts": True, "conflicts": [_CONFLICT_ITEM]})
        if path == f"{base}/versions/{_GUID}/resolveConflicts":
            return httpx.Response(200, json={"success": True, "resolved": 1, "remaining": 0, "canPost": True})
        if path == f"{base}/versions/{_GUID}/post":
            if form.get("async") == "true":
                return httpx.Response(
                    202,
                    json={
                        "success": True,
                        "jobId": _JOB_ID,
                        "kind": "post",
                        "status": "pending",
                        "statusUrl": f"https://example.test{base}/versions/{_GUID}/jobs/{_JOB_ID}",
                    },
                )
            return httpx.Response(
                200,
                json={"success": True, "appliedChanges": 3, "serverGeneration": 56, "blockedByConflicts": False},
            )
        if path == f"{base}/versions/{_GUID}/jobs/{_JOB_ID}":
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "jobId": _JOB_ID,
                    "kind": "reconcile",
                    "status": "succeeded",
                    "statusUrl": f"https://example.test{base}/versions/{_GUID}/jobs/{_JOB_ID}",
                    "canPost": True,
                    "appliedChanges": 3,
                    "serverGeneration": 56,
                },
            )
        return httpx.Response(404, json={"error": {"code": 404, "message": "not found"}})

    return calls, handler


def test_sync_version_management_full_lifecycle() -> None:
    calls, handler = _make_router()
    with HonuaClient("https://example.test", transport=httpx.MockTransport(handler)) as base_client:
        vm = VersionManagementClient(base_client, "parcels")

        info = vm.service_info()
        assert info.default_version_name == "sde.DEFAULT"
        assert info.default_version_guid == DEFAULT_VERSION_GUID
        assert info.capabilities.supports_async_reconcile is True

        listed = vm.list_versions()
        assert len(listed) == 1
        assert listed[0].version_name == "alice.field_edit"

        vinfos = vm.version_infos(owner_filter="alice")
        assert vinfos.success is True
        assert len(vinfos.versions) == 2
        assert calls[-1][2]["ownerFilter"] == "alice"

        fetched = vm.get_version(_BRACED_GUID)
        assert fetched.owner == "alice"

        created = vm.create_version(CreateVersionOptions("field_edit", access_permission="protected", description="d"))
        assert created.version_guid == _BRACED_GUID
        assert calls[-1][2]["accessPermission"] == "protected"

        altered = vm.alter_version(_GUID, AlterVersionOptions(version_name="renamed", access_permission="public", description="new"))
        assert altered.success is True
        assert calls[-1][2]["versionName"] == "renamed"

        reconciled = vm.reconcile(_GUID, ReconcileOptions(conflict_resolution="lastWriteWins", with_post=False))
        assert isinstance(reconciled, ReconcileResult)
        assert reconciled.has_conflicts is True
        assert reconciled.conflicts[0].field_diffs[0].name == "status"

        inspected = vm.inspect_conflicts(_GUID)
        assert inspected.has_conflicts is True
        assert len(inspected.conflicts) == 1

        resolved = vm.resolve_conflicts(_GUID, [VersionConflictResolution(layer_id=0, object_id=42, choice="version")])
        assert resolved.can_post is True
        assert json.loads(calls[-1][2]["conflicts"]) == [{"layerId": 0, "objectId": 42, "choice": "version"}]

        posted = vm.post(_GUID)
        assert isinstance(posted, PostResult)
        assert posted.applied_changes == 3
        assert posted.server_generation == 56

        async_job = vm.reconcile(_GUID, ReconcileOptions(async_mode=True))
        assert isinstance(async_job, VersionJobStatus)
        assert async_job.is_terminal is False

        async_post = vm.post(_GUID, PostOptions(async_mode=True))
        assert isinstance(async_post, VersionJobStatus)
        assert async_post.kind == "post"

        polled = vm.job_status(_GUID, _JOB_ID)
        assert polled.status == "succeeded"
        assert polled.is_terminal is True

        assert vm.delete_version(_GUID).success is True
        assert vm.delete_version_by_name("alice.field_edit").success is True


def test_sync_context_managers_and_teardown() -> None:
    calls, handler = _make_router()
    with HonuaClient("https://example.test", transport=httpx.MockTransport(handler)) as base_client:
        vm = VersionManagementClient(base_client, "parcels")

        with vm.read_session(_BRACED_GUID) as session:
            assert session.mode == "read"
            assert session.start_moment == 17
        assert calls[-2][1].endswith("/startReading")
        assert calls[-1][1].endswith("/stopReading")

        with vm.edit_session(_GUID, save_edits=True) as session:
            assert session.mode == "edit"
            assert session.save_edits is True
        assert calls[-1][1].endswith("/stopEditing")
        assert calls[-1][2]["saveEdits"] == "true"

        with pytest.raises(RuntimeError, match="boom"):
            with vm.edit_session(_GUID, save_edits=True):
                raise RuntimeError("boom")
        assert calls[-1][1].endswith("/stopEditing")
        assert calls[-1][2]["saveEdits"] == "false"


def test_async_version_management_and_context_managers() -> None:
    calls, handler = _make_router()

    async def scenario() -> None:
        async with AsyncHonuaClient("https://example.test", transport=httpx.MockTransport(handler)) as base_client:
            vm = AsyncVersionManagementClient(base_client, "parcels")
            assert (await vm.service_info()).default_version_name == "sde.DEFAULT"
            assert len(await vm.list_versions()) == 1
            assert len((await vm.version_infos()).versions) == 2
            assert (await vm.get_version(_GUID)).owner == "alice"
            assert (await vm.create_version(CreateVersionOptions("v1"))).version_guid == _BRACED_GUID
            assert (await vm.alter_version(_GUID, AlterVersionOptions(description="ok"))).success is True
            assert (await vm.inspect_conflicts(_GUID)).has_conflicts is True
            assert (await vm.resolve_conflicts(_GUID, [VersionConflictResolution(0, 42, "default")])).resolved == 1
            assert isinstance(await vm.reconcile(_GUID), ReconcileResult)
            assert isinstance(await vm.post(_GUID), PostResult)
            assert (await vm.job_status(_GUID, _JOB_ID)).is_terminal is True
            assert (await vm.delete_version(_GUID)).success is True
            assert (await vm.delete_version_by_name("alice.v1")).success is True

            async with vm.read_session(_GUID) as read_sess:
                assert read_sess.mode == "read"
            assert calls[-1][1].endswith("/stopReading")

            async with vm.edit_session(_GUID, save_edits=False) as edit_sess:
                assert edit_sess.save_edits is False
            assert calls[-1][2]["saveEdits"] == "false"

            with pytest.raises(ValueError, match="abort"):
                async with vm.edit_session(_GUID, save_edits=True):
                    raise ValueError("abort")
            assert calls[-1][2]["saveEdits"] == "false"

    asyncio.run(scenario())


def test_version_management_validation_and_http_errors() -> None:
    def err_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(409, json={"error": {"code": 409, "message": "Version locked"}})

    with HonuaClient("https://example.test", transport=httpx.MockTransport(err_handler)) as base_client:
        with pytest.raises(HonuaVersionManagementError):
            VersionManagementClient(base_client, "   ")

        vm = VersionManagementClient(
            base_client,
            ServiceAddress("https://example.test/rest/services/parcels/VersionManagementServer"),
        )
        with pytest.raises(HonuaVersionManagementError):
            vm.get_version("not-a-guid")
        with pytest.raises(HonuaVersionManagementError):
            vm.create_version(CreateVersionOptions("   "))
        with pytest.raises(HonuaVersionManagementError):
            vm.create_version(CreateVersionOptions("v1", access_permission="invalid"))  # type: ignore[arg-type]
        with pytest.raises(HonuaVersionManagementError):
            vm.alter_version(_GUID, AlterVersionOptions(version_name=" "))
        with pytest.raises(HonuaVersionManagementError):
            vm.alter_version(_GUID, AlterVersionOptions(access_permission="bad"))  # type: ignore[arg-type]
        with pytest.raises(HonuaVersionManagementError):
            vm.reconcile(_GUID, ReconcileOptions(conflict_resolution="bad"))  # type: ignore[arg-type]
        with pytest.raises(HonuaVersionManagementError):
            vm.reconcile(_GUID, ReconcileOptions(conflict_detection="bad"))  # type: ignore[arg-type]
        with pytest.raises(HonuaVersionManagementError):
            vm.resolve_conflicts(_GUID, [])
        with pytest.raises(HonuaVersionManagementError):
            vm.resolve_conflicts(_GUID, [VersionConflictResolution(0, 1, "bad")])  # type: ignore[arg-type]
        with pytest.raises(HonuaVersionManagementError):
            vm.delete_version_by_name("   ")
        with pytest.raises(HonuaHttpError) as exc_info:
            vm.start_editing(_GUID)
        assert exc_info.value.status_code == 409
