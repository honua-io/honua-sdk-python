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

A new store file, with its `-wal` and `-shm` companions, is readable only by the user who creates
it. On Windows it takes the permissions of its folder, and a file that already exists keeps its
own. The file is not encrypted: anyone who can read it, a backup of it or the disk sees the
features and the queued edits. Keep replicas of sensitive data on an encrypted disk.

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

A server can cut the first copy of a large layer short. `created.exceeded_transfer_limit` is then
`True`, and `store.get_replica(created.replica_id).is_partial` stays `True` until a `pull_changes()`
has delivered the features that are missing.

## Queue offline edits, push, and handle conflicts

While disconnected, enqueue adds, updates, and deletes in FIFO order with `store.queue_edit()`.
When connectivity returns, `push_edits()` uploads them through `synchronizeReplica`, one layer and
at most 500 edits per request, persists any server-reported conflicts into SQLite, and clears the
edits that the server applied from the queue:

```python
from honua_sdk import HonuaClient
from honua_sdk.protocols.replica_sync import (
    LocalConflictResolution,
    LocalEditDraft,
    LocalReplicaStore,
    ReplicaSyncClient,
)

replica_id = "rep-field-1"  # created.replica_id of the download above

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
            payload={"attributes": {"status": "inspected"}},
        ),
    )

    upload = sync.push_edits(replica_id, store=store, conflict_handling="manualReview")
    print("Applied updates:", upload.applied_updates)
    for edit in upload.rejected_edits:
        print("Not applied:", edit.operation, edit.object_id, edit.payload, edit.rejection)
    download = sync.pull_changes(replica_id, store=store)
    print("Downloaded deltas at serverGen:", download.server_gen)

    for conflict in store.list_conflicts(replica_id, status="open"):
        print("This replica:", conflict.client_edit)
        print("The server:", "deleted" if conflict.server_deleted else conflict.server_feature)
        store.resolve_conflict(
            replica_id,
            LocalConflictResolution(
                layer_id=conflict.layer_id,
                object_id=conflict.object_id,
                resolution="keep_client",
            ),
        )
    sync.push_edits(replica_id, store=store, conflict_handling="manualReview")
```

`queue_edit()` refuses an edit that the server could never apply: an update or delete without an
object ID, or an add or update without attributes or a geometry. An update with `"geometry": None`
removes the geometry; without the key, the geometry stays as it is. To change a feature that you
added offline, give the add a negative `object_id` and use the same number in the later edits. The
SDK replaces it with the server's object ID after the add. Edits of one feature reach the server in
the order you queued them.

If the server accepts fewer edits in one request, `push_edits()` reads the limit from the refusal
and sends smaller requests. Each request is applied completely or not at all, but a push of several
requests can stop between them. The edits that were not sent stay queued for the next push. Edits
that you pass to `push_edits(edits=...)` are not split.

A replica holds its geometries in `replica_sr`, or in the system of each layer when you do not set it.
Each cached geometry states that system, and so does each queued one, so an edit stays in place when
the replica and the layer use different systems. A queued geometry without a `spatialReference` is in
the system of the feature that it changes, or of the replica. GeoJSON is longitude and latitude.
A store from an earlier release did not record `replica_sr`. Its geometries without a
`spatialReference` are not sent: create the replica again.

The local rows change when the server has applied a queued edit. The server does not send your own
edits back, so values that it computes itself, such as an edit date, arrive only with the next change
that someone else makes to the feature. Edits that you pass to `push_edits(edits=...)` do not change
the local rows.

### When you no longer need a replica

`unregister_replica(replica_id, store=store)` removes the replica from the server and then from the
store. It returns nothing. If the server refuses, or its reply does not confirm the removal, the call
raises `HonuaResponseError` or the error for the reported code, and the local copy stays.

### When the server and the replica changed the same feature

By default (`conflict_handling="lastWriteWins"`) the server applies your edit over its own change.
With `conflict_handling="manualReview"` it does not apply your edit: the edit stays in the queue
and the store records a conflict that carries both sides.

`pull_changes()` also finds such changes. When it downloads a change to a feature that has an edit
in the queue, it opens the conflict at once, with both sides. A later push with `"manualReview"`
does not send the edit until you choose. A push with `"lastWriteWins"` sends it, and the conflict
stays open with `applied=True`, so that you can see what the edit replaced. If that push repeated an
upload whose reply was lost, the change may have come after the edit instead: the next
`pull_changes()` delivers the row that the server holds. Edits that you pass to
`push_edits(edits=...)` are not compared with earlier downloads.

The server takes a change as delivered once it has sent it, also when the reply is lost. So after a
pull that did not finish, a push of the queue with `"manualReview"` raises `HonuaReplicaSyncError` until a
later pull finishes, also when it repeats an upload whose reply was lost. The same goes for the push
after a repeated upload, if a pull delivered other changes in between, and for the first push from
a store file of an earlier release. Edits that were queued before that release's last pull are not
compared with it. A push that holds only new features, and one with
`"lastWriteWins"`, is sent anyway.

- `conflict.client_edit` is the edit that you queued.
- `conflict.server_feature` holds the `attributes` and `geometry` of the server's row. The next
  `pull_changes()` delivers it, if an earlier one has not. Until then `conflict.server_deleted` is `None`; afterwards it says
  whether the server has deleted the feature.

Then choose with `store.resolve_conflict()`:

- `keep_client` queues your edit again. The next push applies it over the server's row. Pull before
  you choose it, because the server refuses an edit that is based on an older row.
- `keep_server` discards your edit. The local row is then the server's row.

Later edits of the same feature wait in the queue until you choose, and go the same way. If you send
the edit again with `requeue_edits()` instead, the conflict is resolved once the server applies it.
When a pull changes a feature of an upload whose reply was lost, a push with `"manualReview"` does not
repeat that upload, and neither does any push after you have chosen a side. Its updates of other
features go out again. Its other edits get an `outcome_unknown`, because the server may have applied
them: requeueing such an add creates the feature a second time, and discarding it leaves the feature
out of your copy.

An edit with an `outcome_unknown` takes part in the choice. `keep_client` sends it again.
`keep_server` discards it if a pull has delivered the feature since the edit was sent. Otherwise it
raises `HonuaReplicaSyncError`, because downloads leave out what your own replica changed, so your
copy would never show an edit that the server did apply. Choose `keep_client`, or compare the feature
with the layer and discard the edit with `clear_pending_edits()` first. If you requeue the edit
yourself, a push with `"manualReview"` still waits for the choice.

### When the server does not apply an edit

The edit stays in the queue, with its attributes, and `rejection` says why. Later queued edits of
the same feature are kept back with it. The next push does not send them. As long as such edits are
in the queue, each push lists them in `rejected_edits` and has `success=False`, also when it applied
every other edit. The same goes for an edit that waits for the choice in a conflict. Decide what to
do with each one:

- `store.requeue_edits(replica_id, [edit.edit_id])` sends it again with the next push. After a
  conflict, call `pull_changes()` first so that the edit is based on the server's current row.
- `store.clear_pending_edits(replica_id, [edit.edit_id])` discards it.

### When a reply is lost

Each upload request and its idempotency key are stored in the SQLite file before the request is
sent. If the connection drops, or the server answers with a timeout, a conflict, a rate limit or a
server error, the outcome is unknown: `push_edits()` raises, the edits stay queued, and the next
`push_edits()` sends the identical request with the same key, also after a restart. The server
applies it once.

A repeat that the server refuses, for example because your sign-in has expired, says nothing about
the first attempt. The request keeps its key: sign in again as the same user and call
`push_edits()`. The server recognises a key only for the user who sent it first, so another user's
sign-in could apply the edits twice.

The server remembers a key for 24 hours. If the first attempt is more than 23 hours old,
`push_edits()` does not send the request again, because the server could apply it twice. Its edits,
and later edits of the same features, stay in the queue with `outcome_unknown=True`. Other edits are
sent, and the result has `success=False` until you decide. Compare the edits with the layer, for
example after `pull_changes()`:

```python
from honua_sdk.protocols.replica_sync import LocalReplicaStore

replica_id = "rep-field-1"

with LocalReplicaStore("field_cache.sqlite") as store:
    for edit in store.list_pending_edits(replica_id):
        if edit.outcome_unknown:
            print("Check the layer for:", edit.edit_id, edit.operation, edit.object_id, edit.payload)
```

- Decide on the edits of one feature in the order you made them. A later edit is not sent while an
  earlier one is undecided.
- Discard an edit that the layer already holds with `store.clear_pending_edits(replica_id, [edit_id])`.
- Send an edit that the layer does not hold with `store.requeue_edits(replica_id, [edit_id])`. Name
  the later edits of the same feature in the same call. Without a list of IDs, `requeue_edits()`
  leaves these edits alone.
- If you discard an add, queue later edits of that feature again with the object ID that the server
  gave it.

If the server refuses the first attempt, or refuses a repeat because of the edits in it,
`push_edits()` raises and the edits return to the queue, where you can discard them with
`clear_pending_edits()`.

### How far a pull has come

`pull_changes()` repeats the download until the server has no more changes, and moves the stored
position only then. If it fails part way, the rows it received stay, and the next pull starts from
the same position. A single `synchronize()` call that exceeds the transfer limit also leaves the
position where it was.

The server keeps its change history for a limited time. A replica that was offline for longer gets a
complete copy instead of the changes. `pull_changes()` then replaces the stored features, so that
rows deleted on the server also leave the local copy, and the result has
`full_resync_required=True`. The replacement happens in one step, after the whole copy has arrived.
Queued edits stay. While such a copy is due, the server answers a push with HTTP 409: call
`pull_changes()` and push again.

The SDK reads the object ID field of each layer from the layer's metadata. If you fill a store
yourself, name the fields with `store.set_object_id_fields(replica_id, {0: "OBJECTID"})`.

For full control over bidirectional sync, conflict policy (`"lastWriteWins"` or
`"manualReview"`), or idempotency keys, call `sync.synchronize(SynchronizeReplicaOptions(...), store=store)`.
With a `store`, it downloads from the stored position. A later `replica_server_gen` raises, because the
store would miss the changes in between.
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

A stored position is valid for a limited time. When the server cannot continue from it, for
example after a device was offline for months, `sync_grpc_replica()` downloads the whole layer again
and then replaces the stored features in one step, so rows deleted on the server also leave the local
copy. If that download fails, the features you had stay. Queued edits always stay.

Call `sync.download_replica_page(ReplicaPageRequest(...), channel)` directly when you need
single-page control. `AsyncReplicaSyncClient` exposes the same REST and gRPC methods as
coroutines for `AsyncHonuaClient` and `grpc.aio` channels.

## Runnable example

Run the offline REST + SQLite + gRPC replica walkthrough with zero external server required:

```bash
python examples/offline_replica_sync.py
```

See [`examples/offline_replica_sync.py`](https://github.com/honua-io/honua-sdk-python/blob/trunk/examples/offline_replica_sync.py).
