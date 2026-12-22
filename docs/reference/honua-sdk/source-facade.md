---
type: reference
title: "honua-sdk source facade"
description: "Generated API reference for the Source abstraction that normalises querying across protocols."
resource: "https://pypi.org/project/honua-sdk/"
tags: [api-reference, source-facade]
---
# honua-sdk › Source facade

The canonical entry point for portable code is the ``Source`` facade —
``client.source(SourceDescriptor(...)).query(Query(...))`` returns a
[`Result[QueryFeature]`][honua_sdk.Result] regardless of whether the
underlying source is a GeoServices FeatureServer, an OGC Features collection,
a STAC catalog, or an OData entity set. Prefer this path when you want
behaviour that is consistent across protocols; reach for the
protocol-specific clients (``feature_server(...)``, ``ogc_features()``,
``stac()``, ``odata()``) when you need protocol-native operations not
covered by the canonical surface.

See [Protocol examples](../../protocol-examples.md) for side-by-side recipes
that show the same query running against each supported protocol via the
facade.

```python
from honua_sdk import Query, SourceDescriptor, SourceLocator

descriptor = SourceDescriptor(id="svc", protocol="geoservices-feature-service",
                              locator=SourceLocator(service_id="svc", layer_id=0))
result = client.source(descriptor).query(Query(where="1=1"))
```

## Bind a discovered Service URL

`SourceLocator.url` binds GeoServices queries, edits, metadata and protocol
access to a returned service-level URL. It takes precedence over `service_id`.
`SourceDescriptor.id` and result source identities stay logical and stable.

```python
descriptor = SourceDescriptor(
    id="parcels",
    protocol="geoservices-feature-service",
    locator=SourceLocator(
        service_id="parcels", layer_id=0,
        url="/rest/services/Survey/Parcels/FeatureServer",
    ),
)
result = client.source(descriptor).query(Query(where="1=1"))
```

For the legacy query dispatcher, supply `FeatureQuery.service_url` alongside
its logical `source`. That URL option is specific to FeatureServer queries;
other query protocols keep their existing identifiers and links.

## Cursor helpers

For geoprocessing workflows the facade exposes cursor helpers over streaming
queries and batched `apply_edits`:

```python
source = client.source(descriptor)

# SearchCursor: lazily iterate (attrs, geometry) rows; the geometry field selects geometry.
for name, shape in source.search_cursor(["NAME", "SHAPE@"], where="POP > 1000"):
    ...

# UpdateCursor: iterate rows, edit, write back in batches.
with source.update_cursor(where="STATUS = 'stale'") as cursor:
    for row in cursor:
        cursor.update_row(row, attributes={"STATUS": "reviewed"})

# InsertCursor: batched feature inserts.
with source.insert_cursor() as cursor:
    cursor.insert_row({"NAME": "New"}, {"x": -100.0, "y": 40.0})
```

An update keeps the row's original `OBJECTID`. Passing a different ID in
`attributes` raises `ValueError`. To replace the geometry, pass `geometry`
explicitly in the layer's coordinate system. Attribute-only updates omit
geometry, even when you read the row in a projected coordinate system.
Only supplied attributes and the row ID are sent. You can reuse a row for a
later geometry change without restoring its old attributes. Cursors copy
nested values when you queue each edit.

Synchronous write cursors flush when they reach `batch_size`. Async cursors
buffer rows until `await cursor.flush()` or a normal `async with` exit, then
submit at most `batch_size` rows per request. Call `flush()` periodically to
bound memory usage. It returns the last result, or `None` for an empty queue.
Use `cursor.results` to inspect each batch response. If the server returns
object IDs for updates, each must match the row submitted at that position.

A failed flush raises an exception. The cursor never queues a submitted batch
for replay. If a response is incomplete or malformed, reconcile the rows with
the server before retrying. During an explicit flush, any later batches stay
queued. If an exception escapes the context, including during the final flush,
the cursor discards unsent rows. Earlier writes may already have committed.

For gRPC feature and Arrow streams, use `source.stream(limit=2)` or
`Query(pagination=Pagination(limit=2))` to cap the total number of rows.
Import `Query` and `Pagination` from `honua_sdk`. Use `max_pages` to cap
the number of server pages, including the initial update cursor selection.
A zero page limit reads no pages. Setting `page_size` alone leaves the
stream uncapped.

`Source.schema()` returns a typed [`LayerSchema`][honua_sdk.LayerSchema]
(`desktop GIS API.Describe` analogue) and `Source.to_geodataframe(...)` returns a GeoPandas
`GeoDataFrame` in one call (the Spatially-Enabled-DataFrame equivalent; requires
the `geopandas` extra).

**See also**: [Models](models.md) for the `Query` / `Result` shapes, and
[Core client model](../../core-client.md) for how the facade composes over the
underlying clients.

::: honua_sdk.source.Source
::: honua_sdk.source.AsyncSource
::: honua_sdk.cursors.SearchCursor
::: honua_sdk.cursors.UpdateCursor
::: honua_sdk.cursors.InsertCursor
::: honua_sdk.cursors.Row
