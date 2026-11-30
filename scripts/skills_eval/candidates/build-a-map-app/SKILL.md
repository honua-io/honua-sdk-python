---
name: build-a-map-app
description: "Use when building a Python-backed Honua map application displaying large feature layers with pagination, overlays, and spatial-join click details."
release: "2026.1"
# x-release-please-start-version
sdk: "honua-sdk==0.4.1"
# x-release-please-end
status: candidate
---

# Build a Honua Map App (`honua-sdk`)

> Candidate skill pending preregistered paired-run evaluation against `https://demo.honua.io`.

## Install the pinned SDK

Install the exact published release before importing `honua_sdk`:

```bash
# x-release-please-start-version
pip install "honua-sdk==0.4.1"
# x-release-please-end
```

Always use the public `honua_sdk` API. Never issue raw HTTP shell commands or import private `_` modules.

## 1. Paginate layers that exceed the server transfer limit

Honua FeatureServer layers enforce a per-request transfer limit (for example `10000` features on `maui-parcels` layer `1`). Always paginate to completion using `HonuaClient.query_features_all` rather than a single `query_features` call:

```python
from honua_sdk import HonuaClient


def load_all_parcels(base_url: str) -> list[dict[str, object]]:
    with HonuaClient(base_url) as client:
        return client.query_features_all(
            "maui-parcels",
            1,
            where="1=1",
            out_fields=["objectid", "tmk_txt", "taxacres"],
            return_geometry=True,
            extra_params={"outSR": 4326},
        )
```

Verify the loaded count matches the server's total count before rendering county-zoom and town-zoom views:

```python
from honua_sdk import HonuaClient


def fetch_parcel_count(base_url: str) -> int:
    with HonuaClient(base_url) as client:
        payload = client.query_features(
            "maui-parcels",
            1,
            where="1=1",
            return_geometry=False,
            extra_params={"returnCountOnly": "true"},
        )
    return int(payload["count"])
```

## 2. Keep overlay toggles independent

Load zoning (`maui-zoning`, layer `2`) and flood hazard (`maui-flood-hazard`, layer `4`) as separate map layers with independent visibility state so toggling one overlay never alters the other or hides the base parcel layer.

## 3. Compute click details with GeoServices spatial joins

When a user clicks a parcel, fetch the parcel's polygon in EPSG:4326 and run spatial-intersects queries against both overlay layers via `client.feature_server(...).query(...)`. Always collect **all** intersecting flood zones (not just the first feature) and format acreage to three decimal places (`f"{taxacres:.3f}"`):

```python
import json
from honua_sdk import HonuaClient


def parcel_click_details(base_url: str, tmk: str) -> dict[str, object]:
    with HonuaClient(base_url) as client:
        parcel_resp = client.query_features(
            "maui-parcels",
            1,
            where=f"tmk_txt = '{tmk}'",
            out_fields=["*"],
            return_geometry=True,
            extra_params={"outSR": 4326},
        )
        feature = parcel_resp["features"][0]
        geometry_json = json.dumps(feature["geometry"])
        spatial_params = {
            "geometry": geometry_json,
            "geometryType": "esriGeometryPolygon",
            "inSR": "4326",
            "spatialRel": "esriSpatialRelIntersects",
        }
        zoning_resp = client.feature_server("maui-zoning").query(
            2,
            out_fields=["zone_code", "zone_dist"],
            return_geometry=False,
            extra_params=spatial_params,
        )
        flood_resp = client.feature_server("maui-flood-hazard").query(
            4,
            out_fields=["fld_zone"],
            return_geometry=False,
            extra_params=spatial_params,
        )

    attrs = feature["attributes"]
    return {
        "tmk": str(attrs["tmk_txt"]),
        "acreage": f"{float(attrs['taxacres']):.3f}",
        "zoning_codes": sorted({str(f["attributes"]["zone_code"]) for f in zoning_resp.get("features", [])}),
        "zoning_districts": sorted({str(f["attributes"]["zone_dist"]) for f in zoning_resp.get("features", [])}),
        "flood_zones": sorted({str(f["attributes"]["fld_zone"]) for f in flood_resp.get("features", [])}),
    }
```

## Verification checklist

- Confirm every parcel page is fetched and rendered at both county zoom and town zoom.
- Confirm zoning and flood overlays toggle independently without resetting parcel selection.
- Confirm the click card displays the parcel TMK, zoning code or district, every intersecting flood zone, and acreage formatted to three decimals.
