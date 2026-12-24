"""Read the coordinate system that a GeoJSON object states, in any of the members that carry it."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ._result_crs import (
    _GEOJSON_DEFAULT_CRS,
    _crs_for_wkid,
    _described_system,
    _normalize_geojson_crs_identifier,
    is_registered,
    whole_wkid,
)

#: The members of a GeoJSON object that state a coordinate system.
CRS_MEMBERS = ("coordRefSys", "crs", "honua:spatialReference")
#: The member that says that the system of the coordinates in a GeoJSON object is unknown.
UNKNOWN_CRS_MEMBER = {"honua:spatialReference": {"schemaVersion": "honua.feature-crs/v1", "state": "unknown"}}


def with_page_crs_on_features(page: dict[str, Any]) -> dict[str, Any]:
    """State the coordinate system of a GeoJSON *page*, with its axis order, on each feature that names no other."""
    stated = {member: page[member] for member in CRS_MEMBERS if member in page}
    system = crs_from_geojson(page) if stated else None
    for feature in page["features"] if stated else ():
        if isinstance(feature, dict) and not _names_another_system(feature, system):
            feature.update(stated)
    return page


def _names_another_system(feature: Mapping[str, Any], system: str | None) -> bool:
    if feature.get("coordRefSys") is not None:
        return True
    named = [member for member in CRS_MEMBERS if feature.get(member) is not None]
    return bool(named) and (system is None or crs_from_geojson(feature) != system)


def crs_from_geojson(geojson: Mapping[str, Any]) -> str | None:
    """Return the CRS of the coordinates in *geojson*, or ``None`` when it states one that cannot be told."""
    if "crs" in geojson and geojson["crs"] is None and not geojson.get("coordRefSys"):
        # GeoJSON 2008: a null member means that no coordinate system can be assumed.
        return None
    raw_crs = geojson.get("coordRefSys") or geojson.get("crs") or None
    if raw_crs is None:
        return _geojson_fallback_crs(geojson)
    if isinstance(raw_crs, str):
        return _normalize_geojson_crs_identifier(raw_crs)
    if not isinstance(raw_crs, Mapping):
        return None
    properties = raw_crs.get("properties")
    named = [holder.get(key) for holder in (properties, raw_crs) if isinstance(holder, Mapping)
             for key in ("name", "href", "code")]
    return next((_normalize_geojson_crs_identifier(name) for name in named if isinstance(name, str)), None)


def _geojson_fallback_crs(geojson: Mapping[str, Any]) -> str | None:
    if geojson.get("crs") is not None:
        return _GEOJSON_DEFAULT_CRS
    reference = geojson.get("honua:spatialReference")
    if not isinstance(reference, Mapping):
        return _GEOJSON_DEFAULT_CRS
    if reference.get("schemaVersion") == "honua.feature-crs/v1":
        return _crs_from_feature_artifact(reference)
    return _crs_from_legacy_feature_artifact(reference)


def _crs_from_legacy_feature_artifact(reference: Mapping[str, Any]) -> str | None:
    codes = [code for key in ("latestWkid", "wkid") if (code := whole_wkid(reference.get(key))) is not None]
    if (known := next(filter(None, map(_registered_crs, codes)), None)) is not None:
        return known
    wkt = reference.get("wkt")
    if isinstance(wkt, str) and wkt.strip():
        return _described_system(wkt)
    return None if codes else _GEOJSON_DEFAULT_CRS


def _crs_from_feature_artifact(reference: Mapping[str, Any]) -> str | None:
    srid = reference.get("srid")
    if reference.get("state") != "known" or type(srid) is not int or srid <= 0:
        return None
    return _registered_crs(srid)


def _registered_crs(srid: int) -> str | None:
    identifiers = (_crs_for_wkid(srid), f"EPSG:{srid}", f"ESRI:{srid}")
    return next(filter(is_registered, identifiers), None)


__all__ = ["CRS_MEMBERS", "crs_from_geojson"]
