"""Resolve query and response coordinate systems without loading optional libraries."""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from typing import Any

# Well-known GeoServices REST WKID -> EPSG mappings for spatial references that do not
# map 1:1 to an EPSG code.
_WKID_TO_EPSG: dict[int, str] = {
    102100: "EPSG:3857",
    102113: "EPSG:3857",
    3857: "EPSG:3857",
    4326: "EPSG:4326",
}
WGS84_WKID = 4326
_GEOJSON_DEFAULT_CRS = f"EPSG:{WGS84_WKID}"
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


def geojson_2008_reference(geometry: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Return the WKID of the CRS that *geometry* names in its ``crs`` member, or WGS 84 when it has none.

    ``None`` means that there is no geometry, or that the member names no EPSG code.
    """
    if geometry is None:
        return None
    crs = geometry.get("crs")
    if crs is None:
        return {"wkid": WGS84_WKID}
    properties = crs.get("properties") if isinstance(crs, Mapping) else None
    name = properties.get("name") if isinstance(properties, Mapping) else None
    code = (_normalize_geojson_crs_identifier(name) or "").removeprefix("EPSG:") if isinstance(name, str) else ""
    return {"wkid": int(code)} if code.isdigit() else None


def _is_crs84(identifier: str) -> bool:
    name = identifier.strip().upper()
    return name == "CRS84" or name.endswith(("/CRS84", ":CRS84"))


def _normalize_geojson_crs_identifier(identifier: str) -> str | None:
    value = identifier.strip()
    if not value:
        return None

    if _is_crs84(value):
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


def crs_uri(identifier: str) -> str:
    """Return the OGC URI that *identifier* names, with the axis order it defines. Any other text stays as it is."""
    text = identifier.strip().strip("<>")
    if _is_crs84(text):
        return _OGC_CRS84_URI
    code = re.fullmatch(r"EPSG:(\d+)", text, re.IGNORECASE)
    return _OGC_EPSG_URI_PREFIX + code[1] if code is not None else text


def _stated_references(result: Any) -> Iterator[dict[str, Any]]:
    payloads = (getattr(result, "extent", None), getattr(result, "raw", None))
    stated = [payload.get("spatialReference") for payload in payloads if isinstance(payload, Mapping)]
    for reference in (*stated, getattr(result, "spatial_reference", None)):
        if isinstance(reference, Mapping):
            yield dict(reference)


def _result_crs(result: Any) -> str | None:
    """Return the CRS that the response states for the result's coordinates, if any."""
    return next(filter(None, map(_crs_from_spatial_reference, _stated_references(result))), None)


def _result_coordinate_crs(result: Any) -> str | None:
    """Return the CRS identifier that also fixes the axis order of the result's coordinates.

    Only OGC API Features states a CRS by ``uri``. Protocols that state a WKID always send x, y.
    """
    uris = (reference.get("uri") for reference in _stated_references(result))
    return next((uri for uri in uris if isinstance(uri, str)), None)
