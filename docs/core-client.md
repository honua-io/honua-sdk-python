---
type: reference
title: "Protocol-native client methods"
description: "The original per-protocol methods kept for callers that need exact control over the request, alongside the higher-level Source facade."
resource: "https://pypi.org/project/honua-sdk/"
tags: [client, api, protocols]
---
# Core Client

> **Native application path:** [gRPC for live data and edits; PMTiles, GeoParquet and COG through the CDN](native-data-paths.md). Start there for native Python gRPC setup, signed private URLs and regeneration after changes. OGC API and GeoServices REST examples below are compatibility workflows.

The SDK keeps the original protocol-native methods for callers that need exact
server JSON, and adds typed wrappers for common early-adopter workflows.

## Service Catalog

Use `list_services()` when you need the raw `/rest/services` payload:

```python
from honua_sdk import HonuaClient

with HonuaClient("https://honua.example") as client:
    payload = client.list_services()
```

Use `list_service_summaries()` when you want typed service entries:

```python
from honua_sdk import HonuaClient

with HonuaClient("https://honua.example") as client:
    services = client.list_service_summaries()
    for service in services:
        print(service.name, service.type)
```

## Capability Discovery

Use `capabilities()` when you need the advertised data-plane protocols and
feature flags before choosing an optional surface. `supports()` checks a single
protocol or feature name:

```python
from honua_sdk import HonuaClient

with HonuaClient("https://honua.example") as client:
    capabilities = client.capabilities()

    if capabilities.supports("stac"):
        items = client.stac().items("imagery")

    if client.supports("geoservices-feature-service"):
        services = client.list_service_summaries()
```

> **Today this always takes the fallback path.** `capabilities()` requests
> `/api/v1/capabilities`, which no Honua server exposes - the server maps only
> `/api/v1/capabilities/manifest` - so the call 404s and degrades to readiness plus
> GeoServices catalog discovery. You still get a `DataPlaneCapabilities`, but its
> `features` are inferred rather than declared, and `supports()` answers from what the
> catalog implies. Tracked in
> [honua-sdk-python#237](https://github.com/honua-io/honua-sdk-python/issues/237); until
> it lands, read `GET /api/v1/capabilities/manifest` directly when you need the
> declared manifest.

## Front Door (`connect`, `layer`, `collection`)

Use `connect()` / `async_connect()` to probe server capabilities and return a
configured client with `client.discovered_capabilities` populated, then bind
layers or collections directly without descriptor boilerplate:

```python
from honua_sdk import connect

with connect("https://honua.example") as client:
    parcels = client.layer("parcels", 0)
    gdf = parcels.to_geodataframe(where="status = 'active'", format="auto")
    table = parcels.to_arrow(where="status = 'active'")
    pl_df = parcels.to_polars(where="status = 'active'")
    rel = parcels.to_duckdb(where="status = 'active'")
    for batch in parcels.iter_arrow(where="status = 'active'", page_size=1000):
        print(batch.num_rows)

    # OGC API Features collection and native gRPC source
    buildings = client.collection("buildings").to_geodataframe(limit=500)
    grpc_result = client.layer("parcels", 0, protocol="grpc").query(where="1=1")
```

In notebooks, `Source`, `Result`, and `LayerSchema` implement `_repr_html_()`,
and `Source.explore()` / `Result.explore()` delegate to `lonboard.viz` or
`GeoDataFrame.explore()` when `honua-sdk[viz]` is installed. A preview shows attribute values
as text. For a tooltip in `lonboard`, pass `map_kwargs={"show_tooltip": True}` to `explore()`. If you
turn the tooltip on later, on the map that you got, `lonboard` reads the values as HTML.

## Shared Source Queries

For application code that wants the same shape across data protocols, prefer
the shared Source/Query/Result API. `client.source(...)` binds a
`SourceDescriptor` to a reusable facade; `source.query()` collects normalized
`QueryFeature` entries, and `source.stream()`/`source.iter_features()` streams
the same normalized features:

```python
from honua_sdk import HonuaClient, Pagination, Query, SourceDescriptor, SourceLocator

with HonuaClient("https://honua.example") as client:
    parcels = client.source(
        SourceDescriptor(
            id="parcels",
            protocol="geoservices-feature-service",
            locator=SourceLocator(service_id="parcels", layer_id=0),
        )
    )

    result = parcels.query(
        Query(
            where="status = 'active'",
            fields=["objectid", "name", "status"],
            pagination=Pagination(limit=2000),
        )
    )

    for feature in result.features:
        print(feature.id, feature.properties, feature.geometry)

    native = parcels.protocol()
    metadata = native.layer_metadata(0)
```

The source facade uses canonical cross-SDK protocol ids such as
`geoservices-feature-service`, `ogc-features`, `stac`, and `odata`; common
aliases such as `feature-server`, `featureserver`, `feature-service`, and
`ogc_api_features` are accepted. The full alias table is exposed as
`honua_sdk.PROTOCOL_ALIASES` and normalized through
`honua_sdk.normalize_protocol(...)`. Python uses snake_case for query options
(`page_size`, `include_geometry`, `query_all()`), while TypeScript and .NET use
their idiomatic casing.
`SourceDescriptor.supports(...)` reflects protocol-advertised capabilities;
`source.supports(...)` reflects the normalized operations this Python facade can
execute directly. Use `source.protocol(...)` for native protocol operations that
are advertised but not normalized by the shared facade.

The compact client-level helpers remain available for existing callers and for
one-off queries. `client.query()` returns a `FeatureQueryResult`; `iter_query()`
streams normalized features from FeatureServer, OGC API Features, STAC, or
OData:

```python
from honua_sdk import FeatureQuery, HonuaClient

with HonuaClient("https://honua.example") as client:
    ogc_features = client.query(
        "parcels",
        protocol="ogc-features",
        filter="status = 'active'",
        bbox=[-180, -90, 180, 90],
        fields=["name", "status"],
        limit=2000,
    )

    odata_features = client.query(
        "4",
        protocol="odata",
        filter="Status eq 'active'",
        fields=["ObjectId", "Name"],
        limit=2000,
    )

    stac_items = client.query(
        FeatureQuery(
            source="imagery",
            protocol="stac",
            bbox=[-180, -90, 180, 90],
            limit=500,
        )
    )
```

A STAC query reads the items of one collection, which the server filters by
`bbox` and `datetime` only. A filter, a field list or a sort order raises
`HonuaCapabilityNotSupportedError`; use `client.stac().search_items(...)` for those.

Use the protocol-specific clients below when you need exact native payloads,
server-specific query options, or endpoint metadata.

`query_features()` returns the raw FeatureServer response. `query_feature_set()`
wraps the same response in a `FeatureSet` with typed `Feature` entries:

> **Legacy typed shape.** `Feature.attributes` is the raw GeoServices key-value
> shape. The canonical `Source.query()` shown above returns `QueryFeature` with
> GeoJSON-style `feature.properties`. Use `query_feature_set()` when you want
> the FeatureServer-shaped wrapper; prefer the `Source` facade in new code.

```python
from honua_sdk import HonuaClient

with HonuaClient("https://honua.example") as client:
    feature_set = client.query_feature_set(
        service_id="parcels",
        layer_id=0,
        where="status = 'active'",
        out_fields=["objectid", "name", "status"],
    )

    for feature in feature_set.features:
        print(feature.object_id, feature.attributes["name"])
```

The raw response is preserved on `FeatureSet.raw` and `Feature.raw` for fields
that are not lifted into typed attributes.

## Pagination

Use `query_features_all()` to collect a FeatureServer layer with `resultOffset`
and `resultRecordCount`. Use `client.feature_server(service_id).query_pages()`
or `query_items()` when you want to stream pages or individual typed features:

```python
from honua_sdk import HonuaClient

with HonuaClient("https://honua.example") as client:
    features = client.query_features_all(
        service_id="parcels",
        layer_id=0,
        where="1=1",
        page_size=500,
        limit=2000,
    )

    feature_server = client.feature_server("parcels")
    for page in feature_server.query_pages(layer_id=0, page_size=500, limit=2000):
        print(len(page.features), page.exceeded_transfer_limit)

    for feature in feature_server.query_items(layer_id=0, page_size=500, limit=2000):
        print(feature.object_id)
```

The helper stops when:

- the requested `limit` is reached
- `exceededTransferLimit` is absent or false

It raises `HonuaIncompleteResultError` when the server still reports more rows
but stops returning new ones. A layer may cap a page below `page_size`; the
helper continues from the rows it received.

The async client exposes the same methods:

```python
from honua_sdk import AsyncHonuaClient

async with AsyncHonuaClient("https://honua.example") as client:
    features = await client.query_features_all(
        service_id="parcels",
        layer_id=0,
        page_size=500,
    )

    async for feature in client.feature_server("parcels").query_items(layer_id=0, page_size=500):
        print(feature.object_id)
```

## Columnar results (Arrow/Parquet)

Honua FeatureServer layers serve provider-neutral GeoArrow IPC streams (`f=arrow`) and GeoParquet 1.1.0 files (`f=parquet`) for any backing store — PostGIS or cloud data warehouses (BigQuery, Snowflake, DuckDB, Databricks) — without any warehouse-specific SDK API.

Install the optional `arrow` extra (add `geopandas` to convert directly to a `GeoDataFrame`):

```bash
pip install "honua-sdk[arrow]"
pip install "honua-sdk[arrow,geopandas]"
```

Use `query_arrow()` to decode `f=arrow` directly into a `pyarrow.Table`, or `query_parquet()` to decode `f=parquet` into a `pyarrow.Table` (pass `as_table=False` for raw GeoParquet bytes without installing `pyarrow`, except for a statistics query, whose JSON answer `pyarrow` turns into Parquet). Convert columnar results via the Arrow fast path with `to_geodataframe(..., source="arrow")` (uses `geopandas.GeoDataFrame.from_arrow` when available and falls back to vectorized WKB decoding while preserving CRS metadata):

```python
from honua_sdk import HonuaClient
from honua_sdk.geopandas import to_geodataframe

with HonuaClient("https://honua.example") as client:
    # Warehouse-backed parcel analytics via GeoArrow IPC (f=arrow)
    table = client.query_arrow(
        "warehouse_parcels",
        0,
        where="assessed_value > 100000",
        out_fields=["objectid", "parcel_id", "assessed_value"],
        out_sr=4326,
    )
    gdf = to_geodataframe(table, source="arrow")
    print(gdf.crs, len(gdf))

    # GeoParquet 1.1.0 (f=parquet): decoded pyarrow.Table or raw bytes
    pq_table = client.query_parquet("warehouse_parcels", 0, where="1=1", out_sr=3857)
    raw_parquet = client.query_parquet("warehouse_parcels", 0, where="1=1", as_table=False)
```

The `Source` facade also exposes the Arrow/Parquet fast path via `source.to_geodataframe(Query(...), source="arrow")` (and `await async_source.to_geodataframe(..., source="arrow")`). `to_arrow()`, `to_polars()`, `to_duckdb()` and `to_geodataframe()` read every page and join them into one table; they raise `HonuaIncompleteResultError` if the server stops early and `HonuaError` if its pages disagree about a column type or the geometry CRS. `query_arrow()` and `query_parquet()` return the single response the server sends. A statistics query (`extra_params={"outStatistics": ...}`) returns its groups as a table too, although the server answers it in JSON. Both `HonuaClient` and `AsyncHonuaClient` raise a clear `ImportError` naming `honua-sdk[arrow]` when `pyarrow` is not installed.

Columnar query formats are optional server capabilities (`format.geoarrow` for `f=arrow` and `format.geoparquet` for `f=parquet`) tracked in `compatibility/sdk-coverage.v1.json`. Because callers opt into them explicitly rather than requiring them for core SDK operation, they do not raise the base server floor in `release/sdk-capability-baseline.json`; inspect `client.capabilities()` when negotiating format support at runtime.

## Edits

`apply_edits()` returns raw JSON. `apply_edits_result()` wraps add, update, and
delete outcomes in typed operation results:

```python
# Fragment. Needs client: HonuaClient
result = client.apply_edits_result(
    service_id="parcels",
    layer_id=0,
    updates=[
        {
            "attributes": {"objectid": 10, "status": "retired"},
        }
    ],
)

if not result.all_succeeded:
    print(result.raw)
```

`adds` and `updates` take the features you already have: a `Feature` or `QueryFeature` from a query,
a GeoJSON Feature, a mapping with `attributes` and `geometry`, or a whole GeoDataFrame.
`source.insert_cursor()` takes the same: one feature with `insert_row()`, a list or a GeoDataFrame
with `insert_rows()`. Anything else raises `HonuaInvalidFeatureError` before a request is sent.

```python
# Fragment. Needs source: Source; frame: Any
source.apply_edits(adds=frame)            # a GeoDataFrame in any EPSG or ESRI CRS

with source.insert_cursor() as cursor:
    cursor.insert_rows(frame)
```

Where the coordinates are:

| Geometry | Coordinates |
|---|---|
| `Feature` or `QueryFeature` from a query or a file | The system that the feature was read in, its `spatial_reference`. The server projects them into the layer. A new GeoJSON geometry on a feature that was read over GeoServices REST in another system than EPSG:4326 must name its own, for example with `spatialReference`. |
| GeoDataFrame with a CRS | The CRS of the frame. The server projects them into the layer. |
| GeoJSON geometry | The system that the feature or the geometry names, or else longitude and latitude, EPSG:4326. The server projects them into the layer. |
| Any geometry without a stated system in `update_row()` of a cursor | The system that the row was read in. GeoJSON is an exception when the row is not GeoJSON: it is EPSG:4326. |
| GeoServices geometry with a `spatialReference` | As stated. The server projects them into the layer. |
| Shapely geometry, a GeoServices geometry without a `spatialReference`, or a GeoDataFrame without a CRS | The coordinates of the layer. |

So you can read rows in any CRS, change them and write them back. When a query asked for a CRS and the
response does not say which one it used, the system is unknown, and a write raises
`HonuaInvalidFeatureError`. Set `spatial_reference` on the feature, or the CRS on the frame, to name it.
The shapes of such a frame carry the SRID -2 as a mark, which `to_wkb(include_srid=True)`
writes too, also after `set_crs()`.
GeoJSON that you put on a feature in another system than EPSG:4326 has to name its own system in the geometry,
as `spatialReference` or `crs`. Without that name, frames and files made from the feature have no CRS.
A write also raises it for a system without an EPSG or ESRI code, because the server would take the
coordinates for those of the layer. For a layer in such a system, send the update without its geometry.
Raw mappings from `query_features()` do not keep the system of
their response: add its `spatialReference` to each geometry.
`replace_item()`, `create_item()` and `patch_item()` of OGC API Features send the system that the item
was read in, and raise `ValueError` when it is unknown.

An edit over gRPC carries no spatial reference. The SDK checks that stated references match the layer
and raises `HonuaInvalidFeatureError` when they do not.

A `datetime`, `date` or `time` attribute is sent as ISO 8601 text, a `UUID` as text and a missing
time as null. Over HTTP, bytes, sets and NaN raise `HonuaInvalidFeatureError`, which names the field.

The SDK adds columns such as `id` when it builds a GeoDataFrame from features. It does not send them
back as attributes.

## Errors And Retries

Non-2xx HTTP responses raise `HonuaHttpError`. The exception includes:

- `status_code`
- `message`
- `body`, when the server response body can be parsed or decoded

Transport failures such as DNS, TLS, or connection errors are normalized to
`HonuaHttpError` with `status_code == 0`.

Clients retry transient responses through the shared retry transport. Retry is
limited to `429`, `502`, and `503`, with `Retry-After` support when the server
provides it. Auth failures such as `401` and `403` are not retried; refresh or
replace credentials before retrying those requests.
