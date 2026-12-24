"""Migration source inventory admin models."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from honua_sdk._masked_printing import print_without_credentials

from ._base import _dataclass_to_camel_dict, _extract_fields, _model_list, _snake_keys


@print_without_credentials
@dataclass(frozen=True, slots=True)
class MigrationSourceIdentity:
    display_name: str
    base_url: str
    product: str | None = None
    version: str | None = None
    build: str | None = None
    service_type: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MigrationSourceIdentity:
        d = _snake_keys(data)
        d.setdefault("product", None)
        d.setdefault("version", None)
        d.setdefault("build", None)
        d.setdefault("service_type", None)
        return cls(**_extract_fields(cls, d))

    def to_dict(self) -> dict[str, Any]:
        return _dataclass_to_camel_dict(self)


@dataclass(frozen=True, slots=True)
class MigrationInventoryAuthPosture:
    mode: str
    credentials_supplied: bool = False
    access_confirmed: bool = False
    notes: list[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MigrationInventoryAuthPosture:
        d = _snake_keys(data)
        d.setdefault("credentials_supplied", False)
        d.setdefault("access_confirmed", False)
        d.setdefault("notes", [])
        return cls(**_extract_fields(cls, d))

    def to_dict(self) -> dict[str, Any]:
        return _dataclass_to_camel_dict(self)


@dataclass(frozen=True, slots=True)
class MigrationInventoryCompleteness:
    status: str
    warnings: list[str] = field(default_factory=list)
    missing_artifacts: list[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MigrationInventoryCompleteness:
        d = _snake_keys(data)
        d.setdefault("warnings", [])
        d.setdefault("missing_artifacts", [])
        return cls(**_extract_fields(cls, d))

    def to_dict(self) -> dict[str, Any]:
        return _dataclass_to_camel_dict(self)


@dataclass(frozen=True, slots=True)
class MigrationInventorySummary:
    container_count: int = 0
    resource_count: int = 0
    style_count: int = 0
    external_dependency_count: int = 0
    compatible_count: int = 0
    partially_compatible_count: int = 0
    incompatible_count: int = 0

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MigrationInventorySummary:
        d = _snake_keys(data)
        d.setdefault("container_count", 0)
        d.setdefault("resource_count", 0)
        d.setdefault("style_count", 0)
        d.setdefault("external_dependency_count", 0)
        d.setdefault("compatible_count", 0)
        d.setdefault("partially_compatible_count", 0)
        d.setdefault("incompatible_count", 0)
        return cls(**_extract_fields(cls, d))

    def to_dict(self) -> dict[str, Any]:
        return _dataclass_to_camel_dict(self)


@dataclass(frozen=True, slots=True)
class MigrationCompatibilityAssessment:
    level: str
    reason: str
    code: str | None = None
    warnings: list[str] = field(default_factory=list)
    manual_steps: list[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MigrationCompatibilityAssessment:
        d = _snake_keys(data)
        d.setdefault("code", None)
        d.setdefault("warnings", [])
        d.setdefault("manual_steps", [])
        return cls(**_extract_fields(cls, d))

    def to_dict(self) -> dict[str, Any]:
        return _dataclass_to_camel_dict(self)


@dataclass(frozen=True, slots=True)
class MigrationInventoryCodedValue:
    code: str
    name: str

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MigrationInventoryCodedValue:
        d = _snake_keys(data)
        return cls(**_extract_fields(cls, d))

    def to_dict(self) -> dict[str, Any]:
        return _dataclass_to_camel_dict(self)


@dataclass(frozen=True, slots=True)
class MigrationSpatialReferenceInfo:
    role: str
    source_value: str | None = None
    srid: int | None = None
    crs_uri: str | None = None
    datum: str | None = None
    unit: str | None = None
    axis_order: str | None = None
    is_geographic: bool | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MigrationSpatialReferenceInfo:
        d = _snake_keys(data)
        d.setdefault("source_value", None)
        d.setdefault("srid", None)
        d.setdefault("crs_uri", None)
        d.setdefault("datum", None)
        d.setdefault("unit", None)
        d.setdefault("axis_order", None)
        d.setdefault("is_geographic", None)
        return cls(**_extract_fields(cls, d))

    def to_dict(self) -> dict[str, Any]:
        return _dataclass_to_camel_dict(self)


@dataclass(frozen=True, slots=True)
class MigrationInventoryField:
    name: str
    field_type: str
    alias: str | None = None
    nullable: bool | None = None
    domain_type: str | None = None
    domain_name: str | None = None
    domain_values: list[MigrationInventoryCodedValue] | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MigrationInventoryField:
        d = _snake_keys(data)
        d.setdefault("alias", None)
        d.setdefault("nullable", None)
        d.setdefault("domain_type", None)
        d.setdefault("domain_name", None)
        domain_values = d.get("domain_values")
        d["domain_values"] = (
            _model_list(MigrationInventoryCodedValue, domain_values)
            if domain_values is not None
            else None
        )
        return cls(**_extract_fields(cls, d))

    def to_dict(self) -> dict[str, Any]:
        return _dataclass_to_camel_dict(self)


@dataclass(frozen=True, slots=True)
class MigrationInventoryContainer:
    id: str
    kind: str
    name: str
    compatibility: MigrationCompatibilityAssessment
    title: str | None = None
    description: str | None = None
    is_default: bool | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MigrationInventoryContainer:
        d = _snake_keys(data)
        compatibility = d.get("compatibility")
        d["compatibility"] = (
            MigrationCompatibilityAssessment.from_dict(compatibility)
            if isinstance(compatibility, dict)
            else compatibility
        )
        d.setdefault("title", None)
        d.setdefault("description", None)
        d.setdefault("is_default", None)
        return cls(**_extract_fields(cls, d))

    def to_dict(self) -> dict[str, Any]:
        return _dataclass_to_camel_dict(self)


@dataclass(frozen=True, slots=True)
class MigrationInventoryResource:
    id: str
    container_id: str
    kind: str
    name: str
    compatibility: MigrationCompatibilityAssessment
    title: str | None = None
    description: str | None = None
    geometry_type: str | None = None
    feature_count: int | None = None
    has_attachments: bool | None = None
    capabilities: list[str] = field(default_factory=list)
    spatial_references: list[MigrationSpatialReferenceInfo] = field(default_factory=list)
    fields: list[MigrationInventoryField] = field(default_factory=list)
    style_ids: list[str] = field(default_factory=list)
    external_dependency_ids: list[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MigrationInventoryResource:
        d = _snake_keys(data)
        compatibility = d.get("compatibility")
        d["compatibility"] = (
            MigrationCompatibilityAssessment.from_dict(compatibility)
            if isinstance(compatibility, dict)
            else compatibility
        )
        d.setdefault("title", None)
        d.setdefault("description", None)
        d.setdefault("geometry_type", None)
        d.setdefault("feature_count", None)
        d.setdefault("has_attachments", None)
        d.setdefault("capabilities", [])
        d["spatial_references"] = _model_list(MigrationSpatialReferenceInfo, d.get("spatial_references", []))
        d["fields"] = _model_list(MigrationInventoryField, d.get("fields", []))
        d.setdefault("style_ids", [])
        d.setdefault("external_dependency_ids", [])
        return cls(**_extract_fields(cls, d))

    def to_dict(self) -> dict[str, Any]:
        return _dataclass_to_camel_dict(self)


@print_without_credentials
@dataclass(frozen=True, slots=True)
class MigrationInventoryStyle:
    id: str
    container_id: str
    kind: str
    name: str
    compatibility: MigrationCompatibilityAssessment
    format: str | None = None
    resource_ids: list[str] = field(default_factory=list)
    external_dependency_ids: list[str] = field(default_factory=list)
    metadata: dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MigrationInventoryStyle:
        d = _snake_keys(data)
        compatibility = d.get("compatibility")
        d["compatibility"] = (
            MigrationCompatibilityAssessment.from_dict(compatibility)
            if isinstance(compatibility, dict)
            else compatibility
        )
        d.setdefault("format", None)
        d.setdefault("resource_ids", [])
        d.setdefault("external_dependency_ids", [])
        d.setdefault("metadata", {})
        return cls(**_extract_fields(cls, d))

    def to_dict(self) -> dict[str, Any]:
        return _dataclass_to_camel_dict(self)


@print_without_credentials
@dataclass(frozen=True, slots=True)
class MigrationExternalDependency:
    id: str
    container_id: str
    kind: str
    name: str
    compatibility: MigrationCompatibilityAssessment
    resource_id: str | None = None
    dependency_type: str | None = None
    address: str | None = None
    metadata: dict[str, str] = field(default_factory=dict)
    spatial_references: list[MigrationSpatialReferenceInfo] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MigrationExternalDependency:
        d = _snake_keys(data)
        compatibility = d.get("compatibility")
        d["compatibility"] = (
            MigrationCompatibilityAssessment.from_dict(compatibility)
            if isinstance(compatibility, dict)
            else compatibility
        )
        d.setdefault("resource_id", None)
        d.setdefault("dependency_type", None)
        d.setdefault("address", None)
        d.setdefault("metadata", {})
        d["spatial_references"] = _model_list(MigrationSpatialReferenceInfo, d.get("spatial_references", []))
        return cls(**_extract_fields(cls, d))

    def to_dict(self) -> dict[str, Any]:
        return _dataclass_to_camel_dict(self)


@dataclass(frozen=True, slots=True)
class MigrationSourceInventoryArtifact:
    source_kind: str
    source: MigrationSourceIdentity
    auth_posture: MigrationInventoryAuthPosture
    scan_completeness: MigrationInventoryCompleteness
    summary: MigrationInventorySummary
    overall_compatibility: MigrationCompatibilityAssessment
    containers: list[MigrationInventoryContainer] = field(default_factory=list)
    resources: list[MigrationInventoryResource] = field(default_factory=list)
    styles: list[MigrationInventoryStyle] = field(default_factory=list)
    external_dependencies: list[MigrationExternalDependency] = field(default_factory=list)
    artifact_kind: str = "honua.migration.source-inventory"
    artifact_version: str = "1.0"

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MigrationSourceInventoryArtifact:
        d = _snake_keys(data)
        source = d.get("source")
        auth_posture = d.get("auth_posture")
        scan_completeness = d.get("scan_completeness")
        summary = d.get("summary")
        compatibility = d.get("overall_compatibility")
        d["source"] = MigrationSourceIdentity.from_dict(source) if isinstance(source, dict) else source
        d["auth_posture"] = (
            MigrationInventoryAuthPosture.from_dict(auth_posture)
            if isinstance(auth_posture, dict)
            else auth_posture
        )
        d["scan_completeness"] = (
            MigrationInventoryCompleteness.from_dict(scan_completeness)
            if isinstance(scan_completeness, dict)
            else scan_completeness
        )
        d["summary"] = MigrationInventorySummary.from_dict(summary) if isinstance(summary, dict) else summary
        d["overall_compatibility"] = (
            MigrationCompatibilityAssessment.from_dict(compatibility)
            if isinstance(compatibility, dict)
            else compatibility
        )
        d["containers"] = _model_list(MigrationInventoryContainer, d.get("containers", []))
        d["resources"] = _model_list(MigrationInventoryResource, d.get("resources", []))
        d["styles"] = _model_list(MigrationInventoryStyle, d.get("styles", []))
        d["external_dependencies"] = _model_list(MigrationExternalDependency, d.get("external_dependencies", []))
        d.setdefault("artifact_kind", "honua.migration.source-inventory")
        d.setdefault("artifact_version", "1.0")
        return cls(**_extract_fields(cls, d))

    def to_dict(self) -> dict[str, Any]:
        d = _dataclass_to_camel_dict(self)
        return {
            "artifactKind": d.pop("artifactKind"),
            "artifactVersion": d.pop("artifactVersion"),
            **d,
        }


