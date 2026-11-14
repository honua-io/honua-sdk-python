# Python Analyst Demo Suite

> **Native application path:** [gRPC for live data and edits; PMTiles, GeoParquet and COG through the CDN](../docs/native-data-paths.md). Start there for browser gRPC-Web setup, signed private URLs and regeneration after changes. OGC API and GeoServices REST examples below are compatibility workflows.

This directory contains runnable examples for Python-first Honua workflows. The demos are script-first so notebooks and services can reuse shared modules instead of carrying duplicate business logic.

## Start with the native path

Follow the [native data guide](../docs/native-data-paths.md) before selecting
a sample: it covers live gRPC queries, current edit support, browser setup,
public CDN files and private snapshot refresh. The protocol-specific examples
below preserve compatibility and coexistence coverage.

## Cloud Environment Contract

All demos that call Honua use the same environment variables:

- `HONUA_BASE_URL`: Honua deployment URL. Defaults to `http://localhost:8080` for local demos, except the scene catalog, which requires an explicit URL in live mode.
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
| Scene catalog | Developer discovering 3D Tiles scenes and inspecting root metadata | core SDK | `python examples/scene_catalog.py --offline` | printed scene list, URL and root summary; synthetic offline fixture |
| Geoprocessing job lifecycle | Developer submitting one registered OGC process and collecting its result | core SDK | `python examples/geoprocessing_job_lifecycle.py --process-id <id> --inputs-json <json>` | job receipt and result JSON |

## Scene catalog

Install the core SDK (`python -m pip install ./packages/honua-sdk` from the repository
root), then run the synthetic offline example:

```bash
python examples/scene_catalog.py --offline
```

This uses the installed `SceneClient` with an HTTP mock transport and the bundled
`data/scene_catalog.json` fixture. It lists scenes, fetches metadata, resolves a
3D Tiles URL, downloads the root tileset through the SDK scene route, and prints
its bounding volume and immediate child count. It performs no rendering or tile
content downloads. Synthetic output is not live deployment or certification evidence.

For a live scene-enabled deployment, set `HONUA_BASE_URL` and optionally
`HONUA_API_KEY`, then run `python examples/scene_catalog.py`. Use `--scene-id <id>`
to select a particular scene; otherwise the first 3D Tiles scene is used. No public
demo endpoint is assumed. The displayed URL omits credentials, query and fragment;
the SDK retains authentication for requests. I3S inspection is outside this example.

## Validation

Run the focused example tests from the repo root:

```bash
pytest tests/test_geospatial_etl_example.py tests/test_python_analyst_demos.py tests/test_spatial_analysis_example.py
```

The spatial-analysis walkthrough is notebook-first. Its logic lives in the
importable `examples/spatial_analysis/analysis.py`, and the committed `.ipynb`
is paired with a diff-friendly `py:percent` mirror
(`examples/notebooks/spatial_analysis_walkthrough.py`). `tests/test_spatial_analysis_example.py`
exercises the pure-Python helpers and verifies the notebook ships with cleared
outputs. Notebook outputs are intentionally cleared; install `jupytext` if you
want to keep the `.ipynb`/`.py` pair in sync automatically.

For cloud validation, set the environment variables above and run the scripts manually against a fixture service before attaching artifacts to issue or PR notes.
