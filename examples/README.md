# Python Analyst Demo Suite

> **Native application path:** [gRPC for live data and edits; PMTiles, GeoParquet and COG through the CDN](../docs/native-data-paths.md). Start there for native Python gRPC setup, signed private URLs and regeneration after changes. OGC API and GeoServices REST examples below are compatibility workflows.

This directory contains runnable examples for Python-first Honua workflows. The demos are script-first so notebooks and services can reuse shared modules instead of carrying duplicate business logic.

## Start with the native path

Follow the [native data guide](../docs/native-data-paths.md) before selecting
a sample: it covers live gRPC queries, current edit support, browser setup,
public CDN files and private snapshot refresh. The protocol-specific examples
below preserve compatibility and coexistence coverage.

## Cloud Environment Contract

All demos that call Honua use the same environment variables:

- `HONUA_BASE_URL`: Honua deployment URL. Defaults to `http://localhost:8080` for local demos.
- `HONUA_API_KEY`: optional API key for deployments that require API-key auth.
- `HONUA_SERVICE_ID`: FeatureServer service id. Defaults to `test_service`.
- `HONUA_LAYER_ID`: FeatureServer layer id. Defaults to `0`.
- `HONUA_COLLECTION_ID`: OGC API Features collection id for protocol demos. Defaults to the service id.
- `HONUA_STAC_COLLECTION_ID`: optional STAC collection id for imagery demos.

The checked-in examples target the seeded `test_service` layer used by local Honua server development. Cloud runs should point the variables at an equivalent writable or readable fixture.

## Demos

| Demo | Target user | Extras | Entry point | Artifacts |
| --- | --- | --- | --- | --- |
| GeoPandas ETL | Analyst loading cleaned point data into Honua | `honua-sdk[geopandas]`, `matplotlib` | `python examples/geospatial_etl/run_etl.py` | `load-summary.json`, `post-load-preview.png` |
| Data quality report | Analyst reviewing source defects before load | `honua-sdk[geopandas]` | `python examples/data_quality_report.py` | `data-quality-report.json`, `data-quality-report.html` |
| Spatial query cookbook | Developer or analyst comparing protocol query patterns | core SDK, optional `honua-sdk[geopandas]` for conversions | `python examples/spatial_query_cookbook.py` | printed response-shape summary |
| Spatial analysis walkthrough | Analyst running buffer / spatial-join / dissolve on queried features | `honua-sdk[geopandas]`, optional `matplotlib` for the map | open `examples/notebooks/spatial_analysis_walkthrough.ipynb` (or run the paired `examples/notebooks/spatial_analysis_walkthrough.py`) | per-district summary table, optional map; runs offline on a bundled fixture |
| FastAPI spatial service | App developer exposing async Honua-backed API routes | `fastapi`, `uvicorn` | `uvicorn examples.fastapi_spatial_service:create_app --factory --reload` | local `/features` and `/summary` routes |
| Async feature service | App developer fronting Honua with a pooled async client | `fastapi`, `uvicorn` | `uvicorn examples.async_feature_service.service:create_app --factory --reload` | local `/services` and `/features` routes |
| Protocol clients | SDK developer checking protocol wrappers | core SDK, optional `honua-sdk[grpc]` and `honua-sdk[geopandas]` | `python examples/protocol_clients.py` | printed protocol response examples |
| Geoprocessing job lifecycle | Developer submitting one registered OGC process and collecting its result | core SDK | `python examples/geoprocessing_job_lifecycle.py --process-id <id> --inputs-json <json>` | job receipt and result JSON |
| Geoprocessing vector chain | Developer running sync/async Buffer -> Clip -> Dissolve -> Persist with reconnect & idempotency | core SDK | `python examples/geoprocessing_vector_chain.py --source-layer-id <id> --clip-aoi-json <json> --destination-layer <name> --reopen-service-id <id>` | committed sink receipt and reopened feature count |
| Scene catalog | Developer inspecting 3D scene catalogs, `tileset.json` roots, and optional I3S SceneServer layers | core SDK | `python examples/scene_catalog.py --offline` (or live via `HONUA_BASE_URL`) | printed scene list, resolved tileset URL, root bounding volume, child count, optional I3S layer JSON |
| Branch versioning | Developer managing branch versions, edit/read sessions, reconcile, conflicts, and posting | core SDK (offline mock transport) | `python examples/branch_versioning.py` | printed branch version, conflict, and post summary |
| Offline replica sync | Field/offline developer pairing REST + gRPC `DownloadReplicaPage` with SQLite `LocalReplicaStore` | core SDK + `[grpc]` (offline mock transport & SQLite) | `python examples/offline_replica_sync.py` | printed replica, conflict resolution, and gRPC checkpoint summary |
| Terrain & vector tiles | Developer consuming Terrain-RGB, Quantized-Mesh 1.0, elevation queries, and `VectorTileServer` | core SDK (offline mock transport) | `python examples/terrain_and_vector_tiles.py` | printed terrain codec, elevation, tilemap, and MVT summary |
| Printing & static maps | Developer exporting map layouts via `PrintingClient` and rendering images via `StaticMapClient` | core SDK (offline mock transport) | `python examples/printing_and_static_maps.py` | printed sync/async print export and static map URL/image summary |
| Temporal, H3 & realtime | Developer running time-travel queries/rollbacks, H3 hex binning, and WebSocket `AsyncFeatureStreamClient` | core SDK (offline mock transport) | `python examples/temporal_h3_realtime.py` | printed temporal, H3 cell count, and stream cursor summary |
| Admin ops & transfers | Operator automating `admin.alerts`, `admin.webhooks`, `admin.schedules`, `import_dataset`, and `export_layer` | `honua-admin` (offline mock transport) | `python examples/admin_ops_and_transfer.py` | printed alert incident, webhook channel, schedule run, and transfer summary |
| AI adapters & local I/O | Developer wiring LangChain, PydanticAI, and MCP tool bridges plus local CSV/FlatGeobuf I/O | core SDK (offline mock transport) | `python examples/ai_adapters_and_local_io.py` | printed governed tool bridge and CSV round-trip summary |

## Validation

Run the focused example tests from the repo root:

```bash
pytest tests/test_geospatial_etl_example.py tests/test_python_analyst_demos.py tests/test_spatial_analysis_example.py tests/examples/test_scene_catalog_example.py tests/examples/test_wave25_examples.py
```

The spatial-analysis walkthrough is notebook-first. Its logic lives in the
importable `examples/spatial_analysis/analysis.py`, and the committed `.ipynb`
is paired with a diff-friendly `py:percent` mirror
(`examples/notebooks/spatial_analysis_walkthrough.py`). `tests/test_spatial_analysis_example.py`
exercises the pure-Python helpers and verifies the notebook ships with cleared
outputs. Notebook outputs are intentionally cleared; install `jupytext` if you
want to keep the `.ipynb`/`.py` pair in sync automatically.

For cloud validation, set the environment variables above and run the scripts manually against a fixture service before attaching artifacts to issue or PR notes.
