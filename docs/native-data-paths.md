---
type: guide
title: "Start with gRPC and cloud-native files"
description: "Use gRPC for authenticated live data and edits, and PMTiles, GeoParquet and COG through the CDN for public and read-heavy data."
---
# Start with gRPC and cloud-native files

Build new Honua applications and finish customer migrations on the native path:
**gRPC for authenticated, live and edited data**, plus **cloud-native files for
public and read-heavy data**. The shared protobuf contract lives in
[geospatial-grpc](https://github.com/honua-io/geospatial-grpc).

## Live feature queries in Python

Install the published SDK with its gRPC extra:

```bash
pip install "honua-sdk[grpc]"
```

Set `HONUA_GRPC_TARGET` to the deployment's native gRPC host and port (for
example `grpc.example.com:443`, without an `https://` prefix). Set
`HONUA_ACCESS_TOKEN`, `HONUA_SERVICE_ID` and `HONUA_LAYER_ID` for your authorized
layer. This uses TLS; `insecure=True` is only appropriate for explicit local h2c
development, not a remote authenticated deployment.

```python
import os
from honua_sdk.grpc import HonuaGrpcClient, QueryFeaturesRequest

with HonuaGrpcClient(
    os.environ["HONUA_GRPC_TARGET"],
    bearer_token=os.environ["HONUA_ACCESS_TOKEN"],
) as client:
    page = client.query_features(QueryFeaturesRequest(
        service_id=os.environ["HONUA_SERVICE_ID"],
        layer_id=int(os.environ["HONUA_LAYER_ID"]),
        limit=10,
        include_geometry=True,
    ))
    print(page.features)
```

`HonuaGrpcClient` uses TLS by default (`grpc.ssl_channel_credentials()` when
`insecure=False`); pass `credentials=` for custom roots or client certificates.
`HonuaGrpcAsyncClient` (also exported as `AsyncHonuaGrpcClient`) provides async
queries and streaming. For long-running sessions pass a refreshable
`auth_provider` to the client; `bearer_token=` is a static token snapshot.

### Values that keep every digit

A layer published with exact types sends decimals and timestamps without
rounding them, and gRPC is the protocol that carries them in full:

| Field type | Python value |
| --- | --- |
| `DECIMAL` | `decimal.Decimal` |
| `TIMESTAMP_OFFSET` | `str`, RFC 3339 text with its offset, such as `2024-02-29T18:29:59.123456+00:00` |
| `DATE`, `TIME` | `str`, such as `2024-02-29` and `23:59:59.5` |
| `DATE_TIME` | `int`, UTC milliseconds since 1970 |

A layer published without exact types, which is the default, declares `DOUBLE`
and `DATE_TIME` for the same columns. An edit over gRPC writes a `Decimal` as an
exact value, from a feature or a GeoDataFrame. An edit over HTTP sends a JSON number, and
raises `HonuaInvalidFeatureError` for a `Decimal` with too many digits for one. An edit
over gRPC cannot write a timestamp with an offset yet, and passing an offset-aware
`datetime` raises `HonuaInvalidFeatureError` before sending.

## Native edits

Use the same TLS client for adds, updates and deletes through the versioned
native `ApplyEdits` RPC:

```python
import os
from honua_sdk.grpc import ApplyEditsRequest, Feature, HonuaGrpcClient

with HonuaGrpcClient(
    os.environ["HONUA_GRPC_TARGET"],
    bearer_token=os.environ["HONUA_ACCESS_TOKEN"],
) as client:
    result = client.apply_edits(ApplyEditsRequest(
        service_id="parks",
        layer_id=0,
        adds=[Feature(attributes={"name": "New park"}, geometry={"type": "Point", "coordinates": [-122.4, 37.8]})],
        updates=[Feature(id=42, attributes={"name": "Renamed park"})],
        deletes=[43],
        rollback_on_failure=True,
    ))
    if result.error is not None:
        print("Batch failed:", result.error.message)
    for item in result.add_results + result.update_results + result.delete_results:
        if item.error is not None:
            print(item.object_id, item.error.code, item.error.message)
```

Edit geometry accepts GeoJSON dicts, `__geo_interface__` objects (such as
Shapely geometries), or GeoServices JSON shapes in the layer's coordinate
system. Only single-ring polygons are supported for edits; polygons with holes
and multipart polygons are rejected before sending to avoid ambiguous ring
topology. The native edit contract cannot carry a spatial reference; the client
rejects `spatialReference` and unrecognized shapes before sending the mutation.

Use `await client.apply_edits(request)` with `HonuaGrpcAsyncClient`. Results retain
server order, typed per-feature errors and the batch error; inspect both before
assuming changes committed. Rollback defaults to enabled. Set
`rollback_on_failure=False` only when partial commits are intended. This client
sends each mutation once. `Source.apply_edits(..., idempotency_key=...)` repeats an
edit whose reply is lost, see [retries](retries-and-timeouts.md#edits-over-grpc).
Unsupported RPCs raise
`HonuaGrpcError` (including `UNIMPLEMENTED`); the SDK never falls back to REST.
Async task cancellation reaches the native RPC, but cancellation or a timeout
does not establish whether a mutation committed. Regenerate affected exports
after committed edits.

## Browser setup: gRPC-Web

Browsers use gRPC-Web rather than a native HTTP/2 gRPC channel. The JavaScript
SDK uses the Connect libraries with the **gRPC-Web transport**; this does not
require or imply support for the separate Connect protocol.

```bash
npm install @honua/sdk-js @bufbuild/protobuf@^2 @connectrpc/connect@^2 @connectrpc/connect-web@^2
```

Configure the deployment's HTTPS gRPC-Web endpoint and allow the application's
origin, authorization headers and gRPC-Web response headers in its CORS policy.
Use a short-lived user access token from your sign-in flow; never ship an admin
key in a browser bundle. Replace these deployment-specific values before running:

```ts doc-test=compile
import { HonuaClient } from "@honua/sdk-js/honua";

const client = new HonuaClient({
  baseUrl: "https://your-honua-server.example",
  transport: "grpc-web",
  bearerToken: "<short-lived-user-access-token>",
});
const page = await client.queryFeatures({
  serviceId: "parcels",
  layerId: 0,
  where: "1=1",
  outFields: ["*"],
  returnGeometry: true,
  resultRecordCount: 10,
});
console.log(page.features);
```

The endpoint must actually expose gRPC-Web; an ordinary REST endpoint or an
HTTP/2-only native gRPC listener is insufficient. Configure token renewal through
the SDK's auth provider for a long-running session. Setting `transport` explicitly
matters: the JavaScript client's default remains REST for existing applications.

## Public files and private snapshots

Ordinary gRPC calls are POST requests and are not CDN-cacheable. Publish public,
read-heavy data as versioned files, then use a format-aware reader that requests
only the needed byte ranges through the CDN:

| Data | Native file | Reader |
| --- | --- | --- |
| Map tiles | PMTiles | PMTiles-capable map renderer |
| Vector extracts and analytics | GeoParquet | GeoParquet / Arrow tooling |
| Raster imagery | Cloud Optimized GeoTIFF (COG) | COG-aware raster reader |

Configure object storage and the CDN to support HTTP range requests (including
`206 Partial Content` and `Content-Range`), preserve the file bytes, and allow
browser CORS access where needed. A plain full-file download is still possible;
partial reads depend on the reader and the file's layout.

For private files, authorize the user first and return a short-lived **signed
URL** scoped to the permitted object. The reader uses that URL for its range
requests. Keep private responses out of shared public caches unless the CDN
enforces the same authorization; configure signing, cache keys and expiry with
the deployment operator. Refresh the signed URL when it expires, including
during multi-request reads, and do not put it in logs or source control.

**Reader limitation:** the current JS SDK COG integration rejects URLs containing
query parameters, including typical presigned URLs. Its COG example therefore
cannot read those private objects directly. Choose a COG reader that supports
your signed URLs; do not remove their signatures or make private data public to
work around this restriction.

After edits, regenerate the affected files and publish a new immutable version
(for example a generation-specific object key). Update the application's catalog
or manifest only after publication succeeds; acquire a new signed URL for that
version. A signed URL controls access, not freshness. An old file does not change
when the live layer changes. Keep gRPC as the source for current authorized
reads and writes while a new snapshot is being built.

Use GeoParquet-capable analytics tools such as GeoPandas for vectors and
COG-aware tools such as Rasterio for imagery; use a PMTiles-capable viewer for
tiles. These are format readers, not additional methods on `HonuaGrpcClient`.
The SDK's GeoPandas and raster extras do not imply that every operation performs
bounded HTTP range reads; choose and configure a reader for that workload.

## Compatibility during coexistence

OGC API and GeoServices REST clients remain supported for third-party tools and
existing applications that cannot yet migrate. Their examples demonstrate
**compatibility**, not the target architecture for a new Honua application.
Keep them during coexistence, then move application data access to gRPC and
cloud-native files. Control-plane administration and capabilities outside the
feature data path retain their own documented contracts.
