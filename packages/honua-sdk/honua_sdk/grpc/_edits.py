"""Domain models and versioned protobuf conversion for native feature edits."""
from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

from honua_sdk._masked_printing import print_without_credentials
from honua_sdk.errors import HonuaInvalidFeatureError

from ._models import Feature
from ._proto_adapter import _to_proto_geometry

_EMPTY_STR_MAPPING: Mapping[str, str] = MappingProxyType({})

if TYPE_CHECKING:
    from ._generated.geospatial.v1 import common_pb2 as common
    from ._generated.geospatial.v1 import execution_types_pb2 as execution
    from ._generated.geospatial.v1 import feature_service_pb2 as pb2
    from ._generated.geospatial.v1 import spatial_types_pb2 as spatial


@dataclass
class ApplyEditsRequest:
    """Native edit batch; rollback defaults to atomic failure handling.

    ``force_write`` and ``idempotency_key`` retain their geospatial.v1 semantics.
    The client never retries mutations or switches to REST automatically.
    """

    service_id: str = ""
    layer_id: int = 0
    adds: list[Feature] = field(default_factory=list)
    updates: list[Feature] = field(default_factory=list)
    deletes: list[int] = field(default_factory=list)
    rollback_on_failure: bool = True
    force_write: bool = False
    idempotency_key: str = ""


@print_without_credentials
@dataclass(frozen=True, slots=True)
class EditError:
    """Server error detail, including rollback and remediation information."""

    code: int = 0
    message: str = ""
    details: Mapping[str, str] = field(default_factory=dict)
    category: int = 0
    phase: str = ""
    node_id: str = ""
    retryability: int = 0
    suggested_action: str = ""
    severity: int = 0
    remedy: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.details, MappingProxyType):
            wrapped = _EMPTY_STR_MAPPING if not self.details else MappingProxyType(dict(self.details))
            object.__setattr__(self, "details", wrapped)


@dataclass(frozen=True, slots=True)
class EditResult:
    """One result in server order; success does not override a batch error."""

    object_id: int = 0
    success: bool = False
    error: EditError | None = None


@dataclass(frozen=True, slots=True)
class ApplyEditsResponse:
    """Native edit results. Inspect both the batch error and per-feature errors."""

    add_results: tuple[EditResult, ...] = ()
    update_results: tuple[EditResult, ...] = ()
    delete_results: tuple[EditResult, ...] = ()
    error: EditError | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "add_results", tuple(self.add_results))
        object.__setattr__(self, "update_results", tuple(self.update_results))
        object.__setattr__(self, "delete_results", tuple(self.delete_results))


# bool before int: a bool is also an int.
_SCALAR_CASES: tuple[tuple[type, str], ...] = (
    (bool, "bool_value"),
    (int, "int64_value"),
    (float, "double_value"),
    (str, "string_value"),
    (bytes, "bytes_value"),
)


def _attribute(value: object) -> common.AttributeValue:
    from ._generated.geospatial.v1 import common_pb2 as common  # noqa: PLC0415 -- optional protobuf dependency

    if value is None:
        return common.AttributeValue(null_value=common.NULL_VALUE)
    if isinstance(value, (dict, list)):
        return common.AttributeValue(json_value=json.dumps(value, separators=(",", ":"), allow_nan=False))
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError(f"A native edit cannot write the decimal {value}.")
        return common.AttributeValue(decimal_value=f"{value:f}")
    if isinstance(value, datetime) and value.tzinfo is not None:
        raise HonuaInvalidFeatureError(
            "Native gRPC edits cannot write a timestamp with an offset yet. "
            "Use GeoServices HTTP or omit the field."
        )
    for kind, case in _SCALAR_CASES:
        if isinstance(value, kind):
            attribute = common.AttributeValue()
            setattr(attribute, case, value)
            return attribute
    raise TypeError(f"Unsupported native edit attribute type: {type(value).__name__}")


def _geojson_point(coords: Sequence[Any]) -> dict[str, Any]:
    if len(coords) < 2:  # noqa: PLR2004
        raise ValueError("GeoJSON Point requires at least [x, y] coordinates")
    point: dict[str, Any] = {"x": coords[0], "y": coords[1]}
    if len(coords) >= 3 and coords[2] is not None:  # noqa: PLR2004
        point["z"] = coords[2]
    return point


def _geojson_to_geoservices(mapping: Mapping[str, Any]) -> dict[str, Any]:
    geom_type = mapping.get("type")
    coords = mapping.get("coordinates")
    if not isinstance(geom_type, str) or not isinstance(coords, Sequence) or isinstance(coords, (str, bytes)):
        raise ValueError("Unsupported native edit geometry shape")
    if geom_type == "Point":
        return _geojson_point(coords)
    if geom_type == "MultiPoint":
        return {"points": [list(pt) for pt in coords]}
    if geom_type == "LineString":
        return {"paths": [[list(pt) for pt in coords]]}
    if geom_type == "MultiLineString":
        return {"paths": [[list(pt) for pt in line] for line in coords]}
    if geom_type == "Polygon":
        if len(coords) > 1:
            raise ValueError("native edit geometry supports only single-ring polygons")
        return {"rings": [[list(pt) for pt in ring] for ring in coords]}
    if geom_type == "MultiPolygon":
        raise ValueError("native edit geometry supports only single-ring polygons")
    raise ValueError("Unsupported native edit geometry shape")


def _normalize_edit_geometry(raw_geometry: Any) -> dict[str, Any]:
    geo_iface = getattr(raw_geometry, "__geo_interface__", None)
    mapping = geo_iface if isinstance(geo_iface, Mapping) else raw_geometry
    if not isinstance(mapping, Mapping):
        raise ValueError("Unsupported native edit geometry shape")
    if "spatialReference" in mapping:
        raise ValueError("native edit geometry must use layer coordinates without spatialReference")
    if "type" in mapping and "coordinates" in mapping:
        return _geojson_to_geoservices(mapping)
    if len(mapping.get("rings", [])) > 1:
        raise ValueError("native edit geometry supports only single-ring polygons")
    return dict(mapping)


def _feature(feature: Feature) -> spatial.Feature:
    from ._generated.geospatial.v1 import spatial_types_pb2 as spatial  # noqa: PLC0415 -- optional protobuf dependency

    result = spatial.Feature(id=feature.id)
    for key, value in feature.attributes.items():
        result.attributes[key].CopyFrom(_attribute(value))
    if feature.geometry is not None:
        normalized = _normalize_edit_geometry(feature.geometry)
        geometry, _ = _to_proto_geometry(normalized)
        if geometry.WhichOneof("shape") is None:
            raise ValueError("Unsupported native edit geometry shape")
        result.geometry.CopyFrom(geometry)
    return result


def to_proto_edits(request: ApplyEditsRequest) -> pb2.ApplyEditsRequest:
    from ._generated.geospatial.v1 import feature_service_pb2 as pb2  # noqa: PLC0415 -- optional protobuf dependency

    return pb2.ApplyEditsRequest(
        service_id=request.service_id, layer_id=request.layer_id,
        adds=[_feature(feature) for feature in request.adds],
        updates=[_feature(feature) for feature in request.updates], deletes=request.deletes,
        rollback_on_failure=request.rollback_on_failure, force_write=request.force_write,
        idempotency_key=request.idempotency_key,
    )


def _error(error: execution.ErrorDetail) -> EditError:
    return EditError(
        code=error.code, message=error.message, details=dict(error.details), category=error.category,
        phase=error.phase, node_id=error.node_id, retryability=error.retryability,
        suggested_action=error.suggested_action, severity=error.severity, remedy=error.remedy,
    )


def _result(result: pb2.EditResult) -> EditResult:
    return EditResult(
        object_id=result.object_id, success=result.success,
        error=_error(result.error) if result.HasField("error") else None,
    )


def from_proto_edits(response: pb2.ApplyEditsResponse) -> ApplyEditsResponse:
    return ApplyEditsResponse(
        add_results=tuple(_result(result) for result in response.add_results),
        update_results=tuple(_result(result) for result in response.update_results),
        delete_results=tuple(_result(result) for result in response.delete_results),
        error=_error(response.error) if response.HasField("error") else None,
    )
