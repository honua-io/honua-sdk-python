---
type: index
title: "Runnable examples"
description: "Where the script-first demos live and what each one shows, for readers who would rather run something than read about it."
resource: "https://github.com/honua-io/honua-sdk-python/tree/trunk/examples"
tags: [examples, demos]
---
# Examples

> **Native application path:** [gRPC for live data and edits; PMTiles, GeoParquet and COG through the CDN](native-data-paths.md). Start there for browser gRPC-Web setup, signed private URLs and regeneration after changes. OGC API and GeoServices REST examples below are compatibility workflows.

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

## Scene catalog and root tileset

The [scene catalog example](https://github.com/honua-io/honua-sdk-python/blob/trunk/examples/scene_catalog.py)
uses the installed scene client to list scenes, get metadata, resolve a tileset
URL and download the root tileset JSON. It prints the root bounding volume and
immediate child count without rendering. Run `python examples/scene_catalog.py --offline`
for a synthetic fixture with no network access. For live use, explicitly set
`HONUA_BASE_URL` and optionally `HONUA_API_KEY`; no public demo URL is assumed.
See the [scene catalog instructions](https://github.com/honua-io/honua-sdk-python/blob/trunk/examples/README.md#scene-catalog)
for installation and scene selection. Offline output is not live certification evidence.

## Optional STAC and imagery

STAC calls are included in the
[spatial query cookbook](https://github.com/honua-io/honua-sdk-python/blob/trunk/examples/spatial_query_cookbook.py)
when `HONUA_STAC_COLLECTION_ID` points at a fixture collection. A
runnable imagery scoring pipeline is intentionally gated until the
server fixture publishes stable scene metadata, asset keys, cloud-cover
field, and item count.

## Validation

Run the focused example tests from the repository root:

```bash
pytest tests/test_geospatial_etl_example.py tests/test_python_analyst_demos.py
```

For cloud validation, set the environment variables above and run the
scripts manually against a fixture service before attaching artifacts
to issue or PR notes.
