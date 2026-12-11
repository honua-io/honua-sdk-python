"""Branch versioning, offline replica sync, and realtime feature stream cases.

Every stateful case creates its own version, replica, or stream session and removes it.
"""
from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any
import uuid

from scripts._conformance_surfaces import build_cases, SurfaceCase, require

if TYPE_CHECKING:
    from honua_sdk import HonuaClient
    from scripts._conformance import ConformanceTarget, FixtureBundle

_DEFAULT_VERSION = "sde.DEFAULT"


@contextmanager
def _scratch_version(client: HonuaClient, target: ConformanceTarget) -> Iterator[Any]:
    from honua_sdk.protocols import CreateVersionOptions

    versions = client.version_management(target.service_id)
    created = versions.create_version(CreateVersionOptions(version_name=f"cert_{uuid.uuid4().hex[:12]}"))
    require(created.version_guid and created.status == "active", "create_version returned no active version")
    try:
        yield created
    finally:
        versions.delete_version(created.version_guid)


def _vm_service_info(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    info = client.version_management(target.service_id).service_info()
    require(info.default_version_name == _DEFAULT_VERSION and info.default_version_guid, "no default version")
    return {"default_version": info.default_version_name}


def _vm_create(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    from honua_sdk.protocols import CreateVersionOptions

    versions = client.version_management(target.service_id)
    name = f"cert_{uuid.uuid4().hex[:12]}"
    created = versions.create_version(CreateVersionOptions(version_name=name))
    try:
        require(created.version_name.endswith(name) and created.status == "active", "created version differs")
        return {"version_name": created.version_name, "access": created.access}
    finally:
        versions.delete_version(created.version_guid)


def _vm_get(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    with _scratch_version(client, target) as created:
        fetched = client.version_management(target.service_id).get_version(created.version_guid)
        require(fetched.version_guid == created.version_guid, "get_version returned another version")
        return {"version_name": fetched.version_name}


def _vm_list(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    with _scratch_version(client, target) as created:
        listed = client.version_management(target.service_id).list_versions()
        guids = [version.version_guid for version in listed]
        require(created.version_guid in guids, "list_versions omits the version just created")
        return {"version_count": len(guids)}


def _vm_reconcile(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    with _scratch_version(client, target) as created:
        from honua_sdk.protocols import ReconcileResult

        result = client.version_management(target.service_id).reconcile(created.version_guid)
        require(isinstance(result, ReconcileResult), "reconcile answered with a job, not a result")
        assert isinstance(result, ReconcileResult)
        require(result.success and not result.has_conflicts and result.can_post, "clean reconcile did not succeed")
        return {"can_post": result.can_post}


def _vm_post(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    with _scratch_version(client, target) as created:
        versions = client.version_management(target.service_id)
        versions.reconcile(created.version_guid)
        result = versions.post(created.version_guid)
        require(result.success and not result.blocked_by_conflicts, "post of a reconciled version failed")
        return {"server_generation": result.server_generation}


def _vm_delete(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    from honua_sdk.protocols import CreateVersionOptions

    versions = client.version_management(target.service_id)
    created = versions.create_version(CreateVersionOptions(version_name=f"cert_{uuid.uuid4().hex[:12]}"))
    deleted = versions.delete_version(created.version_guid)
    require(deleted.success, "delete_version did not succeed")
    remaining = [version.version_guid for version in versions.list_versions()]
    require(created.version_guid not in remaining, "deleted version is still listed")
    return {"moment": deleted.moment}


@contextmanager
def _scratch_replica(client: HonuaClient, target: ConformanceTarget) -> Iterator[Any]:
    from honua_sdk.protocols import CreateReplicaOptions

    replicas = client.replica_sync(target.service_id)
    created = replicas.create_replica(
        CreateReplicaOptions(replica_name=f"cert-{uuid.uuid4().hex[:12]}", layers=[target.layer_id]))
    require(created.replica_id and created.layers, "create_replica returned no replica")
    try:
        yield created
    finally:
        replicas.unregister_replica(created.replica_id)


def _rs_create(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    with _scratch_replica(client, target) as created:
        require(created.sync_model == "perReplica" and created.server_gen > 0, "replica lacks a server generation")
        return {"server_gen": created.server_gen, "layers": len(created.layers)}


def _rs_extract(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    from honua_sdk.protocols import ExtractChangesOptions

    with _scratch_replica(client, target) as created:
        changes = client.replica_sync(target.service_id).extract_changes(
            ExtractChangesOptions(replica_id=created.replica_id, layers=[target.layer_id]))
        require(changes.success and changes.replica_id == created.replica_id, "extract_changes did not succeed")
        return {"server_gen": changes.server_gen}


def _rs_synchronize(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    from honua_sdk.protocols import SynchronizeReplicaOptions

    with _scratch_replica(client, target) as created:
        result = client.replica_sync(target.service_id).synchronize(
            SynchronizeReplicaOptions(replica_id=created.replica_id))
        require(result.success and result.replica_id == created.replica_id, "synchronize did not succeed")
        return {"sync_direction": result.sync_direction, "server_gen": result.server_gen}


def _rs_unregister(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    from honua_sdk.protocols import CreateReplicaOptions

    replicas = client.replica_sync(target.service_id)
    created = replicas.create_replica(
        CreateReplicaOptions(replica_name=f"cert-{uuid.uuid4().hex[:12]}", layers=[target.layer_id]))
    require(replicas.unregister_replica(created.replica_id) is True, "unregister_replica did not confirm")
    remaining = [replica.replica_id for replica in replicas.list_replicas()]
    require(created.replica_id not in remaining, "unregistered replica is still listed")
    return {"replica_id": created.replica_id}


def _stream_session(target: ConformanceTarget, action: Callable[[Any], Any]) -> Any:
    from honua_sdk import AsyncHonuaClient

    async def run() -> Any:
        async with AsyncHonuaClient(target.base_url, api_key=target.api_key) as client:
            stream = client.feature_stream()
            await asyncio.wait_for(stream.connect(), 20)
            try:
                return await asyncio.wait_for(action(stream), 20)
            finally:
                await stream.close()

    return asyncio.run(run())


def _layer_filter(target: ConformanceTarget) -> Any:
    from honua_sdk.realtime import SubscriptionFilter

    return SubscriptionFilter(service_id=target.service_id, layer_ids=(target.layer_id,))


def _rt_capabilities(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    capabilities = _stream_session(target, lambda stream: stream.get_capabilities())
    require(capabilities.enabled and capabilities.transports, "feature stream is not enabled")
    return {"modes": list(capabilities.modes), "filter_families": list(capabilities.filter_families)}


def _rt_subscribe(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    async def subscribe(stream: Any) -> str:
        subscription_id = await stream.subscribe(_layer_filter(target))
        await stream.unsubscribe(subscription_id)
        return str(subscription_id)

    subscription_id = _stream_session(target, subscribe)
    require(subscription_id.strip(), "subscribe returned an empty subscription id")
    return {"subscription_id_length": len(subscription_id)}


def _rt_unsubscribe(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    async def unsubscribe(stream: Any) -> bool:
        subscription_id = await stream.subscribe(_layer_filter(target))
        await stream.unsubscribe(subscription_id)
        await stream.ping()
        return True

    require(_stream_session(target, unsubscribe), "unsubscribe did not leave a live session")
    return {"session_alive_after_unsubscribe": True}


_VMS = "/rest/services/{service}/VersionManagementServer"
_RS = "/rest/services/{service}/FeatureServer"
_STREAM = "/api/v1/streaming/features"
CASES: tuple[SurfaceCase, ...] = build_cases("metadata", (
    ("geoservices-version-management", "service-info", _vm_service_info, "version_management(...).service_info", _VMS),
    ("geoservices-version-management", "create-version", _vm_create,
     "version_management(...).create_version", _VMS + "/create"),
    ("geoservices-version-management", "get-version", _vm_get,
     "version_management(...).get_version", _VMS + "/versions"),
    ("geoservices-version-management", "list-versions", _vm_list,
     "version_management(...).list_versions", _VMS + "/versionInfos"),
    ("geoservices-version-management", "reconcile", _vm_reconcile,
     "version_management(...).reconcile", _VMS + "/versions/reconcile"),
    ("geoservices-version-management", "post", _vm_post, "version_management(...).post", _VMS + "/versions/post"),
    ("geoservices-version-management", "delete-version", _vm_delete,
     "version_management(...).delete_version", _VMS + "/delete"),
    ("geoservices-replica-sync", "create-replica", _rs_create,
     "replica_sync(...).create_replica", _RS + "/createReplica", "feature_replica_delta"),
    ("geoservices-replica-sync", "extract-changes", _rs_extract,
     "replica_sync(...).extract_changes", _RS + "/extractChanges", "feature_replica_delta"),
    ("geoservices-replica-sync", "synchronize", _rs_synchronize,
     "replica_sync(...).synchronize", _RS + "/synchronizeReplica", "feature_replica_delta"),
    ("geoservices-replica-sync", "unregister-replica", _rs_unregister,
     "replica_sync(...).unregister_replica", _RS + "/unRegisterReplica", "feature_replica_delta"),
    ("realtime", "capabilities", _rt_capabilities, "feature_stream().get_capabilities", _STREAM),
    ("realtime", "subscribe", _rt_subscribe, "feature_stream().subscribe", _STREAM),
    ("realtime", "unsubscribe", _rt_unsubscribe, "feature_stream().unsubscribe", _STREAM),
))
