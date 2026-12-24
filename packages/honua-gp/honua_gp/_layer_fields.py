"""Describe the fields of a layer, as a tool, a cursor or an array export needs them."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

_GEOMETRY_TYPES = frozenset({"esriFieldTypeGeometry", "geometry"})
_OBJECT_ID_TYPES = frozenset({"esriFieldTypeOID", "oid"})


@dataclass(frozen=True, slots=True)
class LayerField:
    name: str
    type: str | None

    @property
    def is_geometry(self) -> bool:
        return self.type in _GEOMETRY_TYPES

    @property
    def is_object_id(self) -> bool:
        return self.type in _OBJECT_ID_TYPES


def _attribute(entry: Any, name: str) -> Any:
    return entry.get(name) if isinstance(entry, Mapping) else getattr(entry, name, None)


def fields_of_schema(schema: Any) -> tuple[LayerField, ...]:
    """The named fields of a layer schema, in the layer's order; empty when the schema lists none."""

    entries = _attribute(schema, "fields")
    if not isinstance(entries, Iterable) or isinstance(entries, (str, bytes)):
        return ()
    named = ((_attribute(entry, "name"), _attribute(entry, "type")) for entry in entries)
    return tuple(
        LayerField(name.strip(), kind if isinstance(kind, str) else None)
        for name, kind in named
        if isinstance(name, str) and name.strip()
    )


__all__ = ["LayerField", "fields_of_schema"]
