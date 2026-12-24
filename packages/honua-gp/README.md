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

Replace `transport` and `1` with the Service name and the number of your Layer
in that Service (the last part of its FeatureServer address), and the filter
with one valid for your data. With
`gp.env.workspace = "honua://services/<service>"` you can use the Layer's name
instead. Before a read, an edit or a description, honua-gp checks the name or
id against the Service's list of Layers. It raises `HonuaGpResolveError` and
sends nothing if the Layer is not listed or the list cannot be read.

`Buffer`, `SpatialJoin`, `Dissolve` and `Project` name each input Layer to the
server by its Service and number. A number on its own is a Layer of the Service
in `gp.env.workspace`. A server that does not accept such a name gets no job:
the tool raises `HonuaGpLayerNameError`.

`Buffer`, `SpatialJoin` and `Dissolve` send the filter of a layer together with
the `where_clause` of the call. The server applies comparisons joined by `AND`,
such as `STATUS = 'OPEN' AND LANES > 2`, and also `IN`, `LIKE` and `IS NULL`. A
filter with `OR`, `NOT (...)`, `BETWEEN` or a function raises
`HonuaGpConfigurationError`. For such a filter, make a layer without it and
select the features with `SelectLayerByAttribute`, which accepts all of them.

Calling `gp.configure` with the address of another server starts a clean
session: sign-in details, client options and layer names from the previous
server are dropped, so pass the new server's sign-in details with it.

The supported operations and their current limitations are listed in the
[compatibility matrix](docs/compatibility-matrix.md). The page
[Where each tool runs](docs/where-each-tool-runs.md) lists what the server
computes, what the client computes, and what happens on a large layer. Unsupported operations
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

`SpatialJoin` copies every attribute field of the join layer onto the target
features, with the value of the first match. A field whose name the target
layer also uses is named `<name>_1`. A bare layer id needs `env.workspace` to
name its service.

The tools under `gp.sa` refuse `env.extent`, `env.mask`, `env.cellSize`,
`env.snapRaster` and `env.outputCoordinateSystem`, because the server's raster
processes cannot apply them. Pass the value to `gp.sa.Clip`, `gp.sa.Resample`
or `gp.sa.ProjectRaster` instead. `Resample` ignores `env.cellSize` and
`ProjectRaster` ignores `env.outputCoordinateSystem`, because their own argument
wins.

## Editing rows with cursors

Each `with` block starts a fresh `SearchCursor` query. Before yielding rows,
`UpdateCursor` snapshots the matching SDK object IDs and reads each batch
in full. Calling `flush()` inside the loop can delete rows or change the
selection field without skipping the next page. For custom sources that
only provide `iter_features`, the cursor buffers the selected rows in memory.

```python
with gp.da.InsertCursor("honua://services/transport/0", ["name", "SHAPE@XY"]) as cursor:
    cursor.insertRow(["Start", (10, 11)])
```

`"*"` stands for every field in the layer's order, and `cursor.fields` lists
them. The layer's own shape field holds the same coordinate pair as `SHAPE@XY`.

An update writes a shape only when the script changed it. The server cannot
remove the geometry of an existing feature, so an update that sets a shape to
`None` raises `HonuaGpUnsupportedError`; delete the row and insert it again.

Point coordinates use the layer's coordinate system. Use `SHAPE@XY` or
both `SHAPE@X` and `SHAPE@Y`. Use `SHAPE@` or `SHAPE@JSON` for a complete
geometry. Incomplete or conflicting shape tokens raise
`HonuaGpConfigurationError` before the row is queued.

Insert and update cursors check the receipt count for each operation and
compare returned update and delete IDs to the submitted rows. If receipts
are missing, extra or inconsistent, `flush()` raises `ExecuteError` and
discards the submitted batch. Check what committed before retrying.

## Status

The manifest contains 11 supported entries and 29 partial entries
(40 supported/partial) + 24 stubs.

## Distribution

Releases use the repository's trusted-publishing workflow with build provenance
and a wheel SBOM. Install a published version from PyPI:

```bash
pip install honua-gp
```

The [Apache-2.0 license](LICENSE) matches `honua-sdk` and `honua-admin`.
