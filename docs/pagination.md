---
type: reference
title: "How pagination works"
description: "How the Source facade represents paging across protocols that disagree about it, and what to expect when a server truncates a result set."
tags: [pagination, source-facade]
---
# Pagination

> **Native application path:** [gRPC for live data and edits; PMTiles, GeoParquet and COG through the CDN](native-data-paths.md). Start there for native Python gRPC setup, signed private URLs and regeneration after changes. OGC API and GeoServices REST examples below are compatibility workflows.

This deep-dive explains how the Source facade represents pagination, how
each underlying protocol's pagination signals are normalized, and how to
choose between collected and streaming query patterns.

The behaviour described here is implemented in `honua_sdk.source` and the
protocol pagination wrappers it delegates to.

## Canonical signals on `Result`

`source.query(...)` returns a [`Result[QueryFeature]`][honua_sdk.Result] whose
`exceeded_transfer_limit` and `total_count` fields come from protocol paging
signals. The collector also keeps the first coordinate reference system that the
server states: `spatialReference` for GeoServices and gRPC responses, the
`Content-Crs` header for OGC API Features, and the `crs` member of the geometry
for OData. It is available as `result.raw["spatialReference"]`, and Arrow and
GeoPandas label coordinates with it. A requested `crs` is never used as the label.
If you ask for a `crs` and the response states none, the result has no CRS label.

`crs` works on GeoServices, OGC API Features and gRPC sources. OData returns
coordinates only in the CRS that the Layer is stored in, so an OData source
accepts that `crs` and no other. The SDK reads the Layer once to compare the two.
Any other `crs` over OData, and every `crs` on a STAC source, raises
`HonuaCapabilityNotSupportedError`, as does any other option that a protocol
cannot carry, such as `include_geometry=False` outside GeoServices and gRPC. A
STAC source filters by `bbox`, and by `datetime` in `extra_params`. Its items
endpoint has no other filter, field list or sort order, so `where`, `cql_filter`,
`fields` and `order_by` raise the same error.

OGC API Features returns coordinates in the axis order that the CRS defines, and
`result.features` keeps them that way. WGS 84 is requested as CRS84, so longitude
comes first; EPSG:2193, for example, puts north first. GeoPandas and Arrow
conversions always hold x, y, so they turn the coordinates of such a CRS. To look
up the axis order of a CRS other than WGS 84 or Web Mercator they need `pyproj`,
which `honua-sdk[geometry]` installs.

`create_item`, `replace_item` and `patch_item` of `client.ogc_features()` take the
coordinate system of the geometry as `crs` and send it in the `Content-Crs` header.
The coordinates are in the axis order that the CRS defines, so `"EPSG:4326"` means
latitude first and `"CRS84"` longitude first. Without `crs` the client sends the
`coordRefSys` of the feature, which `item(...)` sets. The features of a page state it
only once, on the page, so name the `crs` when you write one of them back. A geometry
without either is read as longitude, latitude.

If a feature already has a property named `geometry`, both conversions keep it
and choose the first unused name for the geometry column, starting with `geometry_1`.

When the server does not advertise a total count, `total_count` is `None`.
Use `len(result.features)` for the number of returned features; a result with a
`limit` can contain fewer features than the server has in total.

## Per-protocol pagination signals

| Protocol | "More data" signal | "Total" signal | Next-page mechanic |
|----------|--------------------|----------------|--------------------|
| GeoServices FeatureServer | `exceededTransferLimit: true` | `count` query | `resultOffset` / `resultRecordCount` |
| GeoArrow and GeoParquet pages | rows read below the match count | one count-only request | `resultOffset` advanced by the rows received |
| OGC API Features | `next` link relation | `numberMatched` | `next` link URL (server-rendered) |
| STAC | `next` link relation | `numberMatched` | `next` link URL |
| Native gRPC | unary `exceeded_transfer_limit` | count-only request | unary `offset` advanced by the rows received, or stream until `is_last_page` |
| OData | `@odata.nextLink`, or rows below `@odata.count`; with neither, a read goes on until a page is empty | `@odata.count` | `@odata.nextLink` URL, or `$skip` advanced by the rows received |

The Source facade normalizes these onto `Result.exceeded_transfer_limit`
and `Result.total_count`; the protocol-specific raw response remains
available via `result.raw_legacy` (and `result.features[i].raw` per
feature) for callers who need the underlying mechanics.

A filter can be longer than a URL may be. GeoServices sources then send a form
`POST`, and OData sources send the read in the body of a `$batch` request. A long
list of `ids` on an OData or gRPC source is read in several requests. An order, an
offset or statistics cover the whole selection, so such a query stays in one request.

## Iterator vs collected patterns

Three patterns are supported on every `Source`:

| Call | Returns | Use when |
|------|---------|----------|
| `source.query(q)` | `Result[QueryFeature]` (collected) | The result fits in memory and you want signals (`exceeded_transfer_limit`, `total_count`). |
| `source.query_all(q)` | `tuple[QueryFeature, ...]` | You want every page collected into memory, no signals needed. |
| `source.stream(q)` / `source.iter_features(q)` | `Iterator[QueryFeature]` | You want to drain a large result set without buffering all pages. |

The async counterpart (`AsyncSource`) exposes the same three: `await
source.query(...)`, `await source.query_all(...)`, and `async for
feature in source.stream(...)`.

## Native gRPC

A gRPC `source.query()` requests unary pages until the server reports no more
rows, and raises `HonuaIncompleteResultError` if the server stops advancing.
`page_size` sets the rows per request. `query_all()` collects the stream
instead, and `stream()` and `iter_arrow()` process it incrementally.
The stream starts at `offset`. The server chooses each page size. The SDK
clips the final page to the remaining row `limit`. If the stream closes before
its last page, the read raises `HonuaIncompleteResultError`.
Omit `limit` to read all matching rows. Setting `limit=0` reads no rows, and a
negative `limit` raises `ValueError`, over every protocol.

Every table of `iter_arrow()` has the columns that the layer declares, with the same
types, also when a table has no value or no row. A JSON field is a text column there.

Count-only and statistics queries use the unary RPC. A count of zero is
a valid total. If the server provides no total on a feature response,
`total_count` remains `None`.

## Configure `Query.pagination`

Construct `Query` with a `Pagination` object. `Query.page_size`,
`Query.limit` and `Query.offset` are read-only accessors, not constructor
arguments.

- **`page_size`** — maximum features requested per HTTP round-trip.
  Forwarded to FeatureServer's `resultRecordCount`, OGC/STAC's `limit`,
  and OData's `$top` (subject to server-side caps).
- **`limit`** — maximum number of rows for the whole read. Without a
  `limit`, a read continues until it has the last matching row, however
  many pages that takes.
- **`offset`** — first row to read.

```python
# Fragment. Needs client: HonuaClient; source: Source; process: Callable[[Any], None]
from honua_sdk import Pagination, Query

q = Query(where="1=1", pagination=Pagination(page_size=500, limit=10_000))
for feature in source.iter_features(q):
    process(feature)

# Every matching row:
for feature in client.iter_query("parcels", page_size=1000):
    process(feature)
```

## When a read cannot finish

A read either reaches the last row or raises
[`HonuaIncompleteResultError`][honua_sdk.errors.HonuaIncompleteResultError].
Every paged protocol follows this rule, including portal search, replica
changes and the admin lists. A read raises when the server returns the
previous page again, repeats a link to the next page, or stops sending rows
while it still reports more. The error holds `rows_read` and `resume_offset`,
the offset of the first row that was not read. Rows already yielded by
`stream()` or `iter_features()` stay valid.

Rows without an ID are compared by their content, so a page of equal rows can look
like the page before it. The read then relies on the match count or on the links that
the server sends, for as long as it sends them. A server that sends neither cannot show that it honours the offset,
and the read raises. A server that refuses to count is read without a count. Page through such a layer with a filter or field list that keeps
an ID or another distinct value in each row.

```python
# Fragment. Needs source: Source
from honua_sdk import HonuaIncompleteResultError

try:
    features = source.query_all(page_size=1000)
except HonuaIncompleteResultError as error:
    print(error.reason, error.rows_read)
    rest = source.query_all(page_size=1000, offset=error.resume_offset)
```

## Spatial filters and statistics

`client.query` / `Source.query` accept an arbitrary-geometry spatial
filter and server-side statistics on the GeoServices FeatureServer path,
mirroring GeoServices REST's `query(geometry=..., spatial_relationship=...)` and
desktop GIS API summary-statistics queries.

```python
# Fragment. Needs client: HonuaClient
# "Select by location": features WITHIN a polygon (GeoServices REST JSON, GeoJSON, or
# any shapely/`__geo_interface__` geometry are accepted).
result = client.query(
    "parcels",
    spatial_filter={
        "geometry": {"type": "Polygon", "coordinates": [[[0, 0], [0, 1], [1, 1], [0, 0]]]},
        "relationship": "within",     # intersects / within / contains / crosses / touches / overlaps / within-distance
        "in_sr": 4326,
    },
)

# Within-distance ("buffer" select):
client.query(
    "stations",
    spatial_filter={"geometry": {"x": -73.0, "y": 40.7}, "relationship": "within-distance",
                    "distance": 500, "units": "meters"},
)

# Server-side statistics + group-by:
summary = client.query(
    "parcels",
    out_statistics=[{"statistic_type": "sum", "on_statistic_field": "area", "out_statistic_field_name": "total_area"}],
    group_by="zone",
)

# Distinct values / count-only:
client.query("parcels", return_distinct_values=True, fields="zone")
client.query("parcels", where="area > 1000", return_count_only=True)
```

On the `Source` facade these route through `Query.spatial_filter` and the
`Query.aggregation` mapping (`out_statistics` / `group_by` /
`return_distinct_values` / `return_count_only`). A source whose protocol cannot
carry a spatial filter or distinct values raises
`HonuaCapabilityNotSupportedError` rather than silently dropping the option.

### Statistics over OGC API Features and OData

These protocols have no statistics by group that cover a large layer. The SDK
reads the fields it needs from every matching row and computes the same groups.
`order_by`, `offset` and `limit` apply to the groups. `result.degraded` says
that the statistics did not come from the server and how many rows were read:

```python
from honua_sdk import HonuaClient, Query

with HonuaClient("https://honua.example") as client:
    result = client.collection("parcels").query(
        Query(
            aggregation={
                "out_statistics": [
                    {"statistic_type": "count", "on_statistic_field": "objectid", "out_statistic_field_name": "parcels"}
                ],
                "group_by": "zone",
            },
        )
    )
    for row in result.aggregate_rows:
        print(row["zone"], row["parcels"])
    for degraded in result.degraded:
        print(degraded.capability, degraded.reason)
```

Nulls do not count, `stddev` and `var` are those of a sample, and a null group
comes last. A filter keeps the read small. `Source.stream` refuses statistics,
because they need every row first.

## Worked recipes

### Stream all features into geopandas

```python
from honua_sdk import HonuaClient, Pagination, Query, SourceDescriptor, SourceLocator

with HonuaClient("https://example.com") as client:
    parcels = client.source(
        SourceDescriptor(
            id="parcels",
            protocol="geoservices-feature-service",
            locator=SourceLocator(service_id="parcels", layer_id=0),
        )
    )
    result = parcels.query(Query(where="status='active'", pagination=Pagination(page_size=2000)))
    gdf = result.to_geodataframe()
    print(gdf.crs, len(gdf))
```

For very large datasets, prefer `stream()` plus a row-wise builder so
you don't materialize every page at once:

```python
# Fragment. Needs parcels: Source
features = list(parcels.iter_features(Query(where="1=1", pagination=Pagination(page_size=2000))))
```

### Cap pagination for a preview UI

```python
# Fragment. Needs parcels: Source
preview = parcels.query(Query(where="1=1", pagination=Pagination(page_size=50, limit=50)))
# `preview.exceeded_transfer_limit` tells you whether to render a
# "load more" affordance. `preview.total_count` is the server's count
# (numberMatched / @odata.count / FeatureServer count) when advertised.
```

### Resume from a known offset

`Pagination.offset` sets the starting offset and is exposed through the
read-only `Query.offset` accessor. It maps to `resultOffset` for
FeatureServer, `$skip` for OData, and `offset` otherwise. Use it to resume
a paginated drain:

```python
# Fragment. Needs parcels: Source
checkpoint = 4_000
result = parcels.query(Query(where="1=1", pagination=Pagination(page_size=1000, offset=checkpoint)))
```

OGC Features and STAC servers that advertise `next` links typically
prefer link-following over explicit offsets — the protocol clients
honour the server's `next` link automatically when you call
`source.stream(...)`.

## See also

- [Retries and timeouts](retries-and-timeouts.md) — what happens when a
  pagination round-trip fails partway through.
- [`Query`][honua_sdk.Query] / [`Result`][honua_sdk.Result] — the
  canonical request/response shapes.
- [Protocol examples](protocol-examples.md) — side-by-side recipes for
  each supported protocol.
