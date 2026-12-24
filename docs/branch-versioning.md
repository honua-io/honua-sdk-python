---
type: guide
title: "Manage branch versions with VersionManagementClient"
description: "Create, inspect, edit, reconcile, resolve conflicts, and post branch versions using VersionManagementClient and AsyncVersionManagementClient."
resource: "https://pypi.org/project/honua-sdk/"
tags: [versioning, branch-versioning, editing, protocols]
---
# Branch Versioning (`VersionManagementServer`)

> **Native application path:** [gRPC for live data and edits; PMTiles, GeoParquet and COG through the CDN](native-data-paths.md). Use `VersionManagementClient` when coordinating multi-user branch-versioned edits on a GeoServices `VersionManagementServer` endpoint.

`honua_sdk.protocols.version_management` provides synchronous (`VersionManagementClient`) and
asynchronous (`AsyncVersionManagementClient`) clients for branch version lifecycle, session
locking, conflict inspection, manual conflict resolution, and posting changes to `DEFAULT`.

## Discover capabilities and list versions

Bind `VersionManagementClient` to an existing `HonuaClient` and service identifier (or a
`ServiceAddress`):

```python
from honua_sdk import HonuaClient
from honua_sdk.protocols.version_management import (
    AlterVersionOptions,
    CreateVersionOptions,
    VersionManagementClient,
)

with HonuaClient("https://your-honua-server.com", api_key="<api-key>") as client:
    vm = VersionManagementClient(client, "parcels")

    info = vm.service_info()
    print(info.default_version_name, info.capabilities.supports_async_reconcile)

    created = vm.create_version(
        CreateVersionOptions(
            version_name="field_survey_2026",
            access_permission="private",
            description="Field survey updates",
        )
    )
    vm.alter_version(
        created.version_guid,
        AlterVersionOptions(access_permission="protected", description="Ready for QA"),
    )

    for version in vm.list_versions():
        print(version.version_guid, version.version_name, version.access)
```

Use `vm.version_infos(owner_filter="alice")` for the compact `/versionInfos` listing, or
`vm.get_version(version_guid)` to fetch metadata for a single version.

## Managed read and edit sessions

Use the `read_session()` and `edit_session()` context managers so `stopReading` and
`stopEditing` always run on exit. If an exception escapes an `edit_session()` block, the client
automatically passes `save_edits=False` to discard uncommitted branch edits. If the server does not
start the session, or does not save the edits, the context manager raises
`HonuaVersionManagementError`:

```python
from honua_sdk import HonuaClient
from honua_sdk.protocols.version_management import VersionManagementClient

version_guid = "{11111111-2222-3333-4444-555555555555}"

with HonuaClient("https://your-honua-server.com", api_key="<api-key>") as client:
    vm = VersionManagementClient(client, "parcels")

    with vm.read_session(version_guid) as read_ctx:
        print("Reading at moment:", read_ctx.start_moment)

    with vm.edit_session(version_guid, save_edits=True) as edit_ctx:
        print("Editing at moment:", edit_ctx.start_moment)
        # Issue layer edits against the branch version here; exits with saveEdits=true
```

Manual `start_reading()` / `stop_reading()` and `start_editing()` / `stop_editing(version_guid, StopEditingOptions(save_edits=False))` methods are also available when session lifetimes span separate requests.

## Reconcile, inspect conflicts, resolve, and post

Reconciling compares the branch against `DEFAULT` and returns either a synchronous
`ReconcileResult` or an asynchronous `VersionJobStatus` handle when `async_mode=True`. When
conflicts remain unresolved, inspect them, submit explicit `VersionConflictResolution` choices
(`"version"`, `"default"`, or `"base"`), and then post:

```python
from honua_sdk import HonuaClient
from honua_sdk.protocols.version_management import (
    PostOptions,
    PostResult,
    ReconcileOptions,
    ReconcileResult,
    VersionConflictResolution,
    VersionManagementClient,
)

version_guid = "{11111111-2222-3333-4444-555555555555}"

with HonuaClient("https://your-honua-server.com", api_key="<api-key>") as client:
    vm = VersionManagementClient(client, "parcels")

    reconcile_outcome = vm.reconcile(
        version_guid,
        ReconcileOptions(
            conflict_resolution="none",
            conflict_detection="byAttribute",
            abort_if_conflicts=False,
        ),
    )

    if isinstance(reconcile_outcome, ReconcileResult) and reconcile_outcome.has_conflicts:
        pending = vm.inspect_conflicts(version_guid)
        resolutions = [
            VersionConflictResolution(
                layer_id=conflict.layer_id,
                object_id=conflict.object_id,
                choice="version",
            )
            for conflict in pending.conflicts
        ]
        resolved = vm.resolve_conflicts(version_guid, resolutions)
        print("Remaining conflicts:", resolved.remaining, "can_post:", resolved.can_post)

    posted = vm.post(version_guid, PostOptions(async_mode=False))
    if isinstance(posted, PostResult):
        print("Applied changes:", posted.applied_changes, "generation:", posted.server_generation)
```

For large branches, pass `ReconcileOptions(async_mode=True)` or `PostOptions(async_mode=True)`
and poll `vm.job_status(version_guid, job.job_id)` until `status.is_terminal` is `True`.

## Asynchronous usage

`AsyncVersionManagementClient` mirrors every method and context manager on `AsyncHonuaClient`:

```python
import asyncio

from honua_sdk import AsyncHonuaClient
from honua_sdk.protocols.version_management import (
    AsyncVersionManagementClient,
    ReconcileOptions,
)


async def reconcile_branch(version_guid: str) -> None:
    async with AsyncHonuaClient("https://your-honua-server.com", api_key="<api-key>") as client:
        vm = AsyncVersionManagementClient(client, "parcels")
        async with vm.edit_session(version_guid) as session:
            print("Async edit moment:", session.start_moment)
        result = await vm.reconcile(version_guid, ReconcileOptions(with_post=True))
        print(result)


asyncio.run(reconcile_branch("{11111111-2222-3333-4444-555555555555}"))
```

## Runnable example

Run the self-contained, mock-transport walkthrough with zero external server required:

```bash
python examples/branch_versioning.py
```

See [`examples/branch_versioning.py`](https://github.com/honua-io/honua-sdk-python/blob/trunk/examples/branch_versioning.py).
