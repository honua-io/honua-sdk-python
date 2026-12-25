"""Typed input, selection, CRS, artifact, and destination handles for geoprocessing."""

from __future__ import annotations

import base64
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from ._bbox import format_coordinate, parse_bbox
from ._feature_crs import (
    SPATIAL_REFERENCE_KEY,
    WGS84_SRID,
    as_feature_collection,
    collection_in_data_uri,
    is_unlabelled,
    with_srid,
)
from ._masked_printing import print_without_credentials
from .errors import HonuaError, HonuaInvalidArgumentError

JsonObject = dict[str, Any]
LayerReferenceKind = Literal["inlineGeoJson", "catalogLayer", "artifactRef"]
LoadMode = Literal["append", "replace", "upsert"]

FEATURE_STREAM_PREFIX = "honua-feature-stream:"

#: The one process that takes the coordinate system of a stored artifact as an input of its own.
_SOURCE_CRS_PROCESS_ID = "analytics.buffer-aggregate-managed"

_FLAT_BBOX_SIZE = 4
_EPSG_CODE_RE = re.compile(r"^EPSG:(\d+)$", re.IGNORECASE)


def _is_strict_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _validate_positive_srid(value: int, label: str) -> int:
    if _is_strict_int(value) and value > 0:
        return value
    raise ValueError(f"{label} must be a positive integer SRID; got {value!r}.")


def is_feature_stream_uri(uri: str) -> bool:
    """Return whether *uri* is a server-side spilled feature stream reference."""
    return uri.startswith(FEATURE_STREAM_PREFIX)


def encode_geojson_data_uri(feature_collection: Mapping[str, Any]) -> str:
    """Encode a GeoJSON FeatureCollection, with the coordinate system it names, as a base64 ``data:`` URI."""
    if feature_collection.get("type") != "FeatureCollection" or not isinstance(
        feature_collection.get("features"), list
    ):
        raise ValueError("Expected a GeoJSON FeatureCollection mapping with a features list.")
    raw = json.dumps(with_srid(feature_collection), separators=(",", ":")).encode("utf-8")
    return f"data:application/geo+json;base64,{base64.b64encode(raw).decode('ascii')}"


def labelled_data_uri(uri: str) -> str:
    """Repeat the coordinate system that the collection in a ``data:`` URI names in the member the server reads."""
    collection = collection_in_data_uri(uri)
    if collection is None or SPATIAL_REFERENCE_KEY in collection or is_unlabelled(collection):
        return uri
    return encode_geojson_data_uri(collection)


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


def _format_envelope(bbox: Sequence[float] | str) -> str:
    """Write the ground extent of *bbox* the way the server reads an envelope."""
    coordinates = parse_bbox(bbox)
    corners = coordinates if len(coordinates) == _FLAT_BBOX_SIZE else (*coordinates[:2], *coordinates[3:5])
    return ",".join(format_coordinate(value) for value in corners)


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
                    raise ValueError(f"srid {self.srid} conflicts with authority_code {self.authority_code!r}.")
                object.__setattr__(self, "srid", parsed)
                object.__setattr__(self, "authority_code", f"EPSG:{parsed}")
        elif self.srid is not None:
            object.__setattr__(self, "authority_code", f"EPSG:{self.srid}")

    @classmethod
    def from_epsg(cls, code: int) -> "CrsReference":
        """Build a CRS reference from a positive EPSG integer code."""
        validated = _validate_positive_srid(code, "code")
        return cls(srid=validated, authority_code=f"EPSG:{validated}")

    @classmethod
    def from_code(cls, code: str) -> "CrsReference":
        """Build a CRS reference from an authority code such as ``EPSG:3857``."""
        if not code.strip():
            raise ValueError("CRS code must not be blank.")
        return cls(authority_code=code.strip())

    @property
    def code(self) -> str:
        """Canonical CRS string representation (e.g. ``EPSG:3857``)."""
        return self.authority_code.strip() if self.authority_code is not None else f"EPSG:{self.srid}"

    def to_srid_str(self) -> str:
        """Return the integer SRID as a string for ``toSrid`` / ``targetSrid`` inputs."""
        if self.srid is None:
            raise ValueError(f"CRS {self.code!r} does not declare an integer SRID.")
        return str(self.srid)


@dataclass(frozen=True)
class LayerSelection:
    """Typed attribute, identifier, spatial, and temporal selection for catalog layers.

    ``bbox`` selects by its ground extent and is in longitude and latitude unless ``in_sr`` names another
    coordinate system. A ``geometry`` needs ``in_sr`` or its own ``spatialReference``.
    """

    where: str | None = None
    object_ids: Sequence[int] | str | None = None
    bbox: Sequence[float] | str | None = None
    geometry: Mapping[str, Any] | str | None = None
    geometry_type: str | None = None
    in_sr: int | str | CrsReference | None = None
    spatial_rel: str | None = None
    time: str | None = None
    time_relation: str | None = None

    def __init__(  # noqa: PLR0913, PLR0917 -- mirrors dataclass fields while rejecting removed out_fields clearly
        self,
        where: str | None = None,
        object_ids: Sequence[int] | str | None = None,
        bbox: Sequence[float] | str | None = None,
        geometry: Mapping[str, Any] | str | None = None,
        geometry_type: str | None = None,
        in_sr: int | str | CrsReference | None = None,
        spatial_rel: str | None = None,
        time: str | None = None,
        time_relation: str | None = None,
        **unexpected: Any,
    ) -> None:
        if "out_fields" in unexpected:
            raise HonuaInvalidArgumentError(
                "LayerSelection does not accept out_fields because the server process does not take it. "
                "Read specific fields with layer.query(out_fields=...) or filter the returned features."
            )
        if unexpected:
            first = next(iter(unexpected))
            raise TypeError(f"LayerSelection.__init__() got an unexpected keyword argument {first!r}")
        object.__setattr__(self, "where", where)
        object.__setattr__(self, "object_ids", object_ids)
        object.__setattr__(self, "bbox", bbox)
        object.__setattr__(self, "geometry", geometry)
        object.__setattr__(self, "geometry_type", geometry_type)
        object.__setattr__(self, "in_sr", in_sr)
        object.__setattr__(self, "spatial_rel", spatial_rel)
        object.__setattr__(self, "time", time)
        object.__setattr__(self, "time_relation", time_relation)
        self.__post_init__()

    def __post_init__(self) -> None:
        if self.bbox is not None and self.geometry is not None:
            raise ValueError("Supply either bbox or geometry in LayerSelection, not both.")
        if self.bbox is None and self.geometry is None and (self.in_sr is not None or self.spatial_rel):
            raise ValueError("in_sr and spatial_rel apply only with a bbox or a geometry in LayerSelection.")
        if self.geometry_type and self.geometry is None:
            raise ValueError("geometry_type applies only with a geometry in LayerSelection.")
        if self.time_relation and not self.time:
            raise ValueError("time_relation applies only with a time in LayerSelection.")
        if self.object_ids is not None:
            _format_object_ids(self.object_ids)
        if self.bbox is not None:
            parse_bbox(self.bbox)

    def to_inputs(self) -> JsonObject:
        """Project configured selection filters onto canonical server process input keys."""
        inputs: JsonObject = {}
        if self.where:
            inputs["where"] = self.where
        if self.object_ids is not None:
            inputs["objectIds"] = _format_object_ids(self.object_ids)
        if self.time:
            inputs["time"] = self.time
            if self.time_relation:
                inputs["timeRelation"] = self.time_relation
        inputs.update(self._spatial_inputs())
        return inputs

    def _spatial_inputs(self) -> JsonObject:
        srid = self.in_sr.to_srid_str() if isinstance(self.in_sr, CrsReference) else self.in_sr
        geometry_type = self.geometry_type
        if self.bbox is not None:
            geometry, geometry_type = _format_envelope(self.bbox), "esriGeometryEnvelope"
            srid = WGS84_SRID if srid is None else srid
        elif self.geometry is not None:
            if srid is None and "spatialReference" not in self.geometry:
                raise ValueError("geometry needs in_sr, or a spatialReference of its own.")
            is_text = isinstance(self.geometry, str)
            geometry = str(self.geometry) if is_text else json.dumps(self.geometry, separators=(",", ":"))
        else:
            return {}
        named = {"geometry": geometry, "geometryType": geometry_type, "inSR": srid, "spatialRel": self.spatial_rel}
        return {name: str(value) for name, value in named.items() if value not in (None, "")}


@print_without_credentials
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
        """Return the artifact URI accepted by downstream processes."""
        return labelled_data_uri(self.uri)


def plain_number_refusal(value: object) -> str:
    """Why *value* is not accepted as a catalog layer."""
    return (
        f"A catalog layer is named by its storage ID, but got {value!r}, which may as well be the number of a layer in "
        "its service. Pass StorageLayerId(...) with the storage_layer_id that the admin client lists."
    )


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
        collection = as_feature_collection(value)
        if collection is not None:
            return _build_artifact(
                encode_geojson_data_uri(collection),
                {**member, "kind": member.get("kind") if isinstance(member.get("kind"), str) else "FeatureLayer"},
                "application/geo+json",
            )
        if "href" in value or "value" in value:
            return _artifact_from_member(value)
    raise HonuaError("Geoprocessing output member has neither an href nor an encodable feature value.")


@dataclass(frozen=True)
class StorageLayerId:
    """The number under which the server stores a layer, which a process needs to read a catalog layer.

    It is not the number of the layer in its service, the last part of ``.../FeatureServer/0``: every service counts
    its layers from zero, while no two layers of a server share a storage ID. The admin client lists it as
    ``storage_layer_id``, and it is the ID of the layer's OGC API Features collection.
    """

    value: int

    def __post_init__(self) -> None:
        if not _is_strict_int(self.value) or self.value < 0:
            raise ValueError(f"A storage layer ID is a non-negative integer; got {self.value!r}.")

    def __str__(self) -> str:
        return str(self.value)


@dataclass(frozen=True)
class LayerReference:
    """A reference to the input feature collection a vector GP process runs on.

    ``crs`` says which coordinate system inline or stored features are in. ``output_crs`` asks for the results of a
    catalog layer in another coordinate system; only a chain can honour it.
    """

    kind: LayerReferenceKind
    inline_geojson: Mapping[str, Any] | None = None
    storage_layer_id: StorageLayerId | None = None
    selection: LayerSelection | None = None
    crs: CrsReference | None = None
    output_crs: CrsReference | None = None
    artifact_ref: ArtifactReference | None = None
    input_key: str = "input"

    def __post_init__(self) -> None:
        if self.kind == "catalogLayer" and not isinstance(self.storage_layer_id, StorageLayerId):
            raise TypeError(plain_number_refusal(self.storage_layer_id))
        if self.kind == "catalogLayer" and self.crs is not None:
            raise ValueError("The server knows the coordinate system of a catalog layer; crs applies to other inputs.")
        if self.kind != "catalogLayer" and (self.selection is not None or self.output_crs is not None):
            raise ValueError("selection and output_crs apply only to a catalog layer.")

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
    def from_catalog_layer(
        cls,
        storage_layer_id: StorageLayerId,
        *,
        selection: LayerSelection | None = None,
        output_crs: CrsReference | None = None,
    ) -> "LayerReference":
        """Build a reference to the layer that the server stores as *storage_layer_id*, with optional filters and CRS.

        The number of the layer in its service is another number; see :class:`StorageLayerId`.
        """
        return cls(
            kind="catalogLayer", storage_layer_id=storage_layer_id, selection=selection, output_crs=output_crs
        )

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

    def to_inputs(self) -> JsonObject:
        """Project this reference onto canonical OGC Processes ``inputs`` keys."""
        if self.kind == "catalogLayer":
            return self._catalog_inputs()
        return {self.input_key: self.to_input_uri()}

    def _catalog_inputs(self) -> JsonObject:
        if self.output_crs is not None:
            raise ValueError(
                f"A single process returns a catalog layer's features in the layer's own coordinate system, not in "
                f"{self.output_crs.code}. Run it as gp.chain(layer), which reprojects its results."
            )
        selected = self.selection.to_inputs() if self.selection is not None else {}
        return {"layerId": str(self.storage_layer_id), **selected}

    def to_input_uri(self, *, process_id: str | None = None) -> str:
        """Encode an ``inlineGeoJson`` or ``artifactRef`` handle as a data/artifact URI."""
        srid = int(self.crs.to_srid_str()) if self.crs is not None else None
        if self.kind == "inlineGeoJson":
            if self.inline_geojson is None:
                raise ValueError("inlineGeoJson layer reference requires a feature collection.")
            return encode_geojson_data_uri(with_srid(self.inline_geojson, srid))
        if self.kind == "artifactRef":
            if self.artifact_ref is None:
                raise ValueError("artifactRef layer reference requires an ArtifactReference.")
            return self.artifact_ref.to_input_value() if srid is None else self._labelled_artifact(srid)
        target = process_id or "managed/overlay geoprocessing"
        raise ValueError(
            f"{target} requires an inlineGeoJson or artifactRef input "
            f"(the server accepts only an 'input' data/artifact URI); got {self.kind!r}."
        )

    def _labelled_artifact(self, srid: int) -> str:
        uri = self.artifact_ref.to_input_value() if self.artifact_ref is not None else ""
        collection = collection_in_data_uri(uri)
        if collection is None:
            raise ValueError(
                "The server keeps the coordinate system of a stored artifact with it; leave crs out of this reference."
            )
        return encode_geojson_data_uri(with_srid(collection, srid))

    def to_managed_inputs(self, *, process_id: str | None = None) -> JsonObject:
        """Project an ``inlineGeoJson`` or ``artifactRef`` handle onto ``input``-URI wire inputs."""
        artifact = self.artifact_ref
        is_stored = artifact is not None and not artifact.is_data_uri
        if self.crs is not None and artifact is not None and is_stored and process_id == _SOURCE_CRS_PROCESS_ID:
            return {"input": artifact.to_input_value(), "sourceCrs": self.crs.code}
        return {"input": self.to_input_uri(process_id=process_id)}
