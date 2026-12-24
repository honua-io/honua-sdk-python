"""Read and write the coordinate system that a GeoJSON feature collection carries to the server.

The server reads the coordinate system of an inline feature collection from its ``honua:spatialReference`` member
and labels every feature output the same way. It takes a collection without that member as longitude and latitude,
whatever a ``crs`` member says.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
from collections.abc import Mapping
from typing import Any
from urllib.parse import unquote

from ._axis_order import x_first
from .errors import HonuaError

SPATIAL_REFERENCE_KEY = "honua:spatialReference"
WGS84_SRID = 4326

_SCHEMA_VERSION = "honua.feature-crs/v1"
_EPSG_NAME_RE = re.compile(r"(?:^|[:/])EPSG(?::[^:]*:|:|/[^/]*/)(\d+)$", re.IGNORECASE)
_LONGITUDE_FIRST_RE = re.compile(r"CRS:?84$", re.IGNORECASE)


def declared_srid(collection: Mapping[str, Any]) -> int | None:
    """The coordinate system *collection* names, or ``None`` when it names none."""
    reference = collection.get(SPATIAL_REFERENCE_KEY)
    if isinstance(reference, Mapping):
        srid = reference.get("srid")
        return srid if type(srid) is int and srid > 0 else None
    if (reference := collection.get("coordRefSys")) is not None:
        return _named_srid(reference, reference)
    crs = collection.get("crs")
    properties = crs.get("properties") if isinstance(crs, Mapping) else None
    return _named_srid(properties.get("name") if isinstance(properties, Mapping) else None, crs)


def is_unlabelled(collection: Mapping[str, Any]) -> bool:
    """Whether *collection* says nothing at all about its coordinate system, not even that it is unknown."""
    return SPATIAL_REFERENCE_KEY not in collection and declared_srid(collection) is None


def with_srid(collection: Mapping[str, Any], srid: int | None = None) -> Mapping[str, Any]:
    """Label *collection* with the coordinate system it names itself or, when it names none, with *srid*.

    A ``coordRefSys`` member, which OGC API Features writes, also sets the order of the axes. The server reads every
    collection as x, y, so such a collection is put in that order.
    """
    declared = declared_srid(collection)
    if srid is not None and declared is not None and srid != declared:
        raise ValueError(f"The features are labelled EPSG:{declared}, but the call says they are in EPSG:{srid}.")
    known = srid if srid is not None else declared
    if known is None:
        return collection
    in_order = collection if SPATIAL_REFERENCE_KEY in collection else _in_xy_order(collection)
    return {**in_order, SPATIAL_REFERENCE_KEY: {"schemaVersion": _SCHEMA_VERSION, "state": "known", "srid": known}}


def _in_xy_order(collection: Mapping[str, Any]) -> dict[str, Any]:
    ordered = dict(collection)
    reference = ordered.pop("coordRefSys", None)
    if reference is not None:
        ordered["features"] = [
            {**feature, "geometry": x_first(feature["geometry"], reference)} if feature.get("geometry") else feature
            for feature in ordered["features"]
        ]
    return ordered


def _named_srid(name: Any, member: Any) -> int | None:
    """The EPSG code of *name*, or ``None`` when the collection has no such *member*."""
    srid = srid_of_crs_uri(name)
    if srid is None and member is not None:
        raise ValueError(f"The feature collection names a coordinate system without an EPSG code: {member!r}.")
    return srid


def srid_of_crs_uri(name: Any) -> int | None:
    """The EPSG code of a CRS name such as ``EPSG:3857``, or ``None`` when it has none."""
    if not isinstance(name, str):
        return None
    if _LONGITUDE_FIRST_RE.search(name):
        return WGS84_SRID
    match = _EPSG_NAME_RE.search(name)
    return int(match.group(1)) if match is not None else None


def as_feature_collection(value: Any) -> dict[str, Any] | None:
    """*value* as a feature collection when it is one or is a single feature, with its coordinate system kept."""
    if not isinstance(value, Mapping):
        return None
    if value.get("type") == "FeatureCollection" and isinstance(value.get("features"), list):
        return dict(value)
    if value.get("type") != "Feature" or "geometry" not in value:
        return None
    reference = {key: value[key] for key in ("crs", "coordRefSys", SPATIAL_REFERENCE_KEY) if key in value}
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
    except ValueError:
        return None
    return as_feature_collection(document)
