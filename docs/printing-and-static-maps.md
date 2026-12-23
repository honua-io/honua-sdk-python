---
type: guide
title: "Print map layouts and render static map images"
description: "Export PDF/PNG/JPG map layouts synchronously or asynchronously with PrintingClient, and build or fetch bounded static map images with StaticMapClient."
resource: "https://pypi.org/project/honua-sdk/"
tags: [printing, static-map, gpserver, protocols]
---
# Printing and Static Maps

> **Native application path:** [gRPC for live data and edits; PMTiles, GeoParquet and COG through the CDN](native-data-paths.md). Use `client.printing()` for server-rendered print layouts and `client.static_map()` for lightweight raster thumbnails and report embeds.

`HonuaClient` and `AsyncHonuaClient` expose two map-rendering protocol factories:

- `client.printing(service_id="Utilities/PrintingTools")` -> `PrintingClient` / `AsyncPrintingClient`
- `client.static_map()` -> `StaticMapClient` / `AsyncStaticMapClient`

## Print map layouts (`PrintingClient`)

`PrintingClient` inspects advertised output formats and layout templates, builds typed
`PrintMapRequest` definitions, runs synchronous (`execute`) or asynchronous (`submitJob` + poll)
exports via `export_map()`, and downloads the output artifact within an enforced byte budget:

```python
from honua_sdk import HonuaClient
from honua_sdk.protocols.printing import (
    PrintDownloadOptions,
    PrintExportOptions,
    PrintMapExportOptions,
    PrintMapExtent,
    PrintMapLayoutOptions,
    PrintMapOptions,
    PrintMapRequest,
    PrintOperationalLayer,
    PrintSpatialReference,
    PrintWaitOptions,
)

map_request = PrintMapRequest(
    map_options=PrintMapOptions(
        extent=PrintMapExtent(
            xmin=-157.95,
            ymin=21.25,
            xmax=-157.75,
            ymax=21.40,
            spatial_reference=PrintSpatialReference(wkid=4326),
        ),
        scale=50000.0,
    ),
    operational_layers=(
        PrintOperationalLayer(
            id="parcels",
            title="Parcels",
            url="https://your-honua-server.com/rest/services/parcels/FeatureServer/0",
            opacity=0.9,
            visibility=True,
        ),
    ),
    export_options=PrintMapExportOptions(dpi=150, output_size=(1200, 800)),
    layout_options=PrintMapLayoutOptions(
        title_text="Honolulu Parcel Overview",
        author_text="GIS Operations",
        show_legend=True,
    ),
)

with HonuaClient("https://your-honua-server.com", api_key="<api-key>") as client:
    printer = client.printing()

    info = printer.task_info()
    templates = printer.list_templates()
    print("Formats:", info.formats, "Templates:", [t.layout_template for t in templates])

    # Synchronous export
    sync_result = printer.export_map(
        map_request,
        PrintExportOptions(format="PDF", layout_template="Letter ANSI A Landscape", mode="sync"),
    )
    pdf = printer.download_result(sync_result, PrintDownloadOptions(max_bytes=10 * 1024 * 1024))
    print("Downloaded PDF bytes:", len(pdf.content), pdf.content_type)

    # Asynchronous submit -> poll -> result
    async_result = printer.export_map(
        map_request,
        PrintExportOptions(
            format="PNG32",
            layout_template="MAP_ONLY",
            mode="async",
            wait=PrintWaitOptions(poll_interval=0.5, timeout=60.0),
        ),
    )
    print("Async job:", async_result.job_id, "output URL:", async_result.url)
```

For manual polling control, call `printer.submit_job(...)`, `printer.job_status(job_id)`,
`printer.wait_for_job(job_id, ...)`, and `printer.job_result(job_id)`.

## Render static map images (`StaticMapClient`)

`StaticMapClient` constructs validated `/static/{serviceId}/...` URLs without issuing network
calls (`url()`) and fetches bounded raster images (`fetch()`) centered on `(lon, lat, zoom)` or
fitted to a geographic bounding box, with optional layer subsets, markers, polyline overlays, DPI,
and attribute filters:

```python
from honua_sdk import HonuaClient
from honua_sdk.protocols.static_map import (
    StaticMapBbox,
    StaticMapCenter,
    StaticMapFetchOptions,
    StaticMapMarker,
    StaticMapPath,
    StaticMapRequest,
)

with HonuaClient("https://your-honua-server.com") as client:
    static_map = client.static_map()

    center_req = StaticMapRequest(
        service_id="maui-zoning",
        center=StaticMapCenter(lon=-156.47, lat=20.89, zoom=12),
        width=800,
        height=600,
        format="png",
        dpi=150,
        layers=(2,),
        markers=(StaticMapMarker(lon=-156.47, lat=20.89, color="#0D9488"),),
        path=StaticMapPath(
            vertices=((-156.50, 20.88), (-156.47, 20.89), (-156.44, 20.90)),
            color="#2563EB",
            stroke_width=3.0,
        ),
        filter="island = 'Maui'",
    )

    embed_url = static_map.url(center_req)
    image = static_map.fetch(center_req, StaticMapFetchOptions(max_bytes=4 * 1024 * 1024))
    print(embed_url, image.content_type, len(image.content), image.etag)

    bbox_url = static_map.url(
        StaticMapRequest(
            service_id="maui-zoning",
            bbox=StaticMapBbox(xmin=-156.69, ymin=20.57, xmax=-155.97, ymax=21.03),
            width=640,
            height=480,
            format="webp",
        )
    )
    print("Bbox static map URL:", bbox_url)
```

## Asynchronous usage

Both factories have full async counterparts on `AsyncHonuaClient`:

```python
import asyncio

from honua_sdk import AsyncHonuaClient
from honua_sdk.protocols.static_map import StaticMapCenter, StaticMapRequest


async def render_preview() -> None:
    async with AsyncHonuaClient("https://your-honua-server.com") as client:
        image = await client.static_map().fetch(
            StaticMapRequest(
                service_id="maui-zoning",
                center=StaticMapCenter(lon=-156.47, lat=20.89, zoom=12),
            )
        )
        print(len(image.content))


asyncio.run(render_preview())
```

## Runnable example

Run the offline printing and static-map walkthrough with zero external server required:

```bash
python examples/printing_and_static_maps.py
```

See [`examples/printing_and_static_maps.py`](https://github.com/honua-io/honua-sdk-python/blob/trunk/examples/printing_and_static_maps.py).
