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

_BASE = "/rest/services/parcels/VersionManagementServer"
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

_VERSION_INFOS_BODY = {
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

_STATIC_RESPONSES: dict[tuple[str, str], dict[str, Any]] = {
    ("GET", _BASE): _SERVICE_INFO,
    ("GET", f"{_BASE}/versions"): {"versions": [_VERSION_INFO]},
    ("GET", f"{_BASE}/versionInfos"): _VERSION_INFOS_BODY,
    ("GET", f"{_BASE}/versions/{_GUID}"): _VERSION_INFO,
    ("POST", f"{_BASE}/create"): {"success": True, "versionInfo": _VERSION_INFO},
    ("POST", f"{_BASE}/delete"): {"success": True, "moment": 1700000200000},
    ("POST", f"{_BASE}/versions/{_GUID}/delete"): {"success": True, "moment": 1700000200000},
    ("POST", f"{_BASE}/versions/{_GUID}/alter"): {"success": True, "moment": 1700000200000},
    ("GET", f"{_BASE}/versions/{_GUID}/inspectConflicts"): {
        "success": True,
        "hasConflicts": True,
        "conflicts": [_CONFLICT_ITEM],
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
        "kind": "reconcile",
        "status": "succeeded",
        "statusUrl": f"https://example.test{_BASE}/versions/{_GUID}/jobs/{_JOB_ID}",
        "canPost": True,
        "appliedChanges": 3,
        "serverGeneration": 56,
    },
}


def _form_dict(request: httpx.Request) -> dict[str, str]:
    parsed = parse_qs(request.content.decode("utf-8"), keep_blank_values=True)
    return {k: v[0] for k, v in parsed.items()}


def _dispatch_vm(method: str, path: str, form: dict[str, str]) -> httpx.Response:
    static_body = _STATIC_RESPONSES.get((method, path))
    if static_body is not None:
        return httpx.Response(200, json=static_body)
    if path.endswith(("/startReading", "/stopReading", "/startEditing", "/stopEditing")):
        return httpx.Response(200, json={"success": True, "moment": 17})
    if path == f"{_BASE}/versions/{_GUID}/reconcile":
        if form.get("async") == "true":
            return httpx.Response(
                202,
                json={
                    "success": True,
                    "jobId": _JOB_ID,
                    "kind": "reconcile",
                    "status": "running",
                    "statusUrl": f"https://example.test{_BASE}/versions/{_GUID}/jobs/{_JOB_ID}",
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
    if path == f"{_BASE}/versions/{_GUID}/post":
        if form.get("async") == "true":
            return httpx.Response(
                202,
                json={
                    "success": True,
                    "jobId": _JOB_ID,
                    "kind": "post",
                    "status": "pending",
                    "statusUrl": f"https://example.test{_BASE}/versions/{_GUID}/jobs/{_JOB_ID}",
                },
            )
        return httpx.Response(
            200, json={"success": True, "appliedChanges": 3, "serverGeneration": 56, "blockedByConflicts": False}
        )
    return httpx.Response(404, json={"error": {"code": 404, "message": "not found"}})


def _make_router() -> tuple[list[tuple[str, str, dict[str, str]]], Any]:
    calls: list[tuple[str, str, dict[str, str]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        form = _form_dict(request) if request.method == "POST" else dict(request.url.params)
        calls.append((request.method, request.url.path, form))
        return _dispatch_vm(request.method, request.url.path, form)

    return calls, handler


def test_sync_version_crud_and_discovery() -> None:
    calls, handler = _make_router()
    with HonuaClient("https://example.test", transport=httpx.MockTransport(handler)) as base_client:
        vm = VersionManagementClient(base_client, "parcels")
        info = vm.service_info()
        assert info.default_version_name == "sde.DEFAULT"
        assert info.default_version_guid == DEFAULT_VERSION_GUID
        assert info.capabilities.supports_async_reconcile is True

        assert vm.list_versions()[0].version_name == "alice.field_edit"
        vinfos = vm.version_infos(owner_filter="alice")
        assert len(vinfos.versions) == 2
        assert calls[-1][2]["ownerFilter"] == "alice"

        assert vm.get_version(_BRACED_GUID).owner == "alice"
        created = vm.create_version(CreateVersionOptions("field_edit", access_permission="protected", description="d"))
        assert created.version_guid == _BRACED_GUID
        assert calls[-1][2]["accessPermission"] == "protected"

        altered = vm.alter_version(_GUID, AlterVersionOptions(version_name="renamed", access_permission="public", description="new"))
        assert altered.success is True
        assert calls[-1][2]["versionName"] == "renamed"
        assert vm.delete_version(_GUID).success is True
        assert vm.delete_version_by_name("alice.field_edit").success is True


def test_sync_reconcile_conflicts_post_and_jobs() -> None:
    calls, handler = _make_router()
    with HonuaClient("https://example.test", transport=httpx.MockTransport(handler)) as base_client:
        vm = VersionManagementClient(base_client, "parcels")
        reconciled = vm.reconcile(_GUID, ReconcileOptions(conflict_resolution="lastWriteWins", with_post=False))
        assert isinstance(reconciled, ReconcileResult)
        assert reconciled.has_conflicts is True
        assert reconciled.conflicts[0].field_diffs[0].name == "status"

        assert vm.inspect_conflicts(_GUID).has_conflicts is True
        resolved = vm.resolve_conflicts(_GUID, [VersionConflictResolution(layer_id=0, object_id=42, choice="version")])
        assert resolved.can_post is True
        assert json.loads(calls[-1][2]["conflicts"]) == [{"layerId": 0, "objectId": 42, "choice": "version"}]

        posted = vm.post(_GUID)
        assert isinstance(posted, PostResult)
        assert posted.applied_changes == 3

        async_job = vm.reconcile(_GUID, ReconcileOptions(async_mode=True))
        assert isinstance(async_job, VersionJobStatus)
        assert async_job.is_terminal is False
        assert isinstance(vm.post(_GUID, PostOptions(async_mode=True)), VersionJobStatus)
        assert vm.job_status(_GUID, _JOB_ID).is_terminal is True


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
        assert calls[-1][2]["saveEdits"] == "true"

        with pytest.raises(RuntimeError, match="boom"):
            with vm.edit_session(_GUID, save_edits=True):
                raise RuntimeError("boom")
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
    transport = httpx.MockTransport(lambda _: httpx.Response(409, json={"error": {"code": 409, "message": "Locked"}}))
    with HonuaClient("https://example.test", transport=transport) as base_client:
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


def _answers(saved: Any, started: Any = None) -> Any:
    def answer(request: httpx.Request) -> httpx.Response:
        refused = {"success": False, "moment": 1700000200000}
        accepted = {"success": True, "moment": 1700000200000}
        is_start = request.url.path.rsplit("/", 1)[-1].startswith("start")
        return httpx.Response(200, json=refused if (started if is_start else saved) == "refused" else accepted)

    return httpx.MockTransport(answer)


def test_an_edit_session_raises_when_the_server_did_not_save() -> None:
    with HonuaClient("https://example.test", transport=_answers("refused")) as client:
        vm = client.version_management("svc")
        with pytest.raises(HonuaVersionManagementError, match="did not save the edits"):
            with vm.edit_session(_GUID):
                pass
        with pytest.raises(KeyError):
            with vm.edit_session(_GUID):
                raise KeyError("of the caller")


@pytest.mark.parametrize("session", ["edit_session", "read_session"])
def test_a_session_that_the_server_did_not_start_runs_nothing(session: str) -> None:
    with HonuaClient("https://example.test", transport=_answers("accepted", "refused")) as client:
        with pytest.raises(HonuaVersionManagementError, match="did not start"):
            with getattr(client.version_management("svc"), session)(_GUID):
                pytest.fail("the session was entered")


@pytest.mark.anyio
async def test_an_async_edit_session_raises_when_the_server_did_not_save() -> None:
    async with AsyncHonuaClient("https://example.test", transport=_answers("refused")) as client:
        with pytest.raises(HonuaVersionManagementError, match="did not save the edits"):
            async with client.version_management("svc").edit_session(_GUID):
                pass
