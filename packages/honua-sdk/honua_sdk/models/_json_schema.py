"""Field facts that a JSON Schema property states, as OGC API collections describe their fields."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

_FORMAT_TYPES = {
    "date-time": "date-time",
    "date": "date-only",
    "time": "time",
    "uuid": "uuid",
    "int64": "big_integer",
    "byte": "binary",
    "binary": "binary",
}
_GEOMETRY_FORMAT = "geometry-"
_GEOJSON_SCHEMA = "geojson.org/schema/"
_GEOMETRY_LABELS = {
    "point": "Point",
    "multipoint": "MultiPoint",
    "linestring": "Polyline",
    "multilinestring": "Polyline",
    "polygon": "Polygon",
    "multipolygon": "Polygon",
}


def field_facts(spec: Mapping[str, Any]) -> dict[str, Any]:
    """Return *spec* as a GeoServices field mapping: its type, nullability, length, alias and default."""
    spec, accepts_null = _without_null(spec)
    facts = {"length": spec.get("maxLength"), "alias": spec.get("title"), "defaultValue": spec.get("default"), **spec}
    if _geometry_name(spec) is not None:
        facts["type"] = "geometry"
    else:
        facts["type"] = _FORMAT_TYPES.get(str(spec.get("format")).lower(), spec.get("type"))
    if accepts_null is not None:
        facts.setdefault("nullable", accepts_null)
    return facts


def geometry_type(properties: Mapping[str, Any]) -> str | None:
    """Return the type of the first geometry among *properties*, or ``None`` when it has no single one."""
    specs = (_without_null(spec)[0] for spec in properties.values() if isinstance(spec, Mapping))
    name = next((name for name in map(_geometry_name, specs) if name is not None), None)
    return None if name is None else _GEOMETRY_LABELS.get(name)


def _without_null(spec: Mapping[str, Any]) -> tuple[Mapping[str, Any], bool | None]:
    """Return *spec* without its null alternative, and whether it had one. ``None`` means that it lists none."""
    for keyword in ("anyOf", "oneOf"):
        alternatives = spec.get(keyword)
        if isinstance(alternatives, Sequence):
            stated = [item for item in alternatives if isinstance(item, Mapping) and item.get("type") != "null"]
            accepts_null = len(stated) < len(alternatives)
            return ({**spec, **stated[0]} if len(stated) == 1 else spec), accepts_null
    types = spec.get("type")
    if isinstance(types, Sequence) and not isinstance(types, str):
        stated_types = [item for item in types if item != "null"]
        only_type = stated_types[0] if len(stated_types) == 1 else None
        return {**spec, "type": only_type}, "null" in types
    return spec, None


def _geometry_name(spec: Mapping[str, Any]) -> str | None:
    """Return the lower-case name of the geometry that *spec* describes, or ``None`` for another value."""
    reference, value_format = str(spec.get("$ref")).lower(), str(spec.get("format")).lower()
    if _GEOJSON_SCHEMA in reference:
        return reference.rpartition("/")[2].removesuffix(".json")
    return value_format.removeprefix(_GEOMETRY_FORMAT) if value_format.startswith(_GEOMETRY_FORMAT) else None
