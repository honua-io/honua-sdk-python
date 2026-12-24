"""One encoder from the feature shapes a caller can hold to the features that applyEdits takes."""

from __future__ import annotations

import json
import math
import sys
from collections.abc import Iterable, Mapping, Sequence
from copy import deepcopy
from datetime import date, time
from decimal import Decimal
from numbers import Integral
from typing import TYPE_CHECKING, Any, TypeAlias
from uuid import UUID

from ._axis_order import x_first
from ._feature_reference import axis_uri, feature_reference, geometry_reference, geoservices_label
from ._query import query_feature_from_geojson
from .errors import HonuaInvalidFeatureError
from .models import Feature, QueryFeature
from .models._edits import _object_id_field, _object_id_value
from .models._features import _GeoServicesAttributes
from .models._geometry import geojson_to_geoservices_geometry

if TYPE_CHECKING:
    import geopandas as gpd

EditFeature: TypeAlias = "Mapping[str, Any] | Feature | QueryFeature"
#: What ``adds`` and ``updates`` accept.
EditFeatures: TypeAlias = "Iterable[EditFeature] | gpd.GeoDataFrame"

_DEFAULT_OBJECT_ID_FIELD = "OBJECTID"
_INT64_LIMIT = 2**63
_NOT_A_TIME = "NaT"
_WIRE_FEATURE_KEYS = frozenset({"attributes", "geometry", "id"})
_WIRE_GEOMETRY_KEYS = frozenset({"x", "points", "paths", "rings", "curvePaths", "curveRings"})
_GEOJSON_SPATIAL_REFERENCE = {"wkid": 4326}
_ACCEPTED_SHAPES = (
    "Pass a Feature or QueryFeature, a GeoJSON Feature, a mapping with 'attributes' and 'geometry', or a GeoDataFrame."
)


def is_geodataframe(value: Any) -> bool:
    """Whether *value* is a GeoDataFrame. A caller can only hold one when geopandas is imported."""
    geopandas = sys.modules.get("geopandas")
    return geopandas is not None and isinstance(value, geopandas.GeoDataFrame)


def is_whole_feature(value: Any) -> bool:
    """Whether *value* is a feature, as opposed to a plain mapping of attribute values."""
    if isinstance(value, (Feature, QueryFeature)):
        return True
    return isinstance(value, Mapping) and (
        value.get("type") == "Feature" or isinstance(value.get("attributes"), Mapping)
    )


def encode_adds(features: EditFeatures) -> list[dict[str, Any]]:
    """Encode the features of an insert. A feature ``id`` is not sent, because the server assigns object IDs."""
    return [feature for feature, _ in _encoded(features)]


def encode_updates(features: EditFeatures) -> list[dict[str, Any]]:
    """Encode the features of an update, each with its object ID among the attributes."""
    return [_with_object_id(feature, identity) for feature, identity in _encoded(features)]


def with_json_values(features: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return encoded *features* with attribute values that JSON holds without a change, or name the one it cannot."""
    return [
        {**feature, "attributes": {name: _json_value(name, value) for name, value in feature["attributes"].items()}}
        for feature in features
    ]


def _json_value(name: str, value: Any) -> Any:
    if isinstance(value, Decimal):
        return _json_number(name, value)
    if value is None or isinstance(value, str | int):
        return value
    try:
        json.dumps(value, allow_nan=False)
    except (TypeError, ValueError, RecursionError) as error:
        raise HonuaInvalidFeatureError(f"The value {_shown(value)} of {name!r} does not fit JSON: {error}") from error
    return value


def _json_number(name: str, value: Decimal) -> int | float:
    if value.is_finite():
        is_integer = value == value.to_integral_value() and value.copy_abs() < _INT64_LIMIT
        number = int(value) if is_integer else float(value)
        if isinstance(number, int) or Decimal(repr(number)) == value:
            return number
    raise HonuaInvalidFeatureError(
        f"The decimal {value} of {name!r} does not fit a JSON number. Edit the layer over gRPC, or round the value."
    )


def _plain_value(value: Any) -> Any:
    """Return a date, a time or a UUID as its ISO text, and a scalar of an array library as a Python number."""
    if isinstance(value, date | time):
        text = value.isoformat()
        return None if text == _NOT_A_TIME else text
    if isinstance(value, UUID):
        return str(value)
    if type(value).__name__ == "NAType":
        return None
    if getattr(value, "shape", None) != ():
        return value
    kind = getattr(value.dtype, "kind", None)
    if kind == "m":  # A duration has no form in JSON, and its item is a bare count.
        return value
    return _plain_value(_array_time(value)) if kind == "M" else value.item()


def _array_time(value: Any) -> Any:
    """Return a ``datetime64`` as a date or datetime, or as text when Python has none for it."""
    moment = value.item()
    if not isinstance(moment, int):
        return moment
    shortened = value.astype("datetime64[us]")
    plain = shortened.item()
    return str(value) if isinstance(plain, int) or shortened != value else plain


def encode_geometry(geometry: Any, row_reference: Mapping[str, Any] | None = None) -> dict[str, Any] | None:
    """Encode one edit geometry, labelled with the system that it states, so that the server projects it.

    A GeoJSON mapping that states none is longitude, latitude. A Shapely geometry or a
    GeoServices mapping that states none is in *row_reference*, the system of the row it
    changes, or else in the coordinates of the layer.
    """
    is_geojson = isinstance(geometry, Mapping) and "type" in geometry
    default = _GEOJSON_SPATIAL_REFERENCE if is_geojson else row_reference
    return _encode_located(geometry, geometry_reference(geometry) or default)


def _encode_located(geometry: Any, reference: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Encode *geometry*, whose coordinates are in *reference*, or in those of the layer without one."""
    if geometry is None:
        return None
    if isinstance(geometry, Mapping) and "type" not in geometry:
        if _WIRE_GEOMETRY_KEYS.isdisjoint(geometry):
            raise HonuaInvalidFeatureError(f"Not a point, multipoint, polyline or polygon: {_shown(geometry)}.")
        encoded = _with_checked_reference(geometry)
        return encoded if "spatialReference" in encoded else _labelled(encoded, reference)
    interface = geometry if isinstance(geometry, Mapping) else getattr(geometry, "__geo_interface__", None)
    if not isinstance(interface, Mapping):
        raise HonuaInvalidFeatureError(f"Not a geometry: {_shown(geometry)}.")
    if getattr(geometry, "is_empty", False):
        return None
    try:
        in_xy_order = x_first(interface, axis_uri(reference))
    except (KeyError, TypeError, ValueError) as error:
        raise HonuaInvalidFeatureError(f"Not a usable GeoJSON geometry: {_shown(geometry)}. {error}") from error
    return _labelled(_from_geojson(in_xy_order), reference)


def _labelled(geometry: dict[str, Any], reference: Mapping[str, Any] | None) -> dict[str, Any]:
    if reference is None:
        return geometry
    label = geoservices_label(reference)
    if label is None:
        raise HonuaInvalidFeatureError(
            "The coordinate system of the geometry is unknown or has no EPSG or ESRI code, so the server could store"
            " it in the wrong place. Name the system in the spatialReference of the geometry, or reproject it."
        )
    return {**geometry, "spatialReference": label}


def _with_checked_reference(geometry: Mapping[str, Any]) -> dict[str, Any]:
    encoded = deepcopy(dict(geometry))
    reference = encoded.get("spatialReference")
    if reference is None or reference == {}:
        encoded.pop("spatialReference", None)
        return encoded
    codes = [reference.get(key) for key in ("wkid", "latestWkid")] if isinstance(reference, Mapping) else [""]
    label = geoservices_label(reference) if all(code is None or type(code) is int for code in codes) else None
    if label is None:
        raise HonuaInvalidFeatureError(f"Not a spatial reference with an EPSG or ESRI code: {_shown(reference)}.")
    return {**encoded, "spatialReference": {**reference, **label}}


def _shown(value: Any) -> str:
    text = repr(value)
    return text if len(text) <= 80 else f"{text[:80]}..."  # noqa: PLR2004


def _from_geojson(geometry: Mapping[str, Any]) -> dict[str, Any]:
    try:
        encoded = geojson_to_geoservices_geometry(geometry)
    except (TypeError, ValueError, IndexError) as error:
        raise HonuaInvalidFeatureError(f"Not a usable GeoJSON geometry: {_shown(geometry)}. {error}") from error
    if encoded.get("z") is not None:
        encoded["hasZ"] = True
    return encoded


def encode_with_ids(features: EditFeatures) -> list[tuple[dict[str, Any], int | None]]:
    """Encode *features*, each next to the object ID that names it, if it has one."""
    return [
        (feature, object_id if object_id is not None else _object_id_in(feature["attributes"], field))
        for feature, (field, object_id) in _encoded(features)
    ]


def _object_id_name(attributes: Mapping[str, Any], field: str) -> str | None:
    unnamed = [name for name in attributes if not isinstance(name, str)]
    if unnamed:
        raise HonuaInvalidFeatureError(f"A field name must be text, not {_shown(unnamed[0])}.")
    try:
        return _object_id_field(attributes, field)
    except ValueError as error:
        raise HonuaInvalidFeatureError(str(error)) from error


def _object_id_in(attributes: Mapping[str, Any], field: str) -> int | None:
    name = _object_id_name(attributes, field)
    if name is None or attributes[name] is None:
        return None
    try:
        return _object_id_value(attributes[name])
    except ValueError as error:
        raise HonuaInvalidFeatureError(f"Not an object ID: {_shown(attributes[name])}.") from error


#: The name of the object ID field and, when the feature carries its ID beside the attributes, the ID.
_Identity: TypeAlias = "tuple[str, int | None]"


def _encoded(features: EditFeatures) -> list[tuple[dict[str, Any], _Identity]]:
    if is_geodataframe(features):
        return _encode_frame(features)
    if isinstance(features, (str, bytes, Mapping)) or not isinstance(features, Iterable):
        raise HonuaInvalidFeatureError(f"Expected a list of features, not {_shown(features)}. {_ACCEPTED_SHAPES}")
    return [_encode_one(feature, position) for position, feature in enumerate(features)]


def _encode_one(feature: Any, position: int) -> tuple[dict[str, Any], _Identity]:
    try:
        if isinstance(feature, Feature):
            return _encode_feature(feature), (feature.object_id_field or _DEFAULT_OBJECT_ID_FIELD, None)
        if isinstance(feature, QueryFeature):
            return _encode_query_feature(feature), _identity(feature)
        if isinstance(feature, Mapping):
            if feature.get("type") == "Feature":
                return _encode_geojson_feature(feature)
            return _encode_wire_feature(feature)
    except HonuaInvalidFeatureError as error:
        raise HonuaInvalidFeatureError(f"Feature {position}: {error}") from error
    raise HonuaInvalidFeatureError(f"Feature {position} is not a feature: {_shown(feature)}. {_ACCEPTED_SHAPES}")


def _plain_attributes(attributes: Mapping[str, Any]) -> dict[str, Any]:
    return {name: _plain_value(value) for name, value in deepcopy(dict(attributes)).items()}


def _wire(attributes: Mapping[str, Any], geometry: Mapping[str, Any] | None) -> dict[str, Any]:
    feature: dict[str, Any] = {"attributes": _plain_attributes(attributes)}
    if geometry is not None:
        feature["geometry"] = geometry
    return feature


def _encode_feature(feature: Feature) -> dict[str, Any]:
    geometry = _encode_located(feature.geometry, feature_reference(feature))
    if geometry is not None:
        if feature.has_z:
            geometry.setdefault("hasZ", True)
        if feature.has_m:
            geometry.setdefault("hasM", True)
    return _wire(feature.attributes, geometry)


def _encode_query_feature(feature: QueryFeature) -> dict[str, Any]:
    return _wire(feature.properties, _encode_located(feature.geometry, feature_reference(feature)))


def _encode_geojson_feature(feature: Mapping[str, Any]) -> tuple[dict[str, Any], _Identity]:
    for key in ("properties", "geometry"):
        if feature.get(key) is not None and not isinstance(feature[key], Mapping):
            raise HonuaInvalidFeatureError(f"The {key} of a GeoJSON Feature must be a mapping or null.")
    parsed = query_feature_from_geojson(feature, source="", protocol="ogc-features")
    return _encode_query_feature(parsed), _identity(parsed)


def _encode_wire_feature(feature: Mapping[str, Any]) -> tuple[dict[str, Any], _Identity]:
    unknown = [str(key) for key in feature if key not in _WIRE_FEATURE_KEYS]
    attributes = feature.get("attributes", {})
    if unknown or not isinstance(attributes, Mapping) or not feature.keys() & {"attributes", "geometry"}:
        raise HonuaInvalidFeatureError(f"Not a feature mapping: {_shown(dict(feature))}. {_ACCEPTED_SHAPES}")
    encoded: dict[str, Any] = {"attributes": _plain_attributes(attributes)}
    if "geometry" in feature:
        encoded["geometry"] = encode_geometry(feature["geometry"])
    return encoded, _identity_from(_DEFAULT_OBJECT_ID_FIELD, feature.get("id"))


def _identity(feature: QueryFeature) -> _Identity:
    return _identity_from(_field_of(feature.properties), feature.id)


def _field_of(attributes: Mapping[str, Any]) -> str:
    return attributes.object_id_field if isinstance(attributes, _GeoServicesAttributes) else _DEFAULT_OBJECT_ID_FIELD


def _identity_from(field: str, feature_id: Any) -> _Identity:
    try:
        return field, _object_id_value(feature_id)
    except ValueError:
        return field, None


def _with_object_id(feature: dict[str, Any], identity: _Identity) -> dict[str, Any]:
    field, object_id = identity
    if _object_id_name(feature["attributes"], field) is not None or object_id is None:
        return feature
    return {**feature, "attributes": {**feature["attributes"], field: object_id}}


def _encode_frame(frame: Any) -> list[tuple[dict[str, Any], _Identity]]:
    from .geopandas import (  # noqa: PLC0415 -- optional dependency
        geodataframe_to_features,
        geoservices_spatial_reference,
        sdk_added_columns,
        sdk_object_id_field,
    )

    try:
        crs = frame.crs
    except AttributeError as error:
        raise HonuaInvalidFeatureError("The GeoDataFrame has no active geometry column.") from error
    if crs is not None and geoservices_spatial_reference(crs) is None:
        raise HonuaInvalidFeatureError(
            f"The CRS of the GeoDataFrame has no EPSG or ESRI code: {_shown(crs.to_string())}."
            " Reproject it with to_crs()."
        )
    try:
        features = geodataframe_to_features(frame)
    except (TypeError, ValueError, IndexError) as error:
        raise HonuaInvalidFeatureError(f"The GeoDataFrame cannot be written: {error}") from error
    field = sdk_object_id_field(frame) or _DEFAULT_OBJECT_ID_FIELD
    for feature in features:
        attributes = feature["attributes"]
        name = _object_id_name(attributes, field)
        if name is not None:
            attributes[name] = _whole_number(attributes[name])
    has_added_id = "id" in sdk_added_columns(frame) and "id" in frame.columns
    ids: Sequence[Any] = frame["id"].tolist() if has_added_id else [None] * len(features)
    return [
        (feature, _identity_from(field, _whole_number(value))) for feature, value in zip(features, ids, strict=True)
    ]


def _whole_number(value: Any) -> Any:
    """Return a whole number as an integer, which pandas makes a float when another row has no value."""
    if isinstance(value, float | Decimal):
        is_whole = math.isfinite(value) and value == int(value)
    else:
        is_whole = isinstance(value, Integral)
    return int(value) if is_whole and not isinstance(value, bool) else value
