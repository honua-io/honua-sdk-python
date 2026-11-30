---
name: connect-data
description: "Use when writing a Python script with honua-sdk to query OGC API Features, run GeoServices spatial joins across layers, and inspect OGC Tiles metadata."
release: "2026.1"
# x-release-please-start-version
sdk: "honua-sdk==0.4.0"
# x-release-please-end
status: candidate
---

# Connect Multi-Protocol Data (`honua-sdk`)

> Candidate skill pending preregistered paired-run evaluation against `https://demo.honua.io`.

## Install the pinned SDK

Install the exact published release before running the script:

```bash
# x-release-please-start-version
pip install "honua-sdk==0.4.0"
# x-release-please-end
```

Use only public `honua_sdk` entry points. Never issue raw HTTP shell commands or import private `_` modules.

## 1. Discover OGC API Features collections and run a CQL2 prefix query

Use `client.ogc_features()` to list collections and query matching records with `filter` and `extra_params={"filter-lang": "cql2-text"}`:

```python
from honua_sdk import HonuaClient


def search_parcels_by_prefix(base_url: str, collection_id: str, prefix: str) -> dict[str, object]:
    with HonuaClient(base_url) as client:
        ogc = client.ogc_features()
        collections = ogc.collections()
        items = ogc.items(
            collection_id,
            filter=f"tmk_txt LIKE '{prefix}%'",
            limit=100,
            extra_params={"filter-lang": "cql2-text"},
        )

    features = items.get("features", [])
    return {
        "collection_ids": [str(col["id"]) for col in collections.get("collections", [])],
        "prefix_count": int(items.get("numberMatched", len(features))),
        "prefix_tmks": sorted(str(feat["properties"]["tmk_txt"]) for feat in features),
    }
```

## 2. Run GeoServices parcel lookup and spatial-intersects joins

Fetch a single parcel geometry in EPSG:4326 via `client.query_features(...)`, then intersect it against zoning (`maui-zoning`, layer `2`) and flood hazard (`maui-flood-hazard`, layer `4`) via `client.feature_server(...).query(...)`. Preserve every intersecting flood zone:

```python
import json
from honua_sdk import HonuaClient


def spatial_join_parcel(base_url: str, tmk: str) -> dict[str, object]:
    with HonuaClient(base_url) as client:
        parcel_resp = client.query_features(
            "maui-parcels",
            1,
            where=f"tmk_txt = '{tmk}'",
            out_fields=["*"],
            return_geometry=True,
            extra_params={"outSR": 4326},
        )
        parcel = parcel_resp["features"][0]
        spatial = {
            "geometry": json.dumps(parcel["geometry"]),
            "geometryType": "esriGeometryPolygon",
            "inSR": "4326",
            "spatialRel": "esriSpatialRelIntersects",
        }
        zoning = client.feature_server("maui-zoning").query(
            2,
            out_fields=["zone_code", "zone_dist"],
            return_geometry=False,
            extra_params=spatial,
        )
        flood = client.feature_server("maui-flood-hazard").query(
            4,
            out_fields=["fld_zone"],
            return_geometry=False,
            extra_params=spatial,
        )

    return {
        "sample_tmk": tmk,
        "sample_taxacres": float(parcel["attributes"]["taxacres"]),
        "zoning_codes": sorted({str(f["attributes"]["zone_code"]) for f in zoning.get("features", [])}),
        "flood_zones": sorted({str(f["attributes"]["fld_zone"]) for f in flood.get("features", [])}),
    }
```

## 3. Discover OGC Tiles matrix sets

Use `client.ogc_tiles().collection_tilesets(collection_id)` to discover the advertised tile matrix set identifiers:

```python
from honua_sdk import HonuaClient


def list_tile_matrix_sets(base_url: str, collection_id: str) -> list[str]:
    with HonuaClient(base_url) as client:
        payload = client.ogc_tiles().collection_tilesets(collection_id)
    return sorted(str(entry["tileMatrixSetId"]) for entry in payload.get("tilesets", []))
```
