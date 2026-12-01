# honua-gp

> **Native application path:** [gRPC for live data and edits; PMTiles, GeoParquet and COG through the CDN](https://github.com/honua-io/honua-sdk-python/blob/trunk/docs/native-data-paths.md). Start there for native Python gRPC setup, signed private URLs and regeneration after changes. OGC API and GeoServices REST examples below are compatibility workflows.

`honua-gp` is an Apache-2.0 package for running supported
geoprocessing operations against a Honua deployment. Its implementation uses
the `honua-sdk`, `honua-admin`, and OGC API Processes clients.

## Quick start

```python
import honua_gp as gp

gp.configure(base_url="https://honua.example.com", api_key="...")
gp.env.overwriteOutput = True

gp.management.MakeFeatureLayer("honua://services/transport/1", "roads_lyr", where_clause="STATUS = 'OPEN'")
count = int(gp.management.GetCount("roads_lyr"))
```

Replace `transport` and `1` with the Service name and `layerId` returned when
you publish your Layer. Use the complete `honua://services/<service>/<layerId>`
URI: a Dataset name inside `gp.env.workspace` does not look up the published
Layer and defaults to Layer 0. Replace the filter with one valid for your data.

The supported operations and their current limitations are listed in the
[compatibility matrix](docs/compatibility-matrix.md). Unsupported operations
raise a clear error. Every invocation writes a JSONL audit record under
`${HONUA_GP_AUDIT_DIR:-./.honua-gp/audit}`; paths and credentials are
redacted before the record is written.

The `honua-gp matrix` command renders or checks the compatibility matrix.

## Buffer_analysis end-to-end

Process-backed tools submit asynchronous OGC API Processes jobs, wait for
completion, and bind their outputs so downstream tools and cursors chain
directly:

```python
import honua_gp as gp

gp.configure(base_url="https://honua.example.com", api_key="...")
gp.env.overwriteOutput = True

buffered = gp.Buffer_analysis(
    "honua://services/transport/0",
    "roads_buffer",
    "25 Meters",
    dissolve_option="NONE",
)
clipped = gp.analysis.Clip(
    buffered[0],
    "honua://services/transport/1",
    "roads_clipped",
)
dissolved = gp.management.Dissolve(clipped[0], "roads_dissolved")

print("result:", dissolved[0], "job:", dissolved.job_id, "count:", gp.management.GetCount(dissolved[0]))
with gp.da.SearchCursor(dissolved[0], ["SHAPE@JSON"]) as cursor:
    for (shape_json,) in cursor:
        print(shape_json)
```

## Status

The manifest contains 13 supported entries and 27 partial entries
(40 supported/partial) + 24 stubs.

## Distribution

Releases use the repository's trusted-publishing workflow with build provenance
and a wheel SBOM. Install a published version from PyPI:

```bash
pip install honua-gp
```

The [Apache-2.0 license](LICENSE) matches `honua-sdk` and `honua-admin`.
