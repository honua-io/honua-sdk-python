---
type: guide
title: "Use Zarr, Routing, and PMTiles protocol clients"
description: "Work with Honua Server Zarr datacube stores and chunks, NAServer network routing solvers, and bounded PMTiles v3 archives plus TileJSON discovery."
tags: [zarr, routing, pmtiles, tilejson, protocols]
---
# Zarr, Routing, and PMTiles Clients

> **Native application path:** [gRPC for live data and edits; PMTiles, GeoParquet and COG through the CDN](native-data-paths.md). Start there for native Python gRPC setup, signed private URLs and regeneration after changes.

`HonuaClient` and `AsyncHonuaClient` expose three protocol-specific factories for
cloud-native datacubes, network routing, and archive-backed vector/raster tiles:

- `client.zarr()` -> `ZarrClient` / `AsyncZarrClient`
- `client.routing(service_id="Routing")` -> `RoutingClient` / `AsyncRoutingClient`
- `client.pmtiles()` -> `PmtilesClient` / `AsyncPmtilesClient`

All types and helper classes live under `honua_sdk.protocols` (and submodules
`honua_sdk.protocols.zarr`, `honua_sdk.protocols.routing`, and
`honua_sdk.protocols.pmtiles`) to keep the top-level `honua_sdk` namespace focused.

Because Zarr (`raster.multidim-coverage`), network routing (`routing.solve`),
and PMTiles/TileJSON (`serve.vector-tiles`) are opt-in protocol surfaces
invoked explicitly by callers rather than mandatory core SDK operations, they
are tracked in `compatibility/sdk-coverage.v1.json` without raising the base
server capability floor in `release/sdk-capability-baseline.json`. Inspect
`client.capabilities()` to check availability at runtime.

## Zarr datacubes and chunks

`ZarrClient` is strictly data-plane: it reads datacube PNG tiles
(`/api/v1/datacubes/{layerId}/tiles/{tileMatrixSetId}/{z}/{x}/{y}`) and offers
pure client-side readiness helpers (`assess`, `assert_tile_ready`). Honua serves
rendered datacube tiles, not raw Zarr store objects, so the client does not read
array metadata or chunks.

Control-plane store registration (`/api/v1/admin/zarr-stores`) lives in
`honua-admin` (`honua_admin.raw` operations `registerZarrStore`,
`listZarrStores`, `getZarrStore`, `refreshZarrStore`, and
`unregisterZarrStore`).

```python
from honua_sdk import HonuaClient
from honua_sdk.protocols.zarr import ZarrTileRequest

with HonuaClient("https://demo.honua.io", api_key="...") as client:
    zarr = client.zarr()
    tile = zarr.tile(
        ZarrTileRequest(layer_id=42, tile_matrix_set_id="WorldCRS84Quad", z=2, x=1, y=1)
    )
    print(tile.status_code, len(tile.content))
```

## Network routing (NAServer)

`RoutingClient` targets Honua Server's NAServer endpoints under
`/rest/services/{serviceId}/NAServer` with typed inputs and outputs for route
solving, service-area isochrones, and origin-destination cost matrices.

```python
from honua_sdk import HonuaClient
from honua_sdk.protocols.routing import (
    OdCostMatrixOptions,
    RouteBarrier,
    RouteSolveOptions,
    RouteStop,
    ServiceAreaOptions,
)

with HonuaClient("https://demo.honua.io") as client:
    routing = client.routing("Routing")
    info = routing.service_info()
    print("Route layers:", info.route_layers)

    route = routing.solve(
        [RouteStop(-157.858, 21.307, name="Start"), RouteStop(-157.826, 21.279, name="Finish")],
        RouteSolveOptions(
            travel_mode="driving",
            return_directions=True,
            barriers=[RouteBarrier("point", {"x": -157.84, "y": 21.29})],
        ),
    )
    print(route.total_length_meters, route.total_travel_time_minutes)

    isochrones = routing.service_area(
        [(-157.858, 21.307)],
        [5.0, 10.0, 15.0],
        ServiceAreaOptions(travel_direction="from_facility"),
    )
    print("Isochrone polygons:", len(isochrones.polygons))

    matrix = routing.od_cost_matrix(
        [(-157.858, 21.307)],
        [(-157.826, 21.279), (-157.921, 21.324)],
        OdCostMatrixOptions(cutoff=30.0, output_type="straight_lines"),
    )
    print("Reachable OD cells:", len(matrix.entries))
```

## Bounded PMTiles and TileJSON

`PmtilesClient` inspects TileJSON documents (`/tiles/{layerId}/tile.json`) and
reads PMTiles v3 archives (`/api/v1/tiles/pmtiles/{artifactId}` or explicit archive
URLs) exclusively via validated HTTP `206 Partial Content` byte ranges with strict
request, byte, decompression, and validator-consistency guards.

```python
from honua_sdk import HonuaClient
from honua_sdk.protocols.pmtiles import PmtilesLimits, PmtilesTileCoords

with HonuaClient("https://demo.honua.io") as client:
    pmtiles = client.pmtiles()
    tilejson = pmtiles.tilejson(7)
    print(tilejson.name, tilejson.tiles)

    limits = PmtilesLimits(max_requests=4, max_range_bytes=512 * 1024)
    archive = pmtiles.describe("pmtiles/basemap.pmtiles", limits)
    print(archive.tile_kind, archive.bounds, archive.min_zoom, archive.max_zoom)

    tile = pmtiles.tile("pmtiles/basemap.pmtiles", PmtilesTileCoords(z=0, x=0, y=0), limits)
    if tile is not None:
        print(tile.content_type, len(tile.content), tile.transfer.requests)
```

A tile above 4 MiB needs a larger `max_range_bytes`, and an archive read of more than 16 MiB a larger
`max_total_bytes`.

## Asynchronous usage

Every operation has an identical `async` counterpart on `AsyncHonuaClient`:

```python
from honua_sdk import AsyncHonuaClient
from honua_sdk.protocols.pmtiles import PmtilesTileCoords

async with AsyncHonuaClient("https://demo.honua.io") as client:
    route = await client.routing().solve([(-157.858, 21.307), (-157.826, 21.279)])
    archive = await client.pmtiles().describe("pmtiles/basemap.pmtiles")
    tile = await client.pmtiles().tile("pmtiles/basemap.pmtiles", PmtilesTileCoords(0, 0, 0))
```
