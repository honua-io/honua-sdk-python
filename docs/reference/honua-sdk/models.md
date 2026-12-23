---
type: reference
title: "honua-sdk models"
description: "Generated API reference for the request and result types the data-plane client exchanges."
resource: "https://pypi.org/project/honua-sdk/"
tags: [api-reference, models]
---
# honua-sdk › Models

These dataclasses make up the canonical request/response shape.
[`Query`][honua_sdk.Query] is the **input** type — it captures filter,
projection, and pagination intent in a protocol-agnostic way.
[`Result[QueryFeature]`][honua_sdk.Result] is the **canonical output**:
each feature exposes GeoJSON-shaped ``.geometry`` and ``.properties`` plus
the resolved ``protocol`` and ``source`` tags.

[`FeatureQuery`][honua_sdk.FeatureQuery] and
[`FeatureQueryResult`][honua_sdk.FeatureQueryResult] are the legacy
GeoServices-flavoured shape, where each feature has ``.attributes``
(raw GeoServices field bag) rather than ``.properties`` — they remain
on the public API for the existing ``HonuaClient.query`` /
``iter_query`` dispatcher and to keep typed access to FeatureServer
responses. New code should prefer ``Query`` / ``Result[QueryFeature]``
via the [Source facade](source-facade.md).

```python
# Fragment. Needs client: HonuaClient; descriptor: SourceDescriptor
from honua_sdk import Pagination, Query

q = Query(
    where="status = 'active'",
    fields=["objectid", "name"],
    pagination=Pagination(limit=100),
)
for feature in client.source(descriptor).iter_features(q):
    print(feature.id, feature.properties)
```

**See also**: [Source facade](source-facade.md) for the entry point that consumes
these models, [Errors](errors.md) for the exception hierarchy raised on
failure, and [Pagination](../../pagination.md) for how `Result.exceeded_transfer_limit` /
`Result.total_count` map to FeatureServer, OGC Features, STAC, and OData
signals and how `Query.pagination` configures the pagination loop.

## Geometry, schema, and GeoDataFrame ergonomics

For geoprocessing workflows, the typed feature models carry a first-class
geometry bridge and the source facade exposes typed layer schema and cursors:

* [`Feature`][honua_sdk.Feature] / [`QueryFeature`][honua_sdk.QueryFeature]
  expose `.to_shapely()`, a cached `.geometry_shape`, and the
  `__geo_interface__` protocol — Shapely geometry directly off the typed
  feature, for both GeoServices REST JSON and GeoJSON
  sources. Shapely stays an optional dependency.
* [`LayerSchema`][honua_sdk.LayerSchema] (with typed
  [`Field`][honua_sdk.Field] / [`Extent`][honua_sdk.Extent]) is the
  `Source.schema()` /
  `feature_server.schema()` parse FeatureServer layer metadata into typed
  fields, normalized geometry type, resolved SRID, and a typed extent.
* `Result.to_geodataframe()` / `Source.to_geodataframe(...)` are the
  Spatially-Enabled-DataFrame equivalent: one call from a query result to a
  GeoPandas `GeoDataFrame` (requires the `geopandas` extra).
* `Source.search_cursor` / `update_cursor` / `insert_cursor` (see the
  [Source facade](source-facade.md)) provide cursor helpers over streaming
  queries and batched `apply_edits`.

::: honua_sdk.Query
::: honua_sdk.Result
::: honua_sdk.QueryFeature
::: honua_sdk.Feature
::: honua_sdk.LayerSchema
::: honua_sdk.Field
::: honua_sdk.Extent
::: honua_sdk.ServiceAddress
::: honua_sdk.SourceDescriptor
::: honua_sdk.SourceLocator
::: honua_sdk.FeatureQuery
::: honua_sdk.FeatureQueryResult
