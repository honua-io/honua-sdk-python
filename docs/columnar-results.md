---
type: guide
title: "Columnar results"
description: "Query Arrow IPC and GeoParquet tables and convert their geometry to GeoPandas."
tags: [query, arrow, parquet]
---
# Columnar results

Install the optional dependency for Arrow IPC and GeoParquet results:

```bash
pip install 'honua-sdk[arrow,geopandas]'
```

`query_arrow` and `query_parquet` return a `pyarrow.Table`. They use FeatureServer
`f=arrow` and `f=parquet`, respectively, with the same authentication, timeout and
retry behavior as `query_features`. The server must support the requested format;
these methods do not fall back to JSON. These are explicit compatibility queries;
use the native published GeoParquet path for static warehouse distribution.

```python
import os

from honua_sdk import HonuaClient
from honua_sdk.geopandas import to_geodataframe

with HonuaClient(os.environ["HONUA_BASE_URL"], api_key=os.environ["HONUA_API_KEY"]) as client:
    table = client.query_arrow(
        "warehouse", 0, where="population > 10000",
        out_fields=["id", "population"], extra_params={"outSR": 3857},
    )
    frame = to_geodataframe(table, source="arrow")
    print(table.num_rows, frame.crs)
    parquet_table = client.query_parquet("warehouse", 0)
```

Replace the service, layer and field names with your deployed warehouse layer.
The same calls are awaitable on `AsyncHonuaClient`. Query pagination remains explicit:
use `extra_params={"resultOffset": 0, "resultRecordCount": 1000}` to bound a page.
The table contains that response only. `return_geometry=False` requests attributes
only; such a table has no geometry metadata and cannot become a GeoDataFrame.

`to_geodataframe` uses `GeoDataFrame.from_arrow` when available for GeoArrow WKB
columns. Older GeoPandas versions and GeoParquet tables use a WKB conversion.
Both paths preserve the geometry column name, null geometries and declared CRS.
GeoArrow without a declared CRS remains unknown; GeoParquet's omitted CRS defaults
to OGC:CRS84. An explicit null CRS remains unknown. Conversion requires the
`geopandas` extra; decoding tables requires only `arrow`.
