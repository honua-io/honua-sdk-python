---
type: guide
title: "Sync offline replicas with ReplicaSyncClient and LocalReplicaStore"
description: "Create, synchronize, queue offline edits, resolve conflicts, and page gRPC replica snapshots with SQLite persistence."
resource: "https://pypi.org/project/honua-sdk/"
tags: [offline-sync, replica-sync, sqlite, grpc, protocols]
---
# Offline Replica Sync and `LocalReplicaStore`

> **Native application path:** [gRPC for live data and edits; PMTiles, GeoParquet and COG through the CDN](native-data-paths.md). Use `ReplicaSyncClient` with `LocalReplicaStore` for disconnected field workflows that combine resumable gRPC snapshot pagination or GeoServices FeatureServer replica synchronization with durable local SQLite storage.

`honua_sdk.protocols.replica_sync` pairs REST and gRPC replica synchronization
(`ReplicaSyncClient` / `AsyncReplicaSyncClient`) with a zero-dependency SQLite store
(`LocalReplicaStore`, using WAL mode for on-disk databases) that tracks replica generation
cursors, cached features, queued offline edits, and unresolved sync conflicts.

## Create a replica and persist locally

Pass a `LocalReplicaStore` into `create_replica()`, `pull_changes()`, `push_edits()`, and
`unregister_replica()` to keep the local SQLite database and server generation cursors in sync
atomically:

```python
from pathlib import Path

from honua_sdk import HonuaClient
from honua_sdk.protocols.replica_sync import (
    CreateReplicaOptions,
    LocalReplicaStore,
    ReplicaSyncClient,
)

with (
    HonuaClient("https://your-honua-server.com", api_key="<api-key>") as client,
    LocalReplicaStore(Path("field_cache.sqlite")) as store,
):
    sync = ReplicaSyncClient(client, "field_ops")

    created = sync.create_replica(
        CreateReplicaOptions(
            replica_name="tablet-north-1",
            layers=[0],
            sync_model="perReplica",
            replica_sr=4326,
        ),
        store=store,
    )
    assert created.replica_id is not None

    cached = store.list_features(created.replica_id, layer_id=0)
    print(f"Cached {len(cached)} features at serverGen={created.server_gen}")
```

## Queue offline edits, push, and handle conflicts

While disconnected, enqueue adds, updates, and deletes in FIFO order with `store.queue_edit()`.
When connectivity returns, `push_edits()` uploads them through `synchronizeReplica`, one layer per
request, persists any server-reported conflicts into SQLite, and clears uploaded edits from the
queue on success:

```python
from honua_sdk import HonuaClient
from honua_sdk.protocols.replica_sync import (
    LocalConflictResolution,
    LocalEditDraft,
    LocalReplicaStore,
    ReplicaSyncClient,
)

replica_id = "rep-1"

with (
    HonuaClient("https://your-honua-server.com", api_key="<api-key>") as client,
    LocalReplicaStore("field_cache.sqlite") as store,
):
    sync = ReplicaSyncClient(client, "field_ops")

    store.queue_edit(
        replica_id,
        LocalEditDraft(
            layer_id=0,
            operation="update",
            object_id=1,
            payload={"attributes": {"OBJECTID": 1, "status": "inspected"}},
        ),
    )

    upload = sync.push_edits(replica_id, store=store)
    print("Applied updates:", upload.applied_updates)

    for conflict in store.list_conflicts(replica_id, status="open"):
        store.resolve_conflict(
            replica_id,
            LocalConflictResolution(
                layer_id=conflict.layer_id,
                object_id=conflict.object_id,
                resolution="keep_server",
            ),
        )

    download = sync.pull_changes(replica_id, store=store)
    print("Downloaded deltas at serverGen:", download.server_gen)
```

### When a reply is lost

Each upload request and its idempotency key are stored in the SQLite file before the request is
sent. If the connection drops, or the server answers with a timeout, a conflict, a rate limit or a
server error, the outcome is unknown: `push_edits()` raises, the edits stay queued, and the next
`push_edits()` sends the identical request with the same key, also after a restart. The server
applies it once. It remembers a key for 24 hours, so push again within that time.

If the server refuses the request, `push_edits()` raises and the edits return to the queue, where
you can discard them with `clear_pending_edits()`.

For full control over bidirectional sync, conflict policy (`"lastWriteWins"` or
`"manualReview"`), or idempotency keys, call `sync.synchronize(SynchronizeReplicaOptions(...), store=store)`.
Use `sync.extract_changes(ExtractChangesOptions(...))` to inspect deltas without mutating a
local store.

## Resumable gRPC `DownloadReplicaPage` sync

For native high-throughput snapshot and delta downloads over gRPC
(`/geospatial.v1.FeatureService/DownloadReplicaPage`), `sync_grpc_replica()` drains pages into
`LocalReplicaStore` and persists both `checkpoint` and `page_token` after every page so an
interrupted download resumes automatically:

```python
import grpc

from honua_sdk import HonuaClient
from honua_sdk.protocols.replica_sync import (
    LocalReplicaStore,
    ReplicaGrpcOptions,
    ReplicaGrpcSyncOptions,
    ReplicaSyncClient,
)

with (
    HonuaClient("https://your-honua-server.com") as client,
    LocalReplicaStore("grpc_cache.sqlite") as store,
    grpc.secure_channel("your-honua-server.com:443", grpc.ssl_channel_credentials()) as channel,
):
    sync = ReplicaSyncClient(client, "field_ops")
    state = sync.sync_grpc_replica(
        store,
        channel,
        ReplicaGrpcSyncOptions(
            layer_id=0,
            page_size=250,
            grpc_options=ReplicaGrpcOptions(
                metadata=[("x-api-key", "<api-key>")],
                timeout=30.0,
            ),
        ),
    )
    print("Synced checkpoint:", state.checkpoint, "features:", len(store.list_features(state.replica_id, 0)))
```

Call `sync.download_replica_page(ReplicaPageRequest(...), channel)` directly when you need
single-page control. `AsyncReplicaSyncClient` exposes the same REST and gRPC methods as
coroutines for `AsyncHonuaClient` and `grpc.aio` channels.

## Runnable example

Run the offline REST + SQLite + gRPC replica walkthrough with zero external server required:

```bash
python examples/offline_replica_sync.py
```

See [`examples/offline_replica_sync.py`](https://github.com/honua-io/honua-sdk-python/blob/trunk/examples/offline_replica_sync.py).
