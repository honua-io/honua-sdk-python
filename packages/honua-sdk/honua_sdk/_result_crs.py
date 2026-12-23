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
_OGC_CRS84_URI = "http://www.opengis.net/def/crs/OGC/1.3/CRS84"
_OGC_EPSG_URI_PREFIX = "http://www.opengis.net/def/crs/EPSG/0/"


def _crs_from_spatial_reference(
    spatial_ref: dict[str, Any] | None,
) -> str | None:
    """Derive a CRS string from a ``spatialReference`` dict carrying a WKID or a CRS ``uri``.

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

    uri = spatial_ref.get("uri")
    return _normalize_geojson_crs_identifier(uri) if isinstance(uri, str) else None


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


def _ogc_crs_uri(crs: int | str) -> str:
    """Return the OGC URI for *crs*. WGS 84 becomes CRS84, which keeps longitude first."""
    resolved = _crs_for_typed(crs)
    if resolved == _GEOJSON_DEFAULT_CRS:
        return _OGC_CRS84_URI
    if resolved is not None and resolved.startswith("EPSG:"):
        return _OGC_EPSG_URI_PREFIX + resolved.removeprefix("EPSG:")
    return str(crs)


def _result_crs(result: Any) -> str | None:
    """Return the CRS that the response states for the result's coordinates, if any."""
    for payload in (getattr(result, "extent", None), getattr(result, "raw", None)):
        reference = payload.get("spatialReference") if isinstance(payload, Mapping) else None
        if isinstance(reference, Mapping):
            crs = _crs_from_spatial_reference(dict(reference))
            if crs:
                return crs
    return None
