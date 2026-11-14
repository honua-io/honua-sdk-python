# Synthetic columnar query fixtures

`points.arrow` (IPC stream) and `points.parquet` (GeoParquet 1.1) contain two
synthetic rows: ID 1 has Point(1, 2) in EPSG:3857; ID 2 has null geometry.
Both carry the same PROJJSON CRS and GeoArrow WKB field metadata. No customer
or live-server data is included.

Regenerate with the locked GeoPandas test dependencies on the approved build host:

```bash
python tests/fixtures/columnar/generate.py
```
