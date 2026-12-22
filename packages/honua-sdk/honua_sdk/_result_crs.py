"""Resolve query and response coordinate systems without loading optional libraries."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

# Well-known GeoServices REST WKID -> EPSG mappings for spatial references that do not
# map 1:1 to an EPSG code.
_WKID_TO_EPSG: dict[int, str] = {
    102100: "EPSG:3857",
    102113: "EPSG:3857",
    3857: "EPSG:3857",
    4326: "EPSG:4326",
}
_GEOJSON_DEFAULT_CRS = "EPSG:4326"


def _crs_from_spatial_reference(
    spatial_ref: dict[str, Any] | None,
) -> str | None:
    """Derive a CRS string from a GeoServices REST ``spatialReference`` dict.

    Returns ``None`` when the spatial reference is absent or cannot be mapped.
    """
    if not spatial_ref:
        return None

    for key in ("latestWkid", "wkid"):
        wkid = spatial_ref.get(key)
        if wkid is not None:
            if wkid in _WKID_TO_EPSG:
                return _WKID_TO_EPSG[wkid]
            return f"EPSG:{wkid}"

    return None


def _normalize_geojson_crs_identifier(identifier: str) -> str | None:
    value = identifier.strip()
    if not value:
        return None

    upper_value = value.upper()
    if upper_value in {"CRS84", "OGC:CRS84"} or upper_value.endswith(("/CRS84", ":CRS84")):
        return _GEOJSON_DEFAULT_CRS

    parts = [part for part in re.split(r"[:/]+", value) if part]
    for idx, part in enumerate(parts):
        if part.upper() == "EPSG":
            epsg_codes = [candidate for candidate in parts[idx + 1 :] if candidate.isdigit()]
            if epsg_codes:
                return f"EPSG:{epsg_codes[-1]}"

    return value


def _crs_for_typed(crs_hint: Any, *, fallback: str | None = None) -> str | None:
    """Resolve a CRS string from an explicit WKID/EPSG hint or GeoJSON default."""
    if crs_hint is not None:
        if isinstance(crs_hint, int):
            return _WKID_TO_EPSG.get(crs_hint, f"EPSG:{crs_hint}")
        if isinstance(crs_hint, str):
            text = crs_hint.strip()
            if text.isdigit():
                return _WKID_TO_EPSG.get(int(text), f"EPSG:{text}")
            return _normalize_geojson_crs_identifier(text)
    return fallback


def _result_crs(result: Any) -> str | None:
    """Resolve the requested CRS, then explicit extent or response metadata."""
    hint = getattr(getattr(result, "query", None), "crs", None)
    if hint is not None:
        return _crs_for_typed(hint)
    for payload in (getattr(result, "extent", None), getattr(result, "raw", None)):
        reference = payload.get("spatialReference") if isinstance(payload, Mapping) else None
        if isinstance(reference, Mapping):
            crs = _crs_from_spatial_reference(dict(reference))
            if crs:
                return crs
    return None
