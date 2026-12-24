---
type: guide
title: "Query temporal history, H3 hexagons, and real-time feature streams"
description: "Inspect layer history and governed rollbacks with HonuaTemporalClient, aggregate features into H3 hexagonal cells, and stream live edits over WebSockets with AsyncFeatureStreamClient."
resource: "https://pypi.org/project/honua-sdk/"
tags: [temporal, h3, realtime, websocket, protocols]
---
# Temporal History, H3 Aggregation, and Real-Time Feature Streams

> **Native application path:** [gRPC for live data and edits; PMTiles, GeoParquet and COG through the CDN](native-data-paths.md). Combine `client.temporal()`, H3 aggregation (`query_h3` / `h3`), and `async_client.feature_stream()` for time-travel audits, hexagonal spatial binning, and low-latency change subscriptions.

## Temporal data history (`HonuaTemporalClient`)

`client.temporal()` (and `async_client.temporal()`) targets Honua Server's temporal history
endpoints for a `TemporalLayerRef(service_id, layer_id)`: capability inspection, collapsed
`as-of` reads, checkpoint `diff`, per-feature revision `timeline`, and two-step governed
rollback (`plan_rollback` -> `execute_rollback`):

```python
from honua_sdk import HonuaClient
from honua_sdk.protocols.temporal import (
    TemporalAsOfQuery,
    TemporalCheckpoint,
    TemporalDiffQuery,
    TemporalLayerRef,
    TemporalPage,
    TemporalRollbackApproval,
)

layer = TemporalLayerRef(service_id="parks", layer_id=0)

with HonuaClient("https://your-honua-server.com", api_key="<api-key>") as client:
    temporal = client.temporal()

    caps = temporal.capabilities(layer)
    print("History supported:", caps.supports_history, "generation:", caps.current_generation)

    # 1. Read layer state as of an earlier generation or ISO-8601 timestamp
    snapshot = temporal.query_as_of(layer, TemporalAsOfQuery(generation=10, limit=100))
    print("As-of features:", len(snapshot.features))

    # 2. Diff between two checkpoints (Generation, Timestamp, or Named)
    diff = temporal.diff(
        layer,
        TemporalDiffQuery(
            from_checkpoint=TemporalCheckpoint.at_generation(10),
            to_checkpoint=TemporalCheckpoint.named("release-12"),
            page=TemporalPage(limit=50),
        ),
    )
    print("Changed features:", diff.summary.total, "added:", diff.summary.added)

    # 3. Inspect a single feature's revision history
    timeline = temporal.feature_timeline(layer, feature_id=101, page=TemporalPage(limit=20))
    for rev in timeline.revisions:
        print(rev.generation, rev.operation, rev.changed_at)

    # 4. Plan and execute an explicitly approved forward corrective rollback
    plan = temporal.plan_rollback(layer, TemporalCheckpoint.named("release-12"))
    if plan.is_executable:
        job = temporal.execute_rollback(
            plan,
            TemporalRollbackApproval(reason="Revert erroneous batch import"),
        )
        print("Rollback job:", job.job_id, job.status)
```

## H3 hexagonal spatial aggregation (`query_h3` / `h3`)

Both GeoServices FeatureServer and OGC API Features expose server-side H3 hexagonal binning
returning typed `H3AggregationResult` / `H3Cell` objects (resolutions `0` through `15`):

```python
from honua_sdk import HonuaClient
from honua_sdk.protocols import H3QueryOptions, H3StatisticDefinition

with HonuaClient("https://your-honua-server.com") as client:
    # GeoServices FeatureServer queryH3 with server-side statistics and k-ring expansion
    fs_h3 = client.feature_server("incidents").query_h3(
        layer_id=0,
        resolution=6,
        options=H3QueryOptions(
            where="status = 'open'",
            k_ring_distance=1,
            out_statistics=(
                H3StatisticDefinition(
                    statistic_type="sum",
                    on_statistic_field="impact_score",
                    out_statistic_field_name="total_impact",
                ),
            ),
        ),
    )
    for cell in fs_h3.cells:
        print(cell.cell_index, cell.count, cell.properties)

    # OGC API Features /collections/{id}/h3
    ogc_h3 = client.ogc_features().collection("incidents").h3(resolution=6)
    print("OGC H3 cells returned:", ogc_h3.number_returned)
```

Both `ogc_features().h3(collection_id, resolution)` and `ogc_features().query_h3(collection_id, resolution)` (plus their collection-bound and `AsyncHonuaClient` counterparts) return the same `H3AggregationResult` model.

## Real-time WebSocket streaming (`AsyncFeatureStreamClient`)

`AsyncHonuaClient.feature_stream()` creates an `AsyncFeatureStreamClient` bound to the
client's base URL and auth settings. It supports capability discovery, snapshot-then-delta
baselines, dynamic `subscribe()` / `unsubscribe()` control frames, heartbeats, and automatic
exponential-backoff reconnection with resume cursors. The client follows no redirect, so
the address you configure must be the final one. A WebSocket handshake that is answered with one
raises `WebSocketHandshakeError`, or with `transport="auto"` leads to server-sent events from the
configured address:

```python
import asyncio

from honua_sdk import AsyncHonuaClient
from honua_sdk.realtime import (
    FeatureChangeEvent,
    ReconnectPolicy,
    StreamResetEvent,
    SubscriptionFilter,
)


async def watch_incidents() -> None:
    initial = SubscriptionFilter(
        service_id="incidents",
        layer_ids=(0,),
        bbox=(-158.3, 21.2, -157.6, 21.7),
        filter="severity = 'high'",
        mode="snapshot-then-delta",
    )
    async with AsyncHonuaClient("https://your-honua-server.com", api_key="<api-key>") as client:
        stream = client.feature_stream(
            initial,
            client_label="dispatch-monitor",
            reconnect=ReconnectPolicy(max_attempts=5, initial_delay_seconds=0.5),
        )
        caps = await stream.get_capabilities()
        print("Streaming enabled:", caps.enabled, "modes:", caps.modes)

        async with stream:
            extra_sub = await stream.subscribe(
                SubscriptionFilter(service_id="fleet", layer_ids=(1,), mode="delta"),
                subscription_id="fleet-live",
            )
            async for event in stream:
                if isinstance(event, FeatureChangeEvent):
                    print(event.operation, event.object_id, event.resume_cursor)
                    break
                if isinstance(event, StreamResetEvent):
                    print("Server requested cursor reset to:", event.head)
            await stream.unsubscribe(extra_sub)


asyncio.run(watch_incidents())
```

`max_attempts` counts the attempts in a row that led to nothing. The count starts again after a
connection that delivered a change or a heartbeat, or stayed open for 30 seconds. When the attempts run out, the
iteration raises `FeatureStreamError`. With `transport="auto"`, server-sent events take over when a
WebSocket cannot be opened, but they carry only one subscription. With more than one, the client
keeps trying the WebSocket.

A `StreamResetEvent` says that the server cannot continue a subscription from its cursor. The
server then sends that subscription a new baseline, and the cursor moves when the baseline is
complete. If the connection is lost before that, the client asks for the baseline again. The other
subscriptions keep their cursors and lose nothing.

The server gives no baseline to a subscription without `layer_ids`, or with a `bbox`, `filter` or
`datetime`. It also gives none when row-level security limits what the user sees, or when a layer is
published from a source outside the server. It ends a baseline that is too large with `complete=False` on the `SnapshotEndEvent` or
`SnapshotEvent`. The client then continues the subscription from `event.head`: at once when you added it
with `subscribe()`, and on the next connection when it is the one the stream was opened with. It lacks the
changes in between, so read the features again with a query. After any other error the subscription
keeps its cursor, and each new connection asks for the baseline again.

A subscription without a cursor starts with a baseline too when its `mode` asks for one. If that one is
too large there is no reset and no `event.head` to continue from, and the subscription stays ended.
Subscribe to fewer layers, or read the features with a query and subscribe without a baseline.

A subscription that you add with `subscribe()` and that can have no baseline gets no reset. Once its
cursor is too old, the server answers each connection with a `StreamErrorEvent` whose `code` is
`invalid-subscription`. Unsubscribe, read the features again and subscribe without a cursor.

You can also construct `AsyncFeatureStreamClient(FeatureStreamConfig(...))` directly when you
want to inject a custom `connection_factory` (for example, in deterministic tests or offline
simulations).

## Runnable example

Run the offline temporal, H3, and WebSocket stream walkthrough with zero external server required:

```bash
python examples/temporal_h3_realtime.py
```

See [`examples/temporal_h3_realtime.py`](https://github.com/honua-io/honua-sdk-python/blob/trunk/examples/temporal_h3_realtime.py).
