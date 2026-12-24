"""Read and write the coordinate system that a GeoJSON feature collection carries to the server.

The server reads the coordinate system of an inline feature collection from its ``honua:spatialReference`` member
and labels every feature output the same way. It takes a collection without that member as longitude and latitude,
whatever a ``crs`` member says.
"""

from __future__ import annotations

import base64
import binascii
import json
from collections.abc import Mapping
from typing import Any
from urllib.parse import unquote

from ._feature_reference import CoordinateSystem, coordinate_system, geojson_reference, states_reference
from ._geojson_crs import CRS_MEMBERS, UNKNOWN_CRS_MEMBER
from ._json_parse_errors import JSON_PARSE_ERRORS
from ._result_crs import _normalize_geojson_crs_identifier
from .errors import HonuaError

SPATIAL_REFERENCE_KEY = "honua:spatialReference"
WGS84_SRID = 4326

_SCHEMA_VERSION = "honua.feature-crs/v1"


def declared_srid(collection: Mapping[str, Any]) -> int | None:
    """The coordinate system *collection* or its features name, or ``None`` when it is not stated or unknown."""
    label = collection.get(SPATIAL_REFERENCE_KEY)
    srid = label.get("srid") if isinstance(label, Mapping) else None
    if type(srid) is int and srid > 0:
        return srid
    if is_unlabelled(collection):
        return None
    name = coordinate_system(collection).crs
    if name is None:
        return None
    code = srid_of_crs_uri(name)
    if code is None:
        raise ValueError(f"The feature collection names a coordinate system without an EPSG code: {name!r}.")
    return code


def is_unlabelled(collection: Mapping[str, Any]) -> bool:
    """Whether *collection* says nothing at all about its coordinate system, not even that it is unknown."""
    return geojson_reference(collection) is None and not any(map(states_reference, collection.get("features") or ()))


def with_srid(collection: Mapping[str, Any], srid: int | None = None) -> Mapping[str, Any]:
    """Label *collection* with the coordinate system it names itself or, when it names none, with *srid*.

    A ``coordRefSys`` member, which OGC API Features writes, also sets the order of the axes. The server reads every
    collection as x, y, so such a collection is put in that order.
    """
    declared = declared_srid(collection)
    if srid is not None and declared is not None and srid != declared:
        raise ValueError(f"The features are labelled EPSG:{declared}, but the call says they are in EPSG:{srid}.")
    known = srid if srid is not None else declared
    if known is not None:
        label = {"schemaVersion": _SCHEMA_VERSION, "state": "known", "srid": known}
        return {**_in_xy_order(collection), SPATIAL_REFERENCE_KEY: label}
    return collection if is_unlabelled(collection) else {**_in_xy_order(collection), **UNKNOWN_CRS_MEMBER}


def _in_xy_order(collection: Mapping[str, Any]) -> dict[str, Any]:
    """Copy *collection* with its coordinates as x, y and without the members that name their system."""
    system = coordinate_system(collection)
    ordered = _without_reference(collection)
    if "features" in collection:
        ordered["features"] = [_feature_in_xy_order(feature, system) for feature in collection["features"]]
    return ordered


def _feature_in_xy_order(feature: Mapping[str, Any], system: CoordinateSystem) -> dict[str, Any]:
    ordered = _without_reference(feature)
    if feature.get("geometry"):
        ordered["geometry"] = system.x_first(feature, feature["geometry"])
    return ordered


def _without_reference(member: Mapping[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in member.items() if key not in CRS_MEMBERS}


def srid_of_crs_uri(name: Any) -> int | None:
    """The EPSG code of a CRS name such as ``EPSG:3857``, or ``None`` when it has none."""
    identifier = _normalize_geojson_crs_identifier(name) if isinstance(name, str) else None
    authority, _, code = (identifier or "").partition(":")
    return int(code) if authority == "EPSG" and code.isdecimal() else None


def as_feature_collection(value: Any) -> dict[str, Any] | None:
    """*value* as a feature collection when it is one or is a single feature, with its coordinate system kept."""
    if not isinstance(value, Mapping):
        return None
    if value.get("type") == "FeatureCollection" and isinstance(value.get("features"), list):
        return dict(value)
    if value.get("type") != "Feature" or "geometry" not in value:
        return None
    reference = {key: value[key] for key in CRS_MEMBERS if key in value}
    return {**reference, "type": "FeatureCollection", "features": [dict(value)]}


def data_uri_bytes(uri: str) -> bytes | None:
    """Decode a ``data:`` URI to bytes, or ``None`` when ``uri`` is not a data URI."""
    if not uri.startswith("data:"):
        return None
    header, _, data = uri.partition(",")
    if ";base64" in header:
        try:
            return base64.b64decode(data, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise HonuaError(f"Output data URI is not valid base64: {exc}") from exc
    return unquote(data).encode("utf-8")


def collection_in_data_uri(uri: str) -> Mapping[str, Any] | None:
    """The feature collection a ``data:`` URI holds, or ``None`` when it holds something else."""
    raw = data_uri_bytes(uri)
    if raw is None:
        return None
    try:
        document = json.loads(raw)
    except JSON_PARSE_ERRORS:
        return None
    return as_feature_collection(document)
