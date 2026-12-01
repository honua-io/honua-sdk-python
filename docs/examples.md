---
type: index
title: "Runnable examples"
description: "Where the script-first demos live and what each one shows, for readers who would rather run something than read about it."
resource: "https://github.com/honua-io/honua-sdk-python/tree/trunk/examples"
tags: [examples, demos]
---
# Examples

> **Native application path:** [gRPC for live data and edits; PMTiles, GeoParquet and COG through the CDN](native-data-paths.md). Start there for native Python gRPC setup, signed private URLs and regeneration after changes. OGC API and GeoServices REST examples below are compatibility workflows.

Runnable, script-first demos live under
[`examples/`](https://github.com/honua-io/honua-sdk-python/tree/trunk/examples)
in the repository. The repo's
[`examples/README.md`](https://github.com/honua-io/honua-sdk-python/blob/trunk/examples/README.md)
is the single source of truth for the demo catalogue, target users,
extras, entry points, and artifacts -- this page links there so the
table never drifts out of sync with the on-disk scripts.

## Cloud environment contract

All cloud-runnable demos read the same environment variables, documented
alongside the table in
[`examples/README.md`](https://github.com/honua-io/honua-sdk-python/blob/trunk/examples/README.md#cloud-environment-contract):

- `HONUA_BASE_URL`
- `HONUA_API_KEY`
- `HONUA_SERVICE_ID`
- `HONUA_LAYER_ID`
- `HONUA_COLLECTION_ID`
- `HONUA_STAC_COLLECTION_ID`

The checked-in scripts target the seeded `test_service` layer used by
local Honua server development. Cloud runs should point the variables
at an equivalent writable or readable fixture; demos that write data
filter their own slice (e.g. the ETL demo's `uid LIKE 'demo-etl-%'`
target filter).

## Optional STAC and imagery

STAC calls are included in the
[spatial query cookbook](https://github.com/honua-io/honua-sdk-python/blob/trunk/examples/spatial_query_cookbook.py)
when `HONUA_STAC_COLLECTION_ID` points at a fixture collection. A
runnable imagery scoring pipeline is intentionally gated until the
server fixture publishes stable scene metadata, asset keys, cloud-cover
field, and item count.

## 3D scene catalog

[`examples/scene_catalog.py`](https://github.com/honua-io/honua-sdk-python/blob/trunk/examples/scene_catalog.py)
lists scenes through `SceneClient`, resolves a scene's tileset URL, inspects
the root bounding volume and child count in `tileset.json`, and supports an
optional `--i3s` flag for the `SceneServer` layer document. Pass `--offline` to
run against the checked-in recorded fixture without network access; see the
[3D scenes guide](scenes.md) for usage details.

## Offline Wave 2 and Wave 2.5 walkthroughs

Self-contained, mock-transport examples that run directly with zero external
server required:

- [`examples/branch_versioning.py`](https://github.com/honua-io/honua-sdk-python/blob/trunk/examples/branch_versioning.py) — branch creation, `read_session`/`edit_session`, reconcile, conflict resolution, and posting ([Branch Versioning](branch-versioning.md)).
- [`examples/offline_replica_sync.py`](https://github.com/honua-io/honua-sdk-python/blob/trunk/examples/offline_replica_sync.py) — REST + SQLite `LocalReplicaStore` offline edit queue, conflict resolution, and gRPC `DownloadReplicaPage` sync ([Offline Replica Sync](offline-replica-sync.md)).
- [`examples/terrain_and_vector_tiles.py`](https://github.com/honua-io/honua-sdk-python/blob/trunk/examples/terrain_and_vector_tiles.py) — Terrain-RGB, Quantized-Mesh 1.0, elevation queries, and `VectorTileServerClient` ([Terrain & Vector Tiles](terrain-and-vector-tiles.md)).
- [`examples/printing_and_static_maps.py`](https://github.com/honua-io/honua-sdk-python/blob/trunk/examples/printing_and_static_maps.py) — `PrintingClient` sync/async layout exports and `StaticMapClient` URL building and bounded image fetches ([Printing & Static Maps](printing-and-static-maps.md)).
- [`examples/temporal_h3_realtime.py`](https://github.com/honua-io/honua-sdk-python/blob/trunk/examples/temporal_h3_realtime.py) — `HonuaTemporalClient`, H3 hexagonal aggregation, and WebSocket `AsyncFeatureStreamClient` ([Temporal, H3 & Real-Time](temporal-h3-and-realtime.md)).
- [`examples/admin_ops_and_transfer.py`](https://github.com/honua-io/honua-sdk-python/blob/trunk/examples/admin_ops_and_transfer.py) — `admin.alerts`, `admin.webhooks`, `admin.schedules`, `import_dataset`, and `export_layer` ([Admin Alerts, Webhooks & Schedules](admin-alerts-webhooks-schedules.md)).
- [`examples/ai_adapters_and_local_io.py`](https://github.com/honua-io/honua-sdk-python/blob/trunk/examples/ai_adapters_and_local_io.py) — LangChain, PydanticAI, and MCP adapters plus local CSV and FlatGeobuf I/O ([AI Adapters & Local I/O](ai-adapters-and-local-io.md)).

## Validation

Run the focused example tests from the repository root:

```bash
pytest tests/test_geospatial_etl_example.py tests/test_python_analyst_demos.py tests/examples/test_scene_catalog_example.py tests/examples/test_wave25_examples.py
```

For cloud validation, set the environment variables above and run the
scripts manually against a fixture service before attaching artifacts
to issue or PR notes.
