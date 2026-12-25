"""Layer discovery, OGC style, and mutation request admin models."""

from __future__ import annotations

import json
from dataclasses import dataclass, field, fields
from types import EllipsisType
from typing import Any, Literal, TypeAlias

from honua_sdk._masked_printing import print_without_credentials

from ._base import _extract_fields, _model_list, _snake_keys, _to_camel
from ._catalog import MetadataResource


@dataclass(frozen=True, slots=True)
class ColumnInfo:
    name: str
    data_type: str
    is_nullable: bool
    is_primary_key: bool
    # The admin tables endpoint omits maxLength when the column has none.
    max_length: int | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ColumnInfo:
        d = _snake_keys(data)
        return cls(**_extract_fields(cls, d))


@dataclass(frozen=True, slots=True)
class TableInfo:
    schema: str
    table: str
    geometry_column: str | None = None
    geometry_type: str | None = None
    srid: int | None = None
    estimated_rows: int | None = None
    columns: list[ColumnInfo] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TableInfo:
        d = _snake_keys(data)
        raw_cols = d.get("columns") or []
        d["columns"] = [ColumnInfo.from_dict(c) for c in raw_cols]
        return cls(**_extract_fields(cls, d))


@dataclass(frozen=True, slots=True)
class TableDiscoveryResponse:
    tables: list[TableInfo]

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TableDiscoveryResponse:
        d = _snake_keys(data)
        raw_tables = d.get("tables") or []
        d["tables"] = [TableInfo.from_dict(t) for t in raw_tables]
        return cls(**_extract_fields(cls, d))


@dataclass(frozen=True, slots=True)
class PublishedLayerSummary:
    storage_layer_id: int
    layer_name: str
    schema: str
    table: str
    description: str | None
    geometry_type: str | None
    srid: int | None
    primary_key: str | None
    field_count: int
    enabled: bool
    service_name: str | None
    service_layer_index: int | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PublishedLayerSummary:
        d = _snake_keys(data)
        return cls(**_extract_fields(cls, d))


@print_without_credentials
@dataclass(frozen=True, slots=True)
class LayerStyleResponse:
    map_libre_style: dict[str, Any] | None
    drawing_info: dict[str, Any] | None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> LayerStyleResponse:
        d = _snake_keys(data)
        return cls(**_extract_fields(cls, d))


# OGC API - Styles (styleId-keyed; ADR-0048)

# Stylesheet encoding identifiers accepted by the styleId-keyed client. These
# map to the ``Accept`` media types the OGC API - Styles surface negotiates on
# (``GET /ogc/styles/{styleId}``). ``mapbox-style`` (MapLibre/Mapbox JSON) is
# canonical; ``sld-1.0`` / ``sld-1.1`` are derived on demand by the server.
StyleEncoding: "TypeAlias" = Literal["mapbox-style", "sld-1.0", "sld-1.1"]

STYLE_ENCODING_MEDIA_TYPES: dict[str, str] = {
    "mapbox-style": "application/vnd.mapbox.style+json",
    "sld-1.0": "application/vnd.ogc.sld+xml;version=1.0",
    "sld-1.1": "application/vnd.ogc.sld+xml;version=1.1",
}

DEFAULT_STYLE_ENCODING: "StyleEncoding" = "mapbox-style"


def style_encoding_media_type(encoding: "StyleEncoding") -> str:
    """Return the ``Accept`` media type for a stylesheet *encoding*.

    Raises:
        ValueError: ``encoding`` is not one of ``mapbox-style``,
            ``sld-1.0``, or ``sld-1.1``.
    """
    try:
        return STYLE_ENCODING_MEDIA_TYPES[encoding]
    except KeyError as exc:  # pragma: no cover - guarded by Literal typing
        valid = ", ".join(sorted(STYLE_ENCODING_MEDIA_TYPES))
        raise ValueError(f"Unsupported style encoding {encoding!r}; expected one of {valid}.") from exc


@print_without_credentials
@dataclass(frozen=True, slots=True)
class OgcStyleLink:
    """A single OGC link (``rel`` / ``type`` / ``href`` / ``title``)."""

    href: str
    rel: str | None = None
    type: str | None = None
    title: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> OgcStyleLink:
        d = _snake_keys(data)
        return cls(**_extract_fields(cls, d))


@print_without_credentials
@dataclass(frozen=True, slots=True)
class OgcStyleSummary:
    """An entry in the OGC API - Styles styles list, keyed by ``style_id``."""

    style_id: str
    title: str | None = None
    links: list[OgcStyleLink] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> OgcStyleSummary:
        d = _snake_keys(data)
        # The wire shape keys the identifier as ``id``; expose it as ``style_id``.
        if "id" in d and "style_id" not in d:
            d["style_id"] = d["id"]
        d["links"] = _model_list(OgcStyleLink, d.get("links", []))
        return cls(**_extract_fields(cls, d))


@print_without_credentials
@dataclass(frozen=True, slots=True)
class OgcStylesList:
    """Response for ``GET /ogc/styles``: the styles list plus optional default."""

    styles: list[OgcStyleSummary] = field(default_factory=list)
    default: str | None = None
    links: list[OgcStyleLink] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> OgcStylesList:
        d = _snake_keys(data)
        d["styles"] = _model_list(OgcStyleSummary, d.get("styles", []))
        d["links"] = _model_list(OgcStyleLink, d.get("links", []))
        return cls(**_extract_fields(cls, d))


@print_without_credentials
@dataclass(frozen=True, slots=True)
class OgcStyleMetadata:
    """Response for ``GET /ogc/styles/{styleId}/metadata``."""

    style_id: str
    title: str | None = None
    description: str | None = None
    keywords: list[str] = field(default_factory=list)
    license: str | None = None
    version: str | None = None
    links: list[OgcStyleLink] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> OgcStyleMetadata:
        d = _snake_keys(data)
        if "id" in d and "style_id" not in d:
            d["style_id"] = d["id"]
        if not isinstance(d.get("keywords"), list):
            d["keywords"] = []
        d["links"] = _model_list(OgcStyleLink, d.get("links", []))
        return cls(**_extract_fields(cls, d))


@dataclass(frozen=True, slots=True)
class OgcStylesheet:
    """A content-negotiated stylesheet returned by ``GET /ogc/styles/{styleId}``.

    ``encoding`` is the requested :data:`StyleEncoding`; ``media_type`` is the
    ``Content-Type`` the server returned. For ``mapbox-style`` the parsed
    MapLibre/Mapbox document is available via :meth:`as_json`; SLD encodings
    are returned as raw XML text in ``content``.
    """

    style_id: str
    encoding: "StyleEncoding"
    media_type: str
    content: str

    def as_json(self) -> dict[str, Any]:
        """Parse ``content`` as a JSON object (MapLibre/Mapbox stylesheet).

        Raises:
            ValueError: ``content`` is not a JSON object (e.g. an SLD payload).
        """
        parsed = json.loads(self.content)
        if not isinstance(parsed, dict):
            raise ValueError("Stylesheet content is not a JSON object.")
        return parsed


# Request models (mutable)


@dataclass
class CreateSecureConnectionRequest:
    name: str
    description: str | None = None
    host: str = ""
    port: int = 5432
    database_name: str = ""
    username: str = ""
    password: str | None = field(default=None, repr=False)
    secret_reference: str | None = None
    secret_type: str | None = None
    ssl_required: bool = False
    ssl_mode: str | None = None

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {}
        for f in fields(self):
            val = getattr(self, f.name)
            if val is not None:
                d[_to_camel(f.name)] = val
        return d


@dataclass
class UpdateSecureConnectionRequest:
    description: str | None = None
    host: str | None = None
    port: int | None = None
    database_name: str | None = None
    username: str | None = None
    password: str | None = field(default=None, repr=False)
    ssl_required: bool | None = None
    ssl_mode: str | None = None
    is_active: bool | None = None

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {}
        for f in fields(self):
            val = getattr(self, f.name)
            if val is not None:
                d[_to_camel(f.name)] = val
        return d


@dataclass
class PublishLayerRequest:
    schema: str = "public"
    table: str = ""
    layer_name: str | None = None
    description: str | None = None
    geometry_column: str | None = None
    geometry_type: str | None = None
    srid: int | None = None
    primary_key: str | None = None
    fields_list: list[str] | None = None
    service_name: str | None = None
    enabled: bool = True
    folder_id: str | EllipsisType | None = Ellipsis
    public_name: str | None = None
    exact_types: bool | None = None

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {}
        for f in fields(self):
            val = getattr(self, f.name)
            if f.name != "folder_id" and val is not None:
                key = f.name
                # Map fields_list back to "fields" in the API
                if key == "fields_list":
                    key = "fields"
                d[_to_camel(key)] = val
        if self.folder_id is not Ellipsis:
            d["folderId"] = self.folder_id  # None selects Root; omission keeps the server default.
        return d


@dataclass
class ManifestApplyRequest:
    resources: list[MetadataResource] = field(default_factory=list)
    dry_run: bool = False
    prune: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "resources": [r.to_dict() for r in self.resources],
            "dryRun": self.dry_run,
            "prune": self.prune,
        }


@print_without_credentials
@dataclass
class LayerStyleUpdateRequest:
    map_libre_style: dict[str, Any] | None = None
    drawing_info: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {}
        if self.map_libre_style is not None:
            d["mapLibreStyle"] = self.map_libre_style
        if self.drawing_info is not None:
            d["drawingInfo"] = self.drawing_info
        return d


# Migration toolkit artifact models


