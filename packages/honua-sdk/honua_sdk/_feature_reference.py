"""The coordinate system of features, as the data itself states it.

A reference is a GeoServices ``spatialReference`` mapping. With a ``wkid`` or ``wkt`` the coordinates
are x, y. With a ``uri`` they are in the axis order that the system defines. ``UNKNOWN_REFERENCE``
means that a system was asked for or expected and is not stated.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from typing import Any

from ._axis_order import x_first
from ._geojson_crs import CRS_MEMBERS, crs_from_geojson
from ._result_crs import (
    UNKNOWN_REFERENCE,
    WGS84_WKID,
    _crs_for_typed,
    _crs_from_spatial_reference,
    geojson_2008_reference,
    reference_from_crs,
    whole_wkid,
)

_WGS84_REFERENCE: Mapping[str, Any] = {"wkid": WGS84_WKID}
_WGS84 = f"EPSG:{WGS84_WKID}"
#: Protocols whose GeoJSON is longitude, latitude unless it states something else. ``""`` is a feature the caller made.
_GEOJSON_PROTOCOLS = frozenset({"", "ogc-features", "stac", "odata"})
#: Protocols whose features never hold GeoJSON, so the caller has put it there. ``None`` is a typed ``Feature``.
_GEOSERVICES_PROTOCOLS = frozenset({None, "feature-server", "geoservices-feature-service", "geoservices-map-service"})


@dataclass(frozen=True, slots=True)
class CoordinateSystem:
    """What a collection states about its coordinates: ``crs`` names the system, ``None`` when it is unknown.

    ``uri`` is set when it also fixes the axis order of the coordinates.
    """

    crs: str | None
    uri: str | None = None

    def x_first(self, feature: Any, geometry: Mapping[str, Any]) -> Mapping[str, Any]:
        """Return the GeoJSON *geometry* of *feature* with its coordinates in x, y order."""
        return x_first(geometry, axis_uri(feature_reference(feature)) or self.uri)


def geojson_reference(geojson: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """Return the reference that a GeoJSON object states in its own members. ``None`` means that it has none."""
    if not any(member in geojson for member in CRS_MEMBERS):
        return None
    uri = geojson.get("coordRefSys")
    if isinstance(uri, str):
        return {"uri": uri.strip()} if uri.strip() else UNKNOWN_REFERENCE
    return reference_from_crs(crs_from_geojson(geojson)) or UNKNOWN_REFERENCE


def geometry_reference(geometry: Any) -> Mapping[str, Any] | None:
    """Return the reference that *geometry* states itself. ``None`` means that it states none."""
    if not isinstance(geometry, Mapping):
        return None
    if isinstance(geometry.get("spatialReference"), Mapping) and geometry["spatialReference"]:
        reference: Mapping[str, Any] = geometry["spatialReference"]
        return reference
    return geojson_2008_reference(geometry) if geometry.get("crs") is not None else None


def _with_axis_order_of(
    stated: Mapping[str, Any] | None, reference: Mapping[str, Any] | None
) -> Mapping[str, Any] | None:
    """Return *reference*, or *stated* when that names the same system together with its axis order."""
    is_same = _crs_from_spatial_reference(stated) == _crs_from_spatial_reference(reference)
    return stated if is_same and axis_uri(stated) else reference


def feature_reference(feature: Any) -> Mapping[str, Any] | None:
    """Return the reference of the coordinates of *feature*. ``None`` means that nothing states or implies one."""
    is_mapping = isinstance(feature, Mapping)
    geometry = feature.get("geometry") if is_mapping else getattr(feature, "geometry", None)
    stated = geojson_reference(feature) if is_mapping else getattr(feature, "spatial_reference", None)
    if own := geometry_reference(geometry):
        is_in_x_y = isinstance(geometry, Mapping) and "spatialReference" in geometry
        return own if is_in_x_y else _with_axis_order_of(stated, own)
    protocol = "" if is_mapping else getattr(feature, "protocol", None)
    is_geojson = isinstance(geometry, Mapping) and "type" in geometry
    if is_geojson and protocol in _GEOSERVICES_PROTOCOLS:
        return _reference_of_replacement(stated)
    return stated or (_WGS84_REFERENCE if is_geojson and protocol in _GEOJSON_PROTOCOLS else None)


def _reference_of_replacement(stated: Mapping[str, Any] | None) -> Mapping[str, Any]:
    """Return the reference of GeoJSON that took the place of a geometry in the *stated* system.

    It is longitude, latitude by its own rules and in the *stated* system by those of the
    feature. When these differ, nothing tells which one the caller means.
    """
    is_longitude_latitude = not stated or _crs_from_spatial_reference(stated) == _WGS84
    return _WGS84_REFERENCE if is_longitude_latitude else UNKNOWN_REFERENCE


def _check_same_system(system: CoordinateSystem, features: Iterable[Any]) -> None:
    """Refuse *features* that state another system than their collection, as pages of one answer can."""
    stated = common_system(filter(states_reference, features))
    if stated is not None and stated.crs != system.crs:
        raise _different_systems({stated.crs, system.crs})


def _different_systems(systems: Iterable[str | None]) -> ValueError:
    names = sorted(name or "an unknown system" for name in systems)
    return ValueError(f"The features are in different coordinate systems: {', '.join(names)}. Reproject them.")


def common_system(features: Iterable[Any]) -> CoordinateSystem | None:
    """Return the one system of all *features* that have a geometry or state a system. ``None`` means that none does."""
    references = {
        id(reference): reference
        for item in features
        if (reference := feature_reference(item)) is not None or _has_geometry(item)
    }
    systems = {_crs_from_spatial_reference(reference) for reference in references.values()}
    if len(systems) > 1:
        raise _different_systems(systems)
    return CoordinateSystem(systems.pop()) if systems else None


def coordinate_system(collection: Any) -> CoordinateSystem:
    """Return the system of a ``Result``, ``FeatureSet``, GeoJSON ``FeatureCollection`` or sequence of features."""
    if isinstance(collection, Mapping):
        return _mapping_system(collection)
    features = getattr(collection, "features", collection)
    if features is collection:
        return common_system(features) or CoordinateSystem(None)
    stated = list(_stated_references(collection))
    reference = next((item for item in stated if _crs_from_spatial_reference(item)), stated[0] if stated else None)
    if reference is not None:
        system = CoordinateSystem(_crs_from_spatial_reference(reference), axis_uri(reference))
        _check_same_system(system, features)
        return system
    asked_for = getattr(getattr(collection, "query", None), "crs", None)
    is_answer_in_another_crs = asked_for is not None and _crs_for_typed(asked_for) != _WGS84
    if is_answer_in_another_crs and not any(map(states_reference, features)):
        return CoordinateSystem(None)
    is_geojson = getattr(collection, "protocol", None) in _GEOJSON_PROTOCOLS
    return common_system(features) or CoordinateSystem(_WGS84 if is_geojson else None)


def stated_axis_uri(collection: Any) -> str | None:
    """Return the identifier with which *collection* itself fixes the axis order of its coordinates, if it does."""
    stated = [geojson_reference(collection)] if isinstance(collection, Mapping) else _stated_references(collection)
    return next(filter(None, map(axis_uri, stated)), None)


def _mapping_system(collection: Mapping[str, Any]) -> CoordinateSystem:
    reference = geojson_reference(collection)
    features = collection.get("features")
    rows = features if isinstance(features, list | tuple) else ()
    if reference is None:
        return common_system(rows) or CoordinateSystem(_WGS84)
    system = CoordinateSystem(_crs_from_spatial_reference(reference), axis_uri(reference))
    _check_same_system(system, rows)
    return system


def states_reference(feature: Any) -> bool:
    """Whether the data names a system for *feature*, as opposed to the default of GeoJSON."""
    reference = feature_reference(feature)
    return reference is not None and reference is not _WGS84_REFERENCE


def _has_geometry(feature: Any) -> bool:
    geometry = feature.get("geometry") if isinstance(feature, Mapping) else getattr(feature, "geometry", None)
    return bool(geometry)


def _stated_references(result: Any) -> Iterator[Mapping[str, Any]]:
    payloads = (getattr(result, "raw", None), getattr(result, "extent", None))
    stated = [payload.get("spatialReference") for payload in payloads if isinstance(payload, Mapping)]
    for reference in (*stated, getattr(result, "spatial_reference", None)):
        if isinstance(reference, Mapping) and reference:
            yield reference


def geoservices_label(reference: Mapping[str, Any]) -> dict[str, Any] | None:
    """Return the ``spatialReference`` of x, y coordinates in *reference*. ``None`` means that it has no code.

    A server takes coordinates with only a definition for those of the layer.
    """
    codes = {key: code for key in ("wkid", "latestWkid") if (code := whole_wkid(reference.get(key))) is not None}
    described = None if codes else reference_from_crs(_crs_from_spatial_reference(reference))
    return described if described and "wkid" in described else codes or None


def axis_uri(reference: Mapping[str, Any] | None) -> str | None:
    """Return the identifier that also fixes the axis order. Protocols that state a WKID always send x, y."""
    uri = (reference or {}).get("uri")
    return uri if isinstance(uri, str) else None


__all__ = [
    "UNKNOWN_REFERENCE",
    "CoordinateSystem",
    "axis_uri",
    "common_system",
    "coordinate_system",
    "feature_reference",
    "geojson_reference",
    "geometry_reference",
    "geoservices_label",
    "stated_axis_uri",
    "states_reference",
]
