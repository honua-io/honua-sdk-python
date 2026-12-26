---
type: guide
title: "Skill draft: connect and discover Honua data"
description: "Connect to a Honua server with honua_sdk.connect(), inspect services and schemas, and query GeoServices layers or OGC API Features collections."
tags: [agent-skills, connect, query, ogc-features, geoservices]
---
# Connect and Discover Honua Data

Status: **draft** (locally verified against a loopback mock server, not yet
admitted under `skills/`).

## When to use

- Connecting to a Honua server URL without hand-assembling endpoints.
- Listing published GeoServices services and inspecting a layer schema.
- Running bounded reads over GeoServices (`where`) or OGC API Features (`cql_filter`).

## Runnable workflow

```python
import os

from honua_sdk import Pagination, Query, connect

base_url = os.environ.get("HONUA_BASE_URL", "https://demo.honua.io")

with connect(base_url) as client:
    catalog = client.list_services()
    service_names = [svc["name"] for svc in catalog.get("services", [])]
    print("services:", service_names)

    parcels = client.layer("maui-parcels", 1)
    schema = parcels.schema()
    print("layer:", schema.name, "fields:", [f.name for f in schema.fields])

    total = parcels.count(where="taxacres > 1")
    page = parcels.query(
        Query(
            where="taxacres > 1",
            fields=["tmk_txt", "taxacres"],
            pagination=Pagination(limit=10, offset=0),
            include_geometry=False,
        )
    )
    print("geoservices:", total, "returned:", len(page.features))

    ogc = client.collection("maui-parcels", protocol="ogc-features")
    ogc_page = ogc.query(
        Query(
            cql_filter="taxacres > 1",
            fields=["tmk_txt", "taxacres"],
            pagination=Pagination(limit=5),
        )
    )
    print("ogc:", len(ogc_page.features), "first:", ogc_page.features[0].properties)
```

## Common traps

- **Do not pass `where=` to an OGC Features collection.** `Query(where=...)`
  raises `ValueError` on `ogc-features` to stop SQL syntax from silently hitting
  a CQL2 endpoint. Use `cql_filter=...` for OGC collections (or
  `where_as_cql=True` only when the string is already valid CQL2-text).
- **Do not pass `include_geometry=False` on `ogc-features`.** OGC API Features
  cannot omit geometry on item reads and raises `HonuaCapabilityNotSupportedError`.
- **Use `client.collection(...)` for OGC, `client.layer(...)` for GeoServices.**
  Both return a `Source`, so `.schema()`, `.count()`, and `.query()` behave the
  same way across protocols.
- **Close the client.** Use `with connect(...) as client:` (or
  `async with async_connect(...) as client:`) so pooled transports close cleanly.
- **No credentials in URLs.** Pass `api_key=...`, `bearer_token=...`, or
  `auth_provider=...` instead of embedding userinfo or query tokens in `url`.
- **Plain `http://` requires opt-in for non-loopback hosts.** Pass
  `allow_insecure_http=True` only in trusted local test environments.

## Async variant

```python
import asyncio
import os

from honua_sdk import Pagination, Query, async_connect


async def main() -> None:
    base_url = os.environ.get("HONUA_BASE_URL", "https://demo.honua.io")
    async with await async_connect(base_url) as client:
        parcels = client.layer("maui-parcels", 1)
        page = await parcels.query(
            Query(where="taxacres > 1", pagination=Pagination(limit=5))
        )
        print("async_count:", len(page.features))


asyncio.run(main())
```
