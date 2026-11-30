"""Typed input, selection, CRS, artifact, and destination handles for geoprocessing."""

from __future__ import annotations

import base64
import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from .errors import HonuaError

JsonObject = dict[str, Any]
LayerReferenceKind = Literal["inlineGeoJson", "queryResult", "catalogLayer", "artifactRef"]
LoadMode = Literal["append", "replace", "upsert"]

FEATURE_STREAM_PREFIX = "honua-feature-stream:"

_EPSG_CODE_RE = re.compile(r"^EPSG:(\d+)$", re.IGNORECASE)


def _is_strict_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _validate_positive_srid(value: int, label: str) -> int:
    if not _is_strict_int(value) or value <= 0:
        raise ValueError(f"{label} must be a positive integer SRID; got {value!r}.")
    return value


def is_feature_stream_uri(uri: str) -> bool:
    """Return whether *uri* is a server-side spilled feature stream reference."""
    return uri.startswith(FEATURE_STREAM_PREFIX)


def encode_geojson_data_uri(feature_collection: Mapping[str, Any]) -> str:
    """Encode a GeoJSON FeatureCollection as a base64 ``data:`` URI."""
    if feature_collection.get("type") != "FeatureCollection" or not isinstance(
        feature_collection.get("features"), list
    ):
        raise ValueError("Expected a GeoJSON FeatureCollection mapping with a features list.")
    raw = json.dumps(feature_collection, separators=(",", ":")).encode("utf-8")
    return f"data:application/geo+json;base64,{base64.b64encode(raw).decode('ascii')}"


def _format_object_ids(value: Sequence[int] | str) -> str:
    if isinstance(value, str):
        tokens = [token.strip() for token in value.split(",") if token.strip()]
        if not tokens:
            raise ValueError("object_ids must contain at least one integer id.")
        for token in tokens:
            if not token.lstrip("-").isdigit():
                raise ValueError(f"object_ids entry {token!r} is not an integer.")
        return ",".join(tokens)
    ids = list(value)
    if not ids:
        raise ValueError("object_ids must contain at least one integer id.")
    for item in ids:
        if not _is_strict_int(item):
            raise ValueError(f"object_ids entries must be integers; got {item!r}.")
    return ",".join(str(item) for item in ids)


def _format_bbox(value: Sequence[float] | str) -> str:
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            raise ValueError("bbox must not be empty.")
        return stripped
    coords = list(value)
    if len(coords) not in (4, 6):
        raise ValueError(f"bbox must have 4 or 6 coordinates; got {len(coords)}.")
    for coord in coords:
        if isinstance(coord, bool) or not isinstance(coord, (int, float)) or not math.isfinite(coord):
            raise ValueError(f"bbox coordinates must be finite numbers; got {coord!r}.")
    return ",".join(str(coord) for coord in coords)


def _format_out_fields(value: Sequence[str] | str) -> str:
    if isinstance(value, str):
        return value.strip()
    return ",".join(str(item).strip() for item in value if str(item).strip())


@dataclass(frozen=True)
class CrsReference:
    """Typed coordinate reference system handle for vector geoprocessing inputs."""

    srid: int | None = None
    authority_code: str | None = None

    def __post_init__(self) -> None:
        if self.srid is None and not (self.authority_code and self.authority_code.strip()):
            raise ValueError("CrsReference requires either srid or authority_code.")
        if self.srid is not None:
            _validate_positive_srid(self.srid, "srid")
        if self.authority_code is not None:
            stripped = self.authority_code.strip()
            if not stripped:
                raise ValueError("authority_code must not be blank.")
            match = _EPSG_CODE_RE.match(stripped)
            if match is not None:
                parsed = _validate_positive_srid(int(match.group(1)), "authority_code")
                if self.srid is not None and self.srid != parsed:
                    raise ValueError(
                        f"srid {self.srid} conflicts with authority_code {self.authority_code!r}."
                    )

    @classmethod
    def from_epsg(cls, code: int) -> "CrsReference":
        """Build a CRS reference from a positive EPSG integer code."""
        validated = _validate_positive_srid(code, "code")
        return cls(srid=validated, authority_code=f"EPSG:{validated}")

    @classmethod
    def from_code(cls, code: str) -> "CrsReference":
        """Build a CRS reference from an authority code such as ``EPSG:3857``."""
        stripped = code.strip()
        if not stripped:
            raise ValueError("CRS code must not be blank.")
        match = _EPSG_CODE_RE.match(stripped)
        if match is not None:
            srid = _validate_positive_srid(int(match.group(1)), "code")
            return cls(srid=srid, authority_code=f"EPSG:{srid}")
        return cls(srid=None, authority_code=stripped)

    @property
    def code(self) -> str:
        """Canonical CRS string representation (e.g. ``EPSG:3857``)."""
        return self.authority_code.strip() if self.authority_code is not None else f"EPSG:{self.srid}"

    def to_srid_str(self) -> str:
        """Return the integer SRID as a string for ``outSrid`` / ``targetSrid`` inputs."""
        if self.srid is None:
            raise ValueError(f"CRS {self.code!r} does not declare an integer SRID.")
        return str(self.srid)


@dataclass(frozen=True)
class LayerSelection:
    """Typed attribute, identifier, spatial, and temporal selection for catalog layers."""

    where: str | None = None
    object_ids: Sequence[int] | str | None = None
    bbox: Sequence[float] | str | None = None
    geometry: Mapping[str, Any] | str | None = None
    geometry_type: str | None = None
    in_sr: int | str | CrsReference | None = None
    spatial_rel: str | None = None
    time: str | None = None
    time_relation: str | None = None
    out_fields: Sequence[str] | str | None = None

    def __post_init__(self) -> None:
        if self.bbox is not None and self.geometry is not None:
            raise ValueError("Supply either bbox or geometry in LayerSelection, not both.")
        if self.object_ids is not None:
            _format_object_ids(self.object_ids)
        if self.bbox is not None:
            _format_bbox(self.bbox)

    def to_inputs(self) -> JsonObject:
        """Project configured selection filters onto canonical server process input keys."""
        inputs: JsonObject = {}
        self._apply_text_filters(inputs)
        self._apply_spatial_filters(inputs)
        if self.out_fields is not None:
            fields = _format_out_fields(self.out_fields)
            if fields:
                inputs["outFields"] = fields
        return inputs

    def _apply_text_filters(self, inputs: JsonObject) -> None:
        if self.where:
            inputs["where"] = self.where
        if self.object_ids is not None:
            inputs["objectIds"] = _format_object_ids(self.object_ids)
        if self.time:
            inputs["time"] = self.time
            if self.time_relation:
                inputs["timeRelation"] = self.time_relation

    def _apply_spatial_filters(self, inputs: JsonObject) -> None:
        if self.bbox is not None:
            inputs["bbox"] = _format_bbox(self.bbox)
        if self.geometry is None:
            return
        inputs["geometry"] = (
            self.geometry
            if isinstance(self.geometry, str)
            else json.dumps(self.geometry, separators=(",", ":"))
        )
        if self.geometry_type:
            inputs["geometryType"] = self.geometry_type
        if self.in_sr is not None:
            inputs["inSR"] = (
                self.in_sr.to_srid_str()
                if isinstance(self.in_sr, CrsReference)
                else str(self.in_sr)
            )
        if self.spatial_rel:
            inputs["spatialRel"] = self.spatial_rel


@dataclass(frozen=True)
class ArtifactReference:
    """Typed handle for an upstream geoprocessing artifact or result reference."""

    uri: str
    artifact_id: str | None = None
    kind: str | None = None
    media_type: str | None = None
    title: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.uri, str) or not self.uri.strip():
            raise ValueError("ArtifactReference requires a non-empty uri.")

    @property
    def is_data_uri(self) -> bool:
        """Whether the artifact payload is carried inline as a ``data:`` URI."""
        return self.uri.startswith("data:")

    @property
    def is_feature_stream(self) -> bool:
        """Whether the artifact points at a server-side spilled feature stream."""
        return is_feature_stream_uri(self.uri)

    @classmethod
    def from_results(cls, results: Mapping[str, Any], *, output_id: str | None = None) -> "ArtifactReference":
        """Extract an artifact reference from an OGC Processes ``/results`` document."""
        return _artifact_from_member(_select_result_member(results, output_id=output_id))

    def to_input_value(self) -> str:
        """Return the opaque artifact URI accepted by downstream processes."""
        return self.uri


def _select_result_member(results: Mapping[str, Any], *, output_id: str | None) -> Mapping[str, Any]:
    if output_id is not None:
        selected = results.get(output_id)
        if not isinstance(selected, Mapping):
            raise HonuaError(f"Output {output_id!r} was not found in geoprocessing results.")
        return selected
    if results.get("type") == "FeatureCollection" or "href" in results or "value" in results:
        return results
    for member in results.values():
        if isinstance(member, Mapping):
            return member
    raise HonuaError(f"Geoprocessing results document contains no usable output member; keys={sorted(results)!r}.")


def _build_artifact(uri: str, member: Mapping[str, Any], media_type: object) -> ArtifactReference:
    return ArtifactReference(
        uri=uri,
        artifact_id=str(member["id"]) if member.get("id") is not None else None,
        kind=str(member["kind"]) if isinstance(member.get("kind"), str) else None,
        media_type=str(media_type) if isinstance(media_type, str) else None,
        title=str(member["title"]) if isinstance(member.get("title"), str) else None,
    )


def _artifact_from_member(member: Mapping[str, Any]) -> ArtifactReference:
    href = member.get("href")
    media_type = member.get("type") or member.get("mediaType")
    if isinstance(href, str) and href.strip():
        return _build_artifact(href, member, media_type)
    if member.get("type") == "FeatureCollection":
        return ArtifactReference(
            uri=encode_geojson_data_uri(member), kind="FeatureLayer", media_type="application/geo+json"
        )
    return _artifact_from_inline_value(member, media_type)


def _artifact_from_inline_value(member: Mapping[str, Any], media_type: object) -> ArtifactReference:
    value = member.get("value")
    if isinstance(value, str) and (value.startswith("data:") or is_feature_stream_uri(value)):
        return _build_artifact(value, member, media_type)
    if isinstance(value, Mapping):
        if value.get("type") == "FeatureCollection":
            return _build_artifact(
                encode_geojson_data_uri(value),
                {**member, "kind": member.get("kind") if isinstance(member.get("kind"), str) else "FeatureLayer"},
                "application/geo+json",
            )
        if "href" in value or "value" in value:
            return _artifact_from_member(value)
    raise HonuaError("Geoprocessing output member has neither an href nor an encodable feature value.")


@dataclass(frozen=True)
class LayerReference:
    """A reference to the input feature collection a vector GP process runs on."""

    kind: LayerReferenceKind
    inline_geojson: Mapping[str, Any] | None = None
    query_result_id: str | None = None
    where: str | None = None
    layer_id: int | None = None
    selection: LayerSelection | None = None
    crs: CrsReference | None = None
    output_crs: CrsReference | None = None
    artifact_ref: ArtifactReference | None = None
    input_key: str = "input"

    @classmethod
    def from_geojson(
        cls,
        feature_collection: Mapping[str, Any],
        *,
        crs: CrsReference | None = None,
    ) -> "LayerReference":
        """Build a reference from an inline GeoJSON ``FeatureCollection``."""
        return cls(kind="inlineGeoJson", inline_geojson=feature_collection, crs=crs)

    @classmethod
    def from_query_result(cls, query_result_id: str, *, where: str | None = None) -> "LayerReference":
        """Build a reference to a materialized query-result id."""
        return cls(kind="queryResult", query_result_id=str(query_result_id), where=where)

    @classmethod
    def from_catalog_layer(
        cls,
        layer_id: int,
        *,
        selection: LayerSelection | None = None,
        output_crs: CrsReference | None = None,
    ) -> "LayerReference":
        """Build a reference to a catalog layer id with optional filters and output CRS."""
        if not _is_strict_int(layer_id) or layer_id < 0:
            raise ValueError(f"catalogLayer layer_id must be a non-negative integer; got {layer_id!r}.")
        return cls(kind="catalogLayer", layer_id=layer_id, selection=selection, output_crs=output_crs)

    @classmethod
    def from_artifact(
        cls,
        artifact: ArtifactReference | str,
        *,
        input_key: str = "input",
        crs: CrsReference | None = None,
    ) -> "LayerReference":
        """Build a reference from an upstream artifact URI or :class:`ArtifactReference`."""
        ref = artifact if isinstance(artifact, ArtifactReference) else ArtifactReference(uri=artifact)
        if not input_key or not input_key.strip():
            raise ValueError("input_key must be a non-empty string.")
        return cls(kind="artifactRef", artifact_ref=ref, input_key=input_key.strip(), crs=crs)

    @classmethod
    def from_result(
        cls,
        results: Mapping[str, Any],
        *,
        output_id: str | None = None,
        crs: CrsReference | None = None,
    ) -> "LayerReference":
        """Build a downstream layer input directly from an upstream ``/results`` document."""
        return cls.from_artifact(ArtifactReference.from_results(results, output_id=output_id), crs=crs)

    def _primary_inputs(self) -> JsonObject:
        if self.kind == "inlineGeoJson":
            if self.inline_geojson is None:
                raise ValueError("inlineGeoJson layer reference requires a feature collection.")
            return {"inputGeoJson": json.dumps(self.inline_geojson, separators=(",", ":"))}
        if self.kind == "queryResult":
            if not self.query_result_id:
                raise ValueError("queryResult layer reference requires a query-result id.")
            return {"queryResultId": self.query_result_id}
        if self.kind == "catalogLayer":
            if not _is_strict_int(self.layer_id) or self.layer_id is None or self.layer_id < 0:
                raise ValueError("catalogLayer layer reference requires a non-negative layer_id.")
            return {"layerId": str(self.layer_id)}
        if self.kind == "artifactRef":
            if self.artifact_ref is None:
                raise ValueError("artifactRef layer reference requires an ArtifactReference.")
            return {self.input_key: self.artifact_ref.to_input_value()}
        raise ValueError(f"Unknown layer reference kind: {self.kind!r}")  # pragma: no cover

    def to_inputs(self) -> JsonObject:
        """Project this reference onto canonical OGC Processes ``inputs`` keys."""
        inputs = self._primary_inputs()
        if self.selection is not None:
            inputs.update(self.selection.to_inputs())
        if self.where:
            inputs["where"] = self.where
        if self.crs is not None:
            inputs["sourceCrs"] = self.crs.code
        if self.output_crs is not None:
            inputs["outSrid"] = self.output_crs.to_srid_str()
        return inputs

    def to_input_uri(self, *, process_id: str | None = None) -> str:
        """Encode an ``inlineGeoJson`` or ``artifactRef`` handle as a data/artifact URI."""
        if self.kind == "inlineGeoJson":
            if self.inline_geojson is None:
                raise ValueError("inlineGeoJson layer reference requires a feature collection.")
            return encode_geojson_data_uri(self.inline_geojson)
        if self.kind == "artifactRef":
            if self.artifact_ref is None:
                raise ValueError("artifactRef layer reference requires an ArtifactReference.")
            return self.artifact_ref.to_input_value()
        target = process_id or "managed/overlay geoprocessing"
        raise ValueError(
            f"{target} requires an inlineGeoJson or artifactRef input "
            f"(honua-server only accepts an 'input' data/artifact URI); got {self.kind!r}."
        )

    def to_managed_inputs(self, *, process_id: str | None = None) -> JsonObject:
        """Project an ``inlineGeoJson`` or ``artifactRef`` handle onto ``input``-URI wire inputs."""
        inputs: JsonObject = {"input": self.to_input_uri(process_id=process_id)}
        if self.crs is not None:
            inputs["sourceCrs"] = self.crs.code
        return inputs
