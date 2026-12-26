"""Typed protocol response models with ``.raw`` dict escape hatches."""

from __future__ import annotations

import html
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from honua_sdk._masked_printing import print_without_credentials
from honua_sdk._responses import decode_model, required_rows
from honua_sdk.errors import HonuaError

from ._base import JsonObject

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .scenes import HonuaTilesetContent


def _opt_str(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _opt_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    return None


def _opt_float(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def _opt_bool(value: Any) -> bool | None:
    return value if isinstance(value, bool) else None


def _str_tuple(value: Any) -> tuple[str, ...]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        return ()
    return tuple(item for item in value if isinstance(item, str) and item)


def _parse_capabilities(value: Any) -> tuple[str, ...]:
    if isinstance(value, str):
        return tuple(part.strip() for part in value.split(",") if part.strip())
    return _str_tuple(value)


def _extract_srid(spatial_reference: Any) -> int | None:
    if not isinstance(spatial_reference, Mapping):
        return None
    for key in ("latestWkid", "wkid"):
        parsed = _opt_int(spatial_reference.get(key))
        if parsed is not None:
            return parsed
    return None


@print_without_credentials
@dataclass(frozen=True)
class ProcessSummary:
    """Typed summary of one OGC API Process from ``GET /ogc/processes/processes``."""

    id: str
    title: str | None = None
    description: str | None = None
    version: str | None = None
    job_control_options: tuple[str, ...] = ()
    output_transmission: tuple[str, ...] = ()
    raw: JsonObject = field(default_factory=dict)

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "ProcessSummary":
        process_id = _opt_str(payload.get("id"))
        if process_id is None:
            raise HonuaError("OGC process summary is missing a non-empty 'id'.")
        return cls(
            id=process_id,
            title=_opt_str(payload.get("title")),
            description=_opt_str(payload.get("description")),
            version=_opt_str(payload.get("version")),
            job_control_options=_str_tuple(payload.get("jobControlOptions")),
            output_transmission=_str_tuple(payload.get("outputTransmission")),
            raw=dict(payload),
        )


@print_without_credentials
@dataclass(frozen=True)
class ProcessDescription:
    """Typed description of one OGC API Process from ``GET /ogc/processes/processes/{id}``."""

    id: str
    title: str | None = None
    description: str | None = None
    version: str | None = None
    job_control_options: tuple[str, ...] = ()
    output_transmission: tuple[str, ...] = ()
    inputs: Mapping[str, Any] = field(default_factory=dict)
    outputs: Mapping[str, Any] = field(default_factory=dict)
    raw: JsonObject = field(default_factory=dict)

    @property
    def input_names(self) -> tuple[str, ...]:
        """Declared input parameter names for this process."""
        return tuple(self.inputs.keys())

    @property
    def output_names(self) -> tuple[str, ...]:
        """Declared output names for this process."""
        return tuple(self.outputs.keys())

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "ProcessDescription":
        summary = ProcessSummary.from_dict(payload)
        raw_inputs = payload.get("inputs")
        raw_outputs = payload.get("outputs")
        return cls(
            id=summary.id,
            title=summary.title,
            description=summary.description,
            version=summary.version,
            job_control_options=summary.job_control_options,
            output_transmission=summary.output_transmission,
            inputs=dict(raw_inputs) if isinstance(raw_inputs, Mapping) else {},
            outputs=dict(raw_outputs) if isinstance(raw_outputs, Mapping) else {},
            raw=dict(payload),
        )


def parse_process_list(payload: Mapping[str, Any]) -> list[ProcessSummary]:
    """Parse an OGC Processes listing response into typed :class:`ProcessSummary` items."""
    return [
        decode_model(ProcessSummary.from_dict, item)
        for item in required_rows(payload, "processes")
        if isinstance(item, Mapping)
    ]


@print_without_credentials
@dataclass(frozen=True)
class TilesetDocument:
    """Typed 3D Tiles ``tileset.json`` root document with ``.raw`` escape hatch."""

    asset_version: str | None = None
    tileset_version: str | None = None
    geometric_error: float | None = None
    root_bounding_volume: Mapping[str, Any] | None = None
    root_geometric_error: float | None = None
    root_refine: str | None = None
    child_count: int = 0
    contents: tuple["HonuaTilesetContent", ...] = ()
    raw: JsonObject = field(default_factory=dict)

    @classmethod
    def from_dict(
        cls,
        payload: Mapping[str, Any],
        *,
        contents: tuple["HonuaTilesetContent", ...] = (),
    ) -> "TilesetDocument":
        asset = payload.get("asset")
        asset_map = asset if isinstance(asset, Mapping) else {}
        root = payload.get("root")
        root_map = root if isinstance(root, Mapping) else {}
        raw_bv = root_map.get("boundingVolume")
        children = root_map.get("children")
        child_count = len(children) if isinstance(children, Sequence) and not isinstance(children, (str, bytes)) else 0
        return cls(
            asset_version=_opt_str(asset_map.get("version")),
            tileset_version=_opt_str(asset_map.get("tilesetVersion")),
            geometric_error=_opt_float(payload.get("geometricError")),
            root_bounding_volume=dict(raw_bv) if isinstance(raw_bv, Mapping) else None,
            root_geometric_error=_opt_float(root_map.get("geometricError")),
            root_refine=_opt_str(root_map.get("refine")),
            child_count=child_count,
            contents=contents,
            raw=dict(payload),
        )

    def _repr_html_(self) -> str:
        """Compact HTML summary table for notebook display."""
        bv_kind = next(iter(self.root_bounding_volume.keys()), "none") if self.root_bounding_volume else "none"
        rows = (
            ("Asset version", self.asset_version or "unknown"),
            ("Geometric error", str(self.geometric_error) if self.geometric_error is not None else "n/a"),
            ("Root bounding volume", bv_kind),
            ("Root children", str(self.child_count)),
            ("Content references", str(len(self.contents))),
        )
        body = "".join(
            f"<tr><th style='text-align:left;padding:2px 8px'>{html.escape(k)}</th>"
            f"<td style='padding:2px 8px'>{html.escape(v)}</td></tr>"
            for k, v in rows
        )
        return f"<div><strong>TilesetDocument</strong><table><tbody>{body}</tbody></table></div>"


@print_without_credentials
@dataclass(frozen=True)
class FeatureServerLayerRef:
    """Typed summary of one layer entry in GeoServices FeatureServer root metadata."""

    id: int
    name: str
    geometry_type: str | None = None
    default_visibility: bool | None = None
    min_scale: float | None = None
    max_scale: float | None = None
    parent_layer_id: int | None = None
    raw: JsonObject = field(default_factory=dict)

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "FeatureServerLayerRef":
        layer_id = _opt_int(payload.get("id"))
        return cls(
            id=layer_id if layer_id is not None else 0,
            name=_opt_str(payload.get("name")) or "",
            geometry_type=_opt_str(payload.get("geometryType")),
            default_visibility=_opt_bool(payload.get("defaultVisibility")),
            min_scale=_opt_float(payload.get("minScale")),
            max_scale=_opt_float(payload.get("maxScale")),
            parent_layer_id=_opt_int(payload.get("parentLayerId")),
            raw=dict(payload),
        )


@print_without_credentials
@dataclass(frozen=True)
class FeatureServerTableRef:
    """Typed summary of one table entry in GeoServices FeatureServer root metadata."""

    id: int
    name: str
    raw: JsonObject = field(default_factory=dict)

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "FeatureServerTableRef":
        table_id = _opt_int(payload.get("id"))
        return cls(
            id=table_id if table_id is not None else 0,
            name=_opt_str(payload.get("name")) or "",
            raw=dict(payload),
        )


@print_without_credentials
@dataclass(frozen=True)
class FeatureServerMetadata:
    """Typed GeoServices FeatureServer root metadata with ``.raw`` escape hatch."""

    service_description: str | None = None
    current_version: str | float | None = None
    capabilities: tuple[str, ...] = ()
    layers: tuple[FeatureServerLayerRef, ...] = ()
    tables: tuple[FeatureServerTableRef, ...] = ()
    max_record_count: int | None = None
    srid: int | None = None
    sync_enabled: bool | None = None
    raw: JsonObject = field(default_factory=dict)

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "FeatureServerMetadata":
        raw_layers = payload.get("layers")
        layers = (
            tuple(FeatureServerLayerRef.from_dict(item) for item in raw_layers if isinstance(item, Mapping))
            if isinstance(raw_layers, Sequence) and not isinstance(raw_layers, (str, bytes))
            else ()
        )
        raw_tables = payload.get("tables")
        tables = (
            tuple(FeatureServerTableRef.from_dict(item) for item in raw_tables if isinstance(item, Mapping))
            if isinstance(raw_tables, Sequence) and not isinstance(raw_tables, (str, bytes))
            else ()
        )
        version = payload.get("currentVersion")
        parsed_version: str | float | None = (
            version if isinstance(version, (str, int, float)) and not isinstance(version, bool) else None
        )
        return cls(
            service_description=_opt_str(payload.get("serviceDescription")),
            current_version=parsed_version,
            capabilities=_parse_capabilities(payload.get("capabilities")),
            layers=layers,
            tables=tables,
            max_record_count=_opt_int(payload.get("maxRecordCount")),
            srid=_extract_srid(payload.get("spatialReference")),
            sync_enabled=_opt_bool(payload.get("syncEnabled")),
            raw=dict(payload),
        )

    def layer(self, identifier: int | str) -> FeatureServerLayerRef | None:
        """Find a layer by numeric id or case-insensitive name."""
        if isinstance(identifier, int) and not isinstance(identifier, bool):
            return next((item for item in self.layers if item.id == identifier), None)
        target = str(identifier).strip().lower()
        return next((item for item in self.layers if item.name.lower() == target), None)

    def require_layer(self, identifier: int | str | None = None) -> FeatureServerLayerRef:
        """Resolve a layer or raise ``ValueError`` naming every valid ``id: name`` choice."""
        choices = ", ".join(f"{item.id}: {item.name}" for item in self.layers) or "none"
        if identifier is None:
            if len(self.layers) == 1:
                return self.layers[0]
            if not self.layers:
                raise ValueError("Service advertises no layers.")
            raise ValueError(f"Service has multiple layers; specify one of: {choices}.")
        found = self.layer(identifier)
        if found is None:
            raise ValueError(f"Unknown layer {identifier!r}; valid layers: {choices}.")
        return found

    def table(self, identifier: int | str) -> FeatureServerTableRef | None:
        """Find a table by numeric id or case-insensitive name."""
        if isinstance(identifier, int) and not isinstance(identifier, bool):
            return next((item for item in self.tables if item.id == identifier), None)
        target = str(identifier).strip().lower()
        return next((item for item in self.tables if item.name.lower() == target), None)

    def _repr_html_(self) -> str:
        """Compact HTML summary table for notebook display."""
        rows = (
            ("Layers", str(len(self.layers))),
            ("Tables", str(len(self.tables))),
            ("Capabilities", ", ".join(self.capabilities) or "none"),
            ("SRID", str(self.srid) if self.srid is not None else "n/a"),
        )
        body = "".join(
            f"<tr><th style='text-align:left;padding:2px 8px'>{html.escape(k)}</th>"
            f"<td style='padding:2px 8px'>{html.escape(v)}</td></tr>"
            for k, v in rows
        )
        return f"<div><strong>FeatureServerMetadata</strong><table><tbody>{body}</tbody></table></div>"
