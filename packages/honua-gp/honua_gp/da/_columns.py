"""Read and write one cursor row: which fields its columns name, and what each value stands for."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from copy import deepcopy
from typing import Any

from honua_gp._errors import HonuaGpConfigurationError
from honua_gp._geojson import geometry_centroid_xy
from honua_gp._layer_reads import DEFAULT_OID_FIELD, LayerReader, attrs_for_feature, oid_from_feature
from honua_gp._output_artifact import OutputArtifactSource

from ._edits import _as_read, _changed_geometry, _geometry_for_write

_SHAPE_TOKENS = frozenset({"SHAPE@", "SHAPE@JSON", "SHAPE@X", "SHAPE@Y", "SHAPE@XY"})


def _named_columns(requested: Sequence[str], layer: LayerReader) -> tuple[str, ...]:
    """The requested columns with ``*`` replaced by every field of the layer, in the layer's order."""

    is_job_result = isinstance(layer.source, OutputArtifactSource)
    names = layer.source.field_names() if is_job_result else tuple(field.name for field in layer.fields)
    if "*" in requested:
        if not names and not is_job_result:
            reason = f": {layer.schema_error}" if layer.schema_error is not None else ""
            raise HonuaGpConfigurationError(
                f"field_names='*' needs the layer's list of fields, which the source does not give{reason}. "
                "Name the fields."
            ) from layer.schema_error
        expanded = tuple(dict.fromkeys(column for name in requested for column in (names if name == "*" else (name,))))
    else:
        expanded = tuple(requested)
    if names:
        canonical = {name.upper(): name for name in names}
        for column in expanded:
            upper = column.upper()
            if upper in _SHAPE_TOKENS or upper == "OID@":
                continue
            if upper not in canonical:
                valid = ", ".join(names)
                label = layer.alias.name if layer.alias is not None else layer.source
                raise HonuaGpConfigurationError(
                    f"Unknown field {column!r} on {label!r}. Valid fields: {valid}."
                )
    return expanded


def _value_tokens(columns: Sequence[str], layer: LayerReader) -> tuple[str, ...]:
    """What each column's value stands for: the layer's own shape field holds a coordinate pair."""

    shape_fields = {field.name.upper() for field in layer.fields if field.is_geometry}
    return tuple("SHAPE@XY" if column.upper() in shape_fields else column for column in columns)


def _values_for_row(
    feature: Any, fields: Sequence[str], *, oid_field: str = DEFAULT_OID_FIELD
) -> tuple[Any, ...]:
    attrs = attrs_for_feature(feature)
    attrs_by_lower = {str(key).lower(): value for key, value in attrs.items()}

    geometry = getattr(feature, "geometry", None)
    if geometry is None and isinstance(feature, Mapping):
        geometry = feature.get("geometry")

    out: list[Any] = []
    for field in fields:
        upper = field.upper()
        if upper in _SHAPE_TOKENS:
            out.append(_shape_value(geometry, upper))
        elif upper == "OID@":
            out.append(oid_from_feature(feature, attrs, oid_field=oid_field))
        else:
            out.append(attrs[field] if field in attrs else attrs_by_lower.get(field.lower()))
    return tuple(out)


def _shape_value(geometry: Any, shape_field: str) -> Any:
    if geometry is None:
        return None
    if shape_field == "SHAPE@JSON":
        try:
            return json.dumps(geometry)
        except (TypeError, ValueError):
            return None
    if shape_field == "SHAPE@":
        return geometry
    xy = geometry_centroid_xy(geometry)
    if xy is None:
        return None
    return xy[0] if shape_field == "SHAPE@X" else (xy[1] if shape_field == "SHAPE@Y" else xy)


def _payload_for_row(
    row: Sequence[Any], fields: Sequence[str], *, oid_field: str = DEFAULT_OID_FIELD
) -> dict[str, Any]:
    """The feature to insert for *row*."""

    attributes, tokens = _attributes_and_tokens(row, fields)
    if "OID@" in tokens:
        attributes[oid_field] = tokens.pop("OID@")
    return _feature_payload(attributes, _geometry_for_write(tokens))


def _payload_for_update(row: Sequence[Any], fields: Sequence[str], current_shape: Mapping[str, Any]) -> dict[str, Any]:
    """The changes that *row* makes to a feature whose shape columns were read as *current_shape*."""

    attributes, tokens = _attributes_and_tokens(row, fields)
    tokens.pop("OID@", None)
    return _feature_payload(attributes, _changed_geometry(tokens, current_shape))


def _shape_of_row(row: Sequence[Any], fields: Sequence[str]) -> dict[str, Any]:
    """A copy of the shape columns of *row*, which stays as it is when the script changes a shape in place."""

    columns = zip((field.upper() for field in fields), row, strict=True)
    return deepcopy({column: _as_read(column, value) for column, value in columns if column in _SHAPE_TOKENS})


def _feature_payload(attributes: Mapping[str, Any], geometry: Any) -> dict[str, Any]:
    return deepcopy({"attributes": attributes, **({} if geometry is None else {"geometry": geometry})})


def _attributes_and_tokens(row: Sequence[Any], fields: Sequence[str]) -> tuple[dict[str, Any], dict[str, Any]]:
    # Explicit length check so a short / long row surfaces as
    # HonuaGpConfigurationError (which subclasses ExecuteError) instead of
    # the bare ValueError that ``zip(..., strict=True)`` would otherwise raise
    # past the documented ``except ExecuteError:`` catch surface.
    if len(row) != len(fields):
        raise HonuaGpConfigurationError(
            f"cursor edit row has {len(row)} value(s) but field_names declares "
            f"{len(fields)}; the row must match the cursor's field list."
        )
    attributes: dict[str, Any] = {}
    tokens: dict[str, Any] = {}
    for value, field in zip(row, fields, strict=True):
        upper = field.upper()
        if upper.startswith("SHAPE@") and upper in tokens and _as_read(upper, tokens[upper]) != _as_read(upper, value):
            raise HonuaGpConfigurationError(f"Two columns of the row give {field} differently.")
        if upper == "OID@" or upper.startswith("SHAPE@"):
            tokens[upper] = value
        else:
            attributes[field] = value
    return attributes, tokens


def _out_fields_for_cursor(
    fields: Sequence[str], *, oid_field: str = DEFAULT_OID_FIELD
) -> tuple[str, ...] | None:
    if any(field == "*" for field in fields):
        return None
    out_fields: list[str] = []
    for field in fields:
        upper = field.upper()
        if upper == "OID@":
            out_fields.append(oid_field)
        elif upper in _SHAPE_TOKENS:
            continue
        else:
            out_fields.append(field)
    if not out_fields:
        return None
    return tuple(dict.fromkeys(out_fields))


def _return_geometry_for_cursor(fields: Sequence[str]) -> bool:
    return any(field.upper() in _SHAPE_TOKENS for field in fields)
