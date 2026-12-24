---
type: guide
title: "Raster, COG sessions, OGC Coverages, and WCS 2.0"
description: "Read Cloud-Optimized GeoTIFFs via bounded HTTP Range sessions or managed tile routes, fetch typed OGC API Coverages and WCS 2.0 subsets, and handle 413/429/501 raster admission responses."
tags: [python, raster, cog, coverages, wcs]
---
# Raster, COG Sessions, OGC Coverages, and WCS 2.0

> **Native application path:** [gRPC for live data and edits; PMTiles, GeoParquet and COG through the CDN](native-data-paths.md). Direct COG Range sessions read cloud-stored imagery without downloading full files; OGC API Coverages and WCS 2.0 provide server-side subsetting and format negotiation.

## Direct COG sessions (`CogSession` / `AsyncCogSession`)

`CogSession` (sync, generated from `_async_cog.AsyncCogSession` and re-exported with its async twin from `honua_sdk.cog`) opens a Cloud-Optimized GeoTIFF lazily over HTTP Range requests. It validates `HTTP 206 Partial Content`, `Content-Range`, `ETag` stability, and request/byte limits, refusing whole-file `HTTP 200` responses.

Pure-Python direct tile decoding supports `LOCAL_PURE_PYTHON_COMPRESSIONS` (`NONE`, `DEFLATE`) plus TIFF predictors 1, 2 (horizontal differencing), and 3 (floating-point differencing for `float32`/`float64`). When optional `honua-sdk[raster]` codecs (`rasterio`, `imagecodecs`, `zstandard`, or `Pillow`) are installed, `read_window(...)` also decodes `LOCAL_OPTIONAL_CODEC_COMPRESSIONS` (`LZW`, `ZSTD`, `JPEG`, `WEBP`) within the same bounded byte and pixel budgets. `SERVER_SUPPORTED_COMPRESSIONS` (`NONE`, `DEFLATE`, `LZW`, `ZSTD`, `JPEG`) mirrors Honua Server's direct-serve COG support matrix.

```python
from honua_sdk import CogSession
from honua_sdk.cog import CogSessionOptions, CogTransferLimits

limits = CogTransferLimits(max_window_requests=16, max_total_bytes=8 * 1024 * 1024)
with CogSession.open("https://cdn.example/imagery.tif", options=CogSessionOptions(limits=limits)) as session:
    meta = session.inspect()
    assert meta.bounds is not None, "the file has no georeferencing"
    support = session.check_support("png")
    window = session.read_window(meta.bounds, (128, 128))
    ledger = session.transfer()
    print(meta.width, meta.height, support.code, ledger.requests, ledger.bytes_fetched)
```

`headers` and `timeout` of `CogSessionOptions` count for every request, also when you pass your own
`client`. With `headers`, or with a credential in the `client` or in the address, a redirect is an error, because it could take them to another host. A file whose coordinate system has no EPSG code gets `srid=None`, and its windows have no `crs`.

With the `raster` extra installed, turn a window into a NumPy array or a georeferenced `xarray.DataArray`:

```python
array = window.to_numpy()        # (bands, height, width)
pixels = window.to_rioxarray()
print(array.shape, pixels.rio.crs)
```

### Missing pixels

A window can reach past the edge of the image, or cover tiles the file leaves out. Those pixels get the nodata value the file declares, never a zero that looks like a measurement:

- `window.nodata` is the value of a missing pixel, and `window.valid_mask` (or `window.to_valid_mask()` as a NumPy array) says which pixels were measured. Pixels stored with the nodata value count as missing.
- `window.to_rioxarray()` carries the nodata value, so a file written from it declares it too.
- When the file declares no nodata value, such a window raises `HonuaCogError` with code `nodata-undeclared`. Pass `fill_value` to choose the value; the mask still tells the gaps from real pixels that hold the same value.

To read past the western edge of an image that declares no nodata value:

```python
west, south, east, north = meta.bounds
with CogSession.open("https://cdn.example/imagery.tif") as session:
    edge = session.read_window((west - 100, south, east, north), (128, 128), fill_value=0)
print(edge.nodata, edge.valid_mask.count(0))
```

### Masks, pixel registration and rotation

- Pixels hidden by an internal mask count as missing in `window.valid_mask`. They get the nodata value that the file declares, or your `fill_value`. Without either they keep their stored value, and `window.to_rioxarray()` raises `nodata-undeclared`, because the array could not mark them. Mask tiles count against the same request and byte limits as image tiles. A mask that is not made of tiles of single bits raises `unsupported-format`.
- `meta.geo_transform` and `meta.bounds` start at the corner of the first pixel, also for a file that is registered to pixel centres.
- `meta.bounds` covers all four corners of a rotated image. `read_window(...)` reads images whose rows run east and west only. It refuses a rotated or sheared image with code `unsupported-extent`. Warp the file to a north-up grid first, for example with `gdalwarp -of COG rotated.tif north-up.tif`.
- JPEG tiles that share their tables are decoded with the tables and the colour space that the file states.

You can also open a direct session from a STAC GeoTIFF asset mapping with `CogSession.from_stac_asset(asset)`. The asset names the host. A credential, in the `headers` or the `client` of `CogSessionOptions`, goes only to an origin that you approve; any other raises `HonuaCogError` with code `unapproved-origin`:

```python
# Fragment. Needs asset: dict[str, Any]
from honua_sdk.cog import CogSessionOptions

options = CogSessionOptions(headers={"Authorization": "Bearer ..."}, approved_origins=["https://cdn.example"])
with CogSession.from_stac_asset(asset, options=options) as session:
    print(session.inspect().bounds)
```

## Managed Honua COG tiles (`client.cog()`)

When a COG is registered with Honua Server, `client.cog()` targets the standalone tile route `GET /api/v1/cloud-rasters/{id}/tiles/{tms}/{z}/{x}/{y}.{format}` with local validation mirroring the server support matrix (`WebMercatorQuad` / `GoogleMapsCompatible`, `png`/`jpg`/`webp`).

```python
from honua_sdk import HonuaClient, HonuaRasterBudgetError
from honua_sdk.cog import CogTileRequest, HonuaCogUnsupportedError

with HonuaClient("https://honua.example") as client:
    try:
        tile = client.cog().tile(42, CogTileRequest(z=8, x=0, y=0, output_format="png"))
        print(tile.content_type, tile.etag, len(tile.content))
    except HonuaCogUnsupportedError as exc:
        print(exc.code, exc.disposition, exc.promotion)
    except HonuaRasterBudgetError as exc:
        print(exc.status_code, exc.dimension, exc.requested, exc.limit, exc.promotion)
```

## OGC API Coverages (`client.ogc_coverages()`)

`OgcCoveragesClient` / `AsyncOgcCoveragesClient` (also exported as `CoveragesClient` / `AsyncCoveragesClient` from `honua_sdk.protocols.coverages`) expose discovery (`landing`, `conformance`, `collections`, `collection`, `schema`), normalized metadata (`domain_set`, `range_type`), and bounded `get_coverage(...)` reads:

```python
from honua_sdk import HonuaClient
from honua_sdk.protocols.coverages import CoverageAxisSubset, CoverageRequest, CoverageScaleSize

with HonuaClient("https://honua.example") as client:
    coverages = client.ogc_coverages()
    domain = coverages.domain_set("1")
    schema = coverages.range_type("1")
    result = coverages.get_coverage(
        "1",
        CoverageRequest(
            bbox=(-158.0, 21.2, -157.7, 21.5),
            bbox_crs="http://www.opengis.net/def/crs/OGC/1.3/CRS84",
            scale_size=CoverageScaleSize(width=256, height=256),
            properties=("band_1",),
            response_format="image/tiff",
        ),
    )
    print(domain.crs, len(schema.fields), result.content_type, len(result.content))
```

## WCS 2.0.1 (`client.wcs(service_id)`)

`WcsClient` / `AsyncWcsClient` wrap Honua Server's service-scoped WCS 2.0.1 KVP endpoint (`/ogc/services/{serviceId}/wcs`, or an explicit `base_path` such as `/rest/services/{id}/ImageServer/WCS`):

```python
from honua_sdk import HonuaClient
from honua_sdk.protocols.coverages import CoverageAxisSubset, WcsGetCoverageRequest

with HonuaClient("https://honua.example") as client:
    wcs = client.wcs("imagery")
    caps = wcs.capabilities()
    descriptions = wcs.describe_coverage(caps.coverage_ids[:1])
    coverage = wcs.get_coverage(
        descriptions[0].coverage_id,
        WcsGetCoverageRequest(
            subsets=(CoverageAxisSubset("x", -158.0, -157.7), CoverageAxisSubset("y", 21.2, 21.5)),
            scale_size={"x": 256, "y": 256},
            response_format="image/tiff",
        ),
    )
    print(coverage.content_type, len(coverage.content))
```

## Typed raster admission and capability errors

- `HonuaRasterBudgetError` (subclass of `HonuaHttpError`): raised on HTTP `413` and raster concurrency `429` responses across RFC 7807 `application/problem+json` (OGC Coverages, COG, Zarr), WCS OWS `ExceptionReport` XML, and GeoServices error envelopes. Exposes `dimension`, `requested`, `limit`, `promotion` (`process_id`, `submit_url`, `guidance`), `surface`, `operation`, and `retry_after`.
- `HonuaCogUnsupportedError` (subclass of `HonuaHttpError`): raised on HTTP `501` `application/problem+json` responses from the managed COG tile route when a source requires GDAL promotion (`code`, `disposition`, `promotion`).
- `HonuaWcsExceptionError` (subclass of `HonuaHttpError`): raised when WCS returns an OWS `ExceptionReport` for non-budget failures (`exception_code`, `locator`).
- `HonuaCogError` (subclass of `HonuaError`): raised fail-closed by direct COG sessions on Range/budget/format/validator violations.

## Read-only stance

Honua Server exposes raster ingestion as an admin-only control-plane workflow rather than a public data-plane write operation. `OgcCoveragesClient`, `WcsClient`, `CogSession`, and `GeoServicesImageServerClient` therefore remain read-only clients.
