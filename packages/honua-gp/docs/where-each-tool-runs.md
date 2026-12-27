---
type: reference
title: "Where each honua-gp tool runs"
description: "For every honua-gp tool: the server process it calls, what the client computes, and what happens on a layer larger than one page."
resource: "https://github.com/honua-io/honua-sdk-python/tree/trunk/packages/honua-gp"
tags: [honua-gp, geoprocessing, performance]
---
# Where each honua-gp tool runs

A tool can run on the server, on the client, or on both. This page says which, so that you can plan for the size of
your layers.

- **Server only**: the client names the input, or passes on the data you supply, and the server computes the result.
- **Mixed**: the server does part of the work. The client does the rest: it reads rows of your layer, computes values, or
  both.
- **Client only**: no data is read and the server computes nothing.

A server returns a layer in pages. Every tool reads all the pages it needs, or raises an error. No tool uses only the
first page or a sample.

| Where | Tools |
| --- | --- |
| Server only | 20 |
| Mixed | 18 |
| Client only | 2 |

## Limits on large layers

- **Inline inputs.** The tools marked *inline* read every row of their input layers and send them in one request. The
  server refuses a request over its size limit (25 MiB by default) with HTTP 413, and the tool raises `ExecuteError`.
  Limit the input with a filter or a selection.
- **Named inputs.** `Buffer`, `SpatialJoin`, `Dissolve` and `Project` name the layer, and the server reads it. When the
  input or the result is over a server limit, the job fails and `ExecuteError` gives the limit.
- **Reads.** Cursors read page by page. The NumPy tools, `GetCount` and the inline tools hold all the rows in
  memory. So does `SelectLayerByLocation` for the layer in `select_features`.

## analysis

| Tool | Where | Server process | Computed on the client | Layer larger than one page | Server process for the client part |
| --- | --- | --- | --- | --- | --- |
| `analysis.Buffer` | Server only | `analytics.buffer-aggregate` | Nothing | The server reads the whole layer | Not needed |
| `analysis.Clip` | Mixed | `overlay.clip` | Reads all rows of both layers (*inline*) | All pages are read | None that reads two stored layers |
| `analysis.Intersect` | Mixed | `overlay.intersect` | Reads all rows of both layers (*inline*) | All pages are read | None that reads two stored layers |
| `analysis.Union` | Mixed | `overlay.union` | Reads all rows of both layers (*inline*) | All pages are read | None that reads two stored layers |
| `analysis.Erase` | Mixed | `overlay.erase` | Reads all rows of both layers (*inline*) | All pages are read | None that reads two stored layers |
| `analysis.SpatialJoin` | Mixed | `analytics.spatial-join` | Takes the first match of each joined field. When both layers use a field name, reads the target rows to keep both values | The server reads both layers; the client reads all pages of the target | None: the process returns every match as a list |
| `analysis.Near` | Mixed | `proximity.near` | Reads all rows of both layers (*inline*) | All pages are read | None that reads two stored layers |

## management

`CalculateField`, `Append` and `Near` do not edit the layer on the server. The name refers to the result for the rest
of the session. Use `da.UpdateCursor` or `da.InsertCursor` to change the layer.

| Tool | Where | Server process | Computed on the client | Layer larger than one page | Server process for the client part |
| --- | --- | --- | --- | --- | --- |
| `management.MakeFeatureLayer` | Client only | none | Records a name, a filter and a source | No rows are read | Not needed |
| `management.MakeTableView` | Client only | none | Records a name, a filter and a source | No rows are read | Not needed |
| `management.SelectLayerByAttribute` | Mixed | none (layer query) | Combines the matching ids with the earlier selection | All matching ids are read | None |
| `management.SelectLayerByLocation` | Mixed | none (layer query) | Reads all rows of the `select_features` layer, sends one query for each of its geometries and combines the ids | All pages of `select_features` and all matching ids are read. An inverted selection also reads every id of the layer | None that returns a selection |
| `management.CalculateField` | Mixed | `transform.computed-field` | Reads all rows (*inline*) | All pages are read | None that reads a stored layer |
| `management.Append` | Mixed | `data-management.append` | Reads all rows of both layers (*inline*) | All pages are read | None that reads two stored layers |
| `management.Merge` | Mixed | `overlay.merge` | Reads all rows of both layers (*inline*) | All pages are read | None that reads two stored layers |
| `management.Dissolve` | Mixed | `generalization.dissolve`, or `geometry.dissolve` for a job result | Nothing for a layer. For a job result, encodes the geometries and adds the group values | The server reads the whole layer | Not needed for a layer; none for a job result |
| `management.Project` | Server only | `conversion.feature-project` | Nothing | The server reads the whole layer | Not needed |
| `management.GetCount` | Mixed | none (layer query) | Counts the rows, which it reads with their geometry. With a selection, reads only the ids | All pages are read | None, but a layer query can return the count alone |
| `management.ListFields` | Mixed | none (layer description) | Applies `wild_card` and `field_type` to the list of fields | No rows are read | Not needed |
| `management.Describe` | Server only | none (layer description) | Nothing | No rows are read | Not needed |

## da

| Tool | Where | Server process | Computed on the client | Layer larger than one page | Server process for the client part |
| --- | --- | --- | --- | --- | --- |
| `da.SearchCursor` | Mixed | none (layer query) | The centroid for `SHAPE@XY`, `SHAPE@X` and `SHAPE@Y` | Pages are read as you iterate | `geometry.centroid`, one geometry in each job |
| `da.UpdateCursor` | Mixed | none (layer query and edits) | The same centroids; your script changes the rows | Ids are read first, then the rows page by page | `geometry.centroid`, one geometry in each job |
| `da.InsertCursor` | Server only | none (layer edits) | Nothing | No rows are read | Not needed |
| `da.TableToNumPyArray` | Mixed | none (layer query) | Builds the array | All pages are read | None |
| `da.FeatureClassToNumPyArray` | Mixed | none (layer query) | Builds the array and the same centroids | All pages are read | `geometry.centroid`, one geometry in each job |

## sa

These tools need a server with a native raster worker. Without one, the server refuses the request and the tool raises
`ExecuteError`.

A raster tool names a registered raster, or sends the bytes that you supply. `Mosaic` and `RasterCalculator` accept
only bytes. No tool reads part of a raster. `Idw`
and `ZonalStatisticsAsTable` send all the points or zones that you supply.

| Tool | Where | Server process | Computed on the client | Layer larger than one page | Server process for the client part |
| --- | --- | --- | --- | --- | --- |
| `sa.Slope` | Server only | `surface.slope` | Nothing | No rows are read | Not needed |
| `sa.Aspect` | Server only | `surface.aspect` | Nothing | No rows are read | Not needed |
| `sa.Hillshade` | Server only | `surface.hillshade` | Nothing | No rows are read | Not needed |
| `sa.Contour` | Server only | `surface.contour` | Nothing | No rows are read | Not needed |
| `sa.Viewshed` | Server only | `surface.viewshed` | Nothing | No rows are read | Not needed |
| `sa.Roughness` | Server only | `surface.roughness` | Nothing | No rows are read | Not needed |
| `sa.TPI` | Server only | `surface.rugosity-tpi` | Nothing | No rows are read | Not needed |
| `sa.TRI` | Server only | `surface.rugosity-tri` | Nothing | No rows are read | Not needed |
| `sa.Clip` | Server only | `raster.clip` | Nothing | No rows are read | Not needed |
| `sa.Mosaic` | Server only | `raster.mosaic` | Nothing | No rows are read | Not needed |
| `sa.Reclassify` | Server only | `raster.reclassify` | Nothing | No rows are read | Not needed |
| `sa.ProjectRaster` | Server only | `raster.reproject` | Nothing | No rows are read | Not needed |
| `sa.Resample` | Server only | `raster.resample` | Nothing | No rows are read | Not needed |
| `sa.RasterCalculator` | Server only | `raster.map-algebra` | Nothing | No rows are read | Not needed |
| `sa.Idw` | Server only | `raster.interpolate-idw` | Nothing | No rows are read | Not needed |
| `sa.ZonalStatisticsAsTable` | Server only | `raster.zonal-statistics` | Nothing | No rows are read | Not needed |

## Other names for these tools

`management.Clip`, `management.Mosaic`, `management.ProjectRaster` and `management.Resample` are the `sa` tools of the same
name. `management.MosaicToNewRaster` is `sa.Mosaic`, and `management.CopyFeatures` is `management.Copy`.

## Tools that raise an error

These names exist so that a script fails with a clear error. They call no process and compute nothing.

`analysis.NearestNeighbor`, `analysis.TabulateIntersection`, `analysis.MultipleRingBuffer`, `analysis.PointDistance`,
`analysis.SummarizeWithin`, `analysis.SymmetricalDifference`, `analysis.Update`, `analysis.Identity`,
`management.AddField`, `management.DeleteField`, `management.Copy`, `management.Delete`, `management.Rename`,
`management.CreateFeatureclass`, `management.CreateTable`, `management.Sort`, `da.Editor`, `da.Walk`,
`da.NumPyArrayToTable`, `da.NumPyArrayToFeatureClass`, `da.ExtendTable`, `sa.Kriging`, `sa.Histogram`,
`sa.SpectralIndex`.

## Server processes without a tool

The server publishes 86 processes. The tools use 30, counting `honua-geoprocessing`, which carries every raster tool's
request. These 56 have no tool:

`analytics.buffer-aggregate-managed`, `analytics.cluster-managed`, `analytics.density-managed`,
`analytics.hotspot-managed`, `analytics.spatial-join-managed`, `conversion.geometry-format`, `conversion.polygonize`,
`conversion.raster-format`, `conversion.raster-reproject`, `conversion.rasterize`, `data-management.copy-features`,
`enrichment.enrich`, `gdal.gdalwarp`, `gdal.ogr2ogr`, `generalization.simplify-layer`, `geometry.area`,
`geometry.buffer`, `geometry.centroid`, `geometry.clip`, `geometry.convex-hull`, `geometry.difference`,
`geometry.intersect`, `geometry.length`, `geometry.make-valid`, `geometry.project`, `geometry.simplify`,
`geometry.snap`, `geometry.union`, `imagery.classify`, `import.dataset`, `overlay.split`, `pcloud.translate`,
`proximity.euclidean-allocation`, `proximity.euclidean-distance`, `proximity.near-table`, `raster.histogram`,
`raster.interpolate-kriging`, `raster.spectral-index`, `raster.statistics`, `routing.closest-facilities`,
`routing.location-allocation`, `routing.od-cost-matrix`, `statistics.calculate`, `statistics.frequency`,
`statistics.summarize`, `transform.aggregate`, `transform.attribute-cast`, `transform.attribute-filter`,
`transform.attribute-join`, `transform.attribute-rename`, `transform.clip`, `transform.dedup`, `transform.pivot`,
`transform.reproject`, `transform.spatial-filter`, `transform.unpivot`.
