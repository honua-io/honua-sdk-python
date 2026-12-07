"""Result-document selectors, raster references, and sink destination helpers for GP."""

from __future__ import annotations

import base64
import binascii
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal, TypeGuard
from urllib.parse import unquote

from ._geoprocessing_lifecycle import (
    CommittedSinkReceipt,
    decode_json_payload,
    is_committed_sink_payload,
)
from ._geoprocessing_models import (
    ArtifactReference,
    JsonObject,
    LayerReference,
    LoadMode,
    _validate_positive_srid,
    encode_geojson_data_uri,
)
from .errors import HonuaError

RasterReferenceKind = Literal["source", "layerId", "rasterId"]

_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_VALID_LOAD_MODES = frozenset({"append", "replace", "upsert"})


def _validate_identifier(value: str, label: str) -> str:
    if not isinstance(value, str) or not _IDENTIFIER_RE.match(value):
        raise ValueError(f"{label} must match ^[A-Za-z_][A-Za-z0-9_]*$; got {value!r}.")
    return value


@dataclass(frozen=True)
class LayerDestination:
    """Typed governed destination handle for ``sink.honua-layer`` persistence."""

    layer: str
    target_srid: int
    load_mode: LoadMode = "append"
    key_fields: tuple[str, ...] = ()
    schema: str = "public"
    geometry_column: str = "geom"
    batch_id: str | None = None

    def __post_init__(self) -> None:
        _validate_identifier(self.layer, "layer")
        _validate_positive_srid(self.target_srid, "target_srid")
        _validate_identifier(self.schema, "schema")
        _validate_identifier(self.geometry_column, "geometry_column")
        if self.load_mode not in _VALID_LOAD_MODES:
            raise ValueError(
                f"load_mode must be one of {sorted(_VALID_LOAD_MODES)!r}; got {self.load_mode!r}."
            )
        if self.load_mode == "upsert" and not self.key_fields:
            raise ValueError("load_mode 'upsert' requires at least one key_fields entry.")
        for key_field in self.key_fields:
            if not key_field or not key_field.strip():
                raise ValueError("key_fields entries must be non-empty strings.")

    def to_inputs(self) -> JsonObject:
        """Project this destination onto ``sink.honua-layer`` process inputs."""
        inputs: JsonObject = {
            "layer": self.layer,
            "targetSrid": str(self.target_srid),
            "loadMode": self.load_mode,
            "schema": self.schema,
            "geometryColumn": self.geometry_column,
        }
        if self.key_fields:
            inputs["keyFields"] = ",".join(self.key_fields)
        if self.batch_id:
            inputs["batchId"] = self.batch_id
        return inputs


def build_sink_inputs(
    source: LayerReference | ArtifactReference,
    destination: LayerDestination,
) -> JsonObject:
    """Build ``sink.honua-layer`` inputs from a source handle and destination."""
    if isinstance(source, ArtifactReference):
        input_uri = source.to_input_value()
    elif source.kind == "artifactRef" and source.artifact_ref is not None:
        input_uri = source.artifact_ref.to_input_value()
    elif source.kind == "inlineGeoJson" and source.inline_geojson is not None:
        input_uri = encode_geojson_data_uri(source.inline_geojson)
    else:
        raise ValueError(
            "sink.honua-layer requires an inlineGeoJson, artifactRef, or ArtifactReference source."
        )
    return {"input": input_uri, **destination.to_inputs()}


@dataclass(frozen=True)
class RasterReference:
    """A reference to the raster a raster/surface GP process runs on."""

    kind: RasterReferenceKind
    source_base64: str | None = None
    layer_id: str | None = None
    raster_id: str | None = None

    def __post_init__(self) -> None:
        populated = [
            name
            for name, value in (
                ("source_base64", self.source_base64),
                ("layer_id", self.layer_id),
                ("raster_id", self.raster_id),
            )
            if value is not None
        ]
        if len(populated) != 1:
            raise ValueError(
                "RasterReference requires exactly one of source_base64/layer_id/raster_id "
                f"to be populated; got {populated!r}. Use the classmethod constructors."
            )

    @classmethod
    def from_geotiff_bytes(cls, data: bytes) -> "RasterReference":
        """Build a reference from inline GeoTIFF ``data`` (base64-encoded ``source``)."""
        if not isinstance(data, (bytes, bytearray)):
            raise TypeError("from_geotiff_bytes expects GeoTIFF bytes.")
        return cls(kind="source", source_base64=base64.b64encode(bytes(data)).decode("ascii"))

    @classmethod
    def from_layer_id(cls, layer_id: str) -> "RasterReference":
        """Build a reference to a catalog raster layer id (emitted as ``layerId``)."""
        return cls(kind="layerId", layer_id=str(layer_id))

    @classmethod
    def from_raster_id(cls, raster_id: str) -> "RasterReference":
        """Build a reference to a registered raster id (emitted as ``rasterId``)."""
        return cls(kind="rasterId", raster_id=str(raster_id))

    def to_inputs(self) -> JsonObject:
        """Project this reference onto its single OGC Processes ``inputs`` key."""
        if self.kind == "source":
            if not self.source_base64:
                raise ValueError("source raster reference requires base64-encoded GeoTIFF bytes.")
            return {"source": self.source_base64}
        if self.kind == "layerId":
            if not self.layer_id:
                raise ValueError("layerId raster reference requires a catalog raster layer id.")
            return {"layerId": self.layer_id}
        if self.kind == "rasterId":
            if not self.raster_id:
                raise ValueError("rasterId raster reference requires a registered raster id.")
            return {"rasterId": self.raster_id}
        raise ValueError(f"Unknown raster reference kind: {self.kind!r}")  # pragma: no cover


def _data_uri_bytes(uri: str) -> bytes | None:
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


def _output_json_bytes(member: Mapping[str, Any]) -> bytes | None:
    """Return the JSON payload bytes carried inline by an output ``member``."""
    value = member.get("value")
    if isinstance(value, str):
        decoded = _data_uri_bytes(value)
        if decoded is not None:
            return decoded
        return value.encode("utf-8") if value.strip()[:1] in ("{", "[") else None
    href = member.get("href")
    if isinstance(href, str) and href:
        return _data_uri_bytes(href)
    return None


def _looks_output_member(value: Any) -> bool:
    return isinstance(value, Mapping) and "kind" in value


def _output_members(results: Mapping[str, Any]) -> tuple[Mapping[str, Any], ...]:
    members: list[Mapping[str, Any]] = []
    if _looks_output_member(results):
        members.append(results)
    for member in results.values():
        if isinstance(member, Mapping):
            if _looks_output_member(member):
                members.append(member)
            wrapped = member.get("value")
            if isinstance(wrapped, Mapping) and _looks_output_member(wrapped):
                members.append(wrapped)
    return tuple(members)


def _primary_output_member(results: Mapping[str, Any]) -> Mapping[str, Any] | None:
    members = _output_members(results)
    return members[0] if members else None


def _sniff_output_member(results: Mapping[str, Any]) -> Mapping[str, Any] | None:
    if "value" in results or "href" in results:
        return results
    for member in results.values():
        if isinstance(member, Mapping) and ("value" in member or "href" in member):
            return member
    return None


def results_kind(results: Mapping[str, Any]) -> str | None:
    """Return the ``kind`` of a results document's primary output, if declared."""
    member = _primary_output_member(results)
    if member is None:
        return None
    kind = member.get("kind")
    return kind if isinstance(kind, str) else None


def _is_feature_collection(value: Any) -> TypeGuard[Mapping[str, Any]]:
    return (
        isinstance(value, Mapping)
        and value.get("type") == "FeatureCollection"
        and isinstance(value.get("features"), list)
    )


def _is_single_feature(value: Any) -> TypeGuard[Mapping[str, Any]]:
    return isinstance(value, Mapping) and value.get("type") == "Feature" and "geometry" in value


def _as_feature_collection(value: Any) -> JsonObject | None:
    if _is_feature_collection(value):
        return dict(value)
    if not _is_single_feature(value):
        return None
    collection = {key: value[key] for key in ("crs", "coordRefSys", "honua:spatialReference") if key in value}
    return {**collection, "type": "FeatureCollection", "features": [dict(value)]}


def _feature_collection_from_results(results: Mapping[str, Any]) -> JsonObject | None:
    """Select the FeatureCollection output from an OGC Processes results document."""
    if _is_feature_collection(results):
        return dict(results)
    for member in results.values():
        if _is_feature_collection(member):
            return dict(member)
        if isinstance(member, Mapping):
            wrapped = member.get("value")
            if _is_feature_collection(wrapped):
                return dict(wrapped)
    return None


def _has_legacy_feature_collection(results: Mapping[str, Any]) -> bool:
    return (
        _is_feature_collection(_decode_inline_output(_primary_output_member(results)))
        or _feature_collection_from_results(results) is not None
    )


def _feature_collection_from_output(results: Mapping[str, Any]) -> JsonObject | None:
    """Best-effort, pure attempt to find a FeatureCollection in a results document."""
    typed_member = _primary_output_member(results)
    try:
        parsed = _decode_inline_output(typed_member)
        if _is_feature_collection(parsed):
            return dict(parsed)
        if typed_member is not None and _is_feature_collection(value := typed_member.get("value")):
            return dict(value)
        collection = _feature_collection_from_results(results)
        if collection is not None:
            return collection
        if typed_member is None:
            parsed = _decode_inline_output(_sniff_output_member(results))
    except HonuaError:
        if _fetchable_output_href(results) is None:
            raise
        return None
    return _feature_from_named_outputs(results, parsed)


def _feature_from_named_outputs(results: Mapping[str, Any], primary: Any) -> JsonObject | None:
    primary_member = _primary_output_member(results) or _sniff_output_member(results) or results
    if _fetchable_output_href(results) is not None:
        return None
    single_feature = (
        _as_feature_collection(primary)
        or _as_feature_collection(primary_member)
        or _as_feature_collection(primary_member.get("value"))
    )
    seen: set[int] = set()
    for member in (results, *results.values(), *_output_members(results)):
        if not isinstance(member, Mapping) or id(member) in seen:
            continue
        seen.add(id(member))
        try:
            payload = _decode_inline_output(member)
        except HonuaError:
            payload = None
        if _is_feature_collection(payload):
            return dict(payload)
        value = member.get("value")
        if _is_feature_collection(value):
            return dict(value)
        if single_feature is None:
            single_feature = (
                _as_feature_collection(member)
                or _as_feature_collection(value)
                or _as_feature_collection(payload)
            )
    return single_feature


def _decode_inline_output(member: Mapping[str, Any] | None) -> Any:
    if member is None:
        return None
    data = _output_json_bytes(member)
    if data is not None:
        return decode_json_payload(data, "output")
    if not isinstance(member.get("kind"), str):
        return None
    value = member.get("value")
    content_type = member.get("mediaType")
    if isinstance(value, str) and isinstance(content_type, str):
        media_type = content_type.split(";", maxsplit=1)[0].strip().lower()
        if media_type in {"application/json", "application/geo+json"}:
            return decode_json_payload(value.encode("utf-8"), "output")
    return None


def _inline_committed_sink_receipt(results: Mapping[str, Any]) -> CommittedSinkReceipt | None:
    """Return a :class:`CommittedSinkReceipt` when *results* carries one inline."""
    member = _primary_output_member(results) or _sniff_output_member(results) or results
    try:
        parsed = _decode_inline_output(member)
    except HonuaError:
        if _fetchable_output_href(results) is None:
            raise
        return None
    if is_committed_sink_payload(parsed):
        return CommittedSinkReceipt.from_payload(parsed)
    value = member.get("value")
    if is_committed_sink_payload(value):
        return CommittedSinkReceipt.from_payload(value)
    if is_committed_sink_payload(results):
        return CommittedSinkReceipt.from_payload(results)
    return None


def _fetchable_output_href(results: Mapping[str, Any]) -> str | None:
    """Return a non-data-URI ``href`` from the primary or sniffed output member."""
    member = _primary_output_member(results) or _sniff_output_member(results)
    href = member.get("href") if member is not None else None
    if isinstance(href, str) and href and not href.startswith("data:"):
        return href
    return None


def _missing_feature_collection_error(results: Mapping[str, Any]) -> HonuaError:
    return HonuaError(
        "Geoprocessing results document does not contain a FeatureCollection output; "
        f"got output keys {sorted(results)!r}."
    )


def _decode_fetched_feature_layer(raw: bytes, results: Mapping[str, Any]) -> CommittedSinkReceipt | JsonObject:
    """Decode a fetched ``FeatureLayer`` artifact as a sink receipt or FeatureCollection."""
    parsed = decode_json_payload(raw, "feature layer output")
    if is_committed_sink_payload(parsed):
        return CommittedSinkReceipt.from_payload(parsed)
    collection = _as_feature_collection(parsed)
    if collection is not None:
        return collection
    raise _missing_feature_collection_error(results)
