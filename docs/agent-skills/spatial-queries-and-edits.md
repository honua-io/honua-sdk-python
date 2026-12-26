---
type: guide
title: "Skill draft: spatial queries, statistics, and safe edits"
description: "Run bbox and spatial_filter queries, compute server-side statistics with StatisticSpec, and handle partial failures from apply_edits_result()."
tags: [agent-skills, spatial, statistics, edits]
---
# Spatial Queries, Statistics, and Safe Edits

Status: **draft** (locally verified against a loopback mock server, not yet
admitted under `skills/`).

## Spatial filter and server-side statistics

`StatisticSpec` lives in `honua_sdk.models` (not top-level `honua_sdk`).
Pass **either** `bbox` **or** `spatial_filter` per `Query` (never both).

```python
import os

from honua_sdk import Query, connect
from honua_sdk.models import StatisticSpec

base_url = os.environ.get("HONUA_BASE_URL", "https://demo.honua.io")

with connect(base_url) as client:
    parcels = client.layer("maui-parcels", 1)
    by_box = parcels.query(Query(bbox=(-156.5, 20.7, -156.3, 20.9), include_geometry=False))
    by_point = parcels.query(
        Query(
            spatial_filter={
                "geometry": {"x": -156.45, "y": 20.88},
                "geometryType": "esriGeometryPoint",
                "spatialRel": "esriSpatialRelIntersects",
                "inSR": 4326,
            },
            include_geometry=False,
        )
    )
    print("bbox_hits:", len(by_box.features), "point_hits:", len(by_point.features))

    stats = parcels.statistics(
        [
            StatisticSpec(field="taxacres", statistic_type="sum", out_field="total_acres"),
            StatisticSpec(field="objectid", statistic_type="count", out_field="parcel_count"),
        ],
        group_by="zone_code",
        where="taxacres > 0",
    )
    for row in stats.features:
        print("stat:", row.properties)
```

## Safe edits and partial-failure handling

GeoServices `applyEdits` often returns **HTTP 200** when individual features
fail. Use `apply_edits_result()` and check `result.error` and
`result.all_succeeded`.

```python
import os

from honua_sdk import connect

base_url = os.environ.get("HONUA_BASE_URL", "https://demo.honua.io")

with connect(base_url) as client:
    result = client.apply_edits_result(
        "maui-parcels",
        1,
        adds=[{"attributes": {"tmk_txt": "237004999", "taxacres": 1.25}}],
        updates=[{"attributes": {"OBJECTID": 42, "taxacres": 2.5}}],
        rollback_on_failure=False,
        idempotency_key="skill-draft-edit-1",
    )
    if result.error is not None:
        print("top_level_error:", result.error)
    if not result.all_succeeded:
        failed = [
            item.error
            for item in (*result.add_results, *result.update_results, *result.delete_results)
            if not item.success
        ]
        print("partial_failure:", failed)
    else:
        print("all_succeeded:", len(result.add_results) + len(result.update_results))
```

## Common traps

- **Never pass both `bbox` and `spatial_filter`.** `Query` raises `ValueError`.
- **HTTP 200 does not guarantee edit success.** Always check `result.all_succeeded`
  (empty responses also return `False`).
- **Pass `idempotency_key`** on retries; keep `rollback_on_failure=True` unless
  partial commits are intended.
