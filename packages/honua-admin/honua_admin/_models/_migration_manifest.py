"""Migration manifest and parity evidence admin models."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ._base import _dataclass_to_camel_dict, _extract_fields, _model_list, _snake_keys
from ._migration_inventory import (
    MigrationCompatibilityAssessment,
    MigrationInventoryField,
    MigrationSourceIdentity,
    MigrationSpatialReferenceInfo,
)


@dataclass(frozen=True, slots=True)
class MigrationManifestSummary:
    source_resource_count: int = 0
    target_resource_count: int = 0
    style_action_count: int = 0
    manual_review_count: int = 0
    unsupported_count: int = 0

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MigrationManifestSummary:
        d = _snake_keys(data)
        d.setdefault("source_resource_count", 0)
        d.setdefault("target_resource_count", 0)
        d.setdefault("style_action_count", 0)
        d.setdefault("manual_review_count", 0)
        d.setdefault("unsupported_count", 0)
        return cls(**_extract_fields(cls, d))

    def to_dict(self) -> dict[str, Any]:
        return _dataclass_to_camel_dict(self)


@dataclass(frozen=True, slots=True)
class MigrationManifestTargetResource:
    source_resource_id: str
    source_kind: str
    action: str
    target_service_name: str
    target_resource_name: str
    compatibility: MigrationCompatibilityAssessment
    geometry_type: str | None = None
    fields: list[MigrationInventoryField] = field(default_factory=list)
    capabilities: list[str] = field(default_factory=list)
    spatial_references: list[MigrationSpatialReferenceInfo] = field(default_factory=list)
    style_ids: list[str] = field(default_factory=list)
    external_dependency_ids: list[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MigrationManifestTargetResource:
        d = _snake_keys(data)
        compatibility = d.get("compatibility")
        d["compatibility"] = (
            MigrationCompatibilityAssessment.from_dict(compatibility)
            if isinstance(compatibility, dict)
            else compatibility
        )
        d.setdefault("geometry_type", None)
        d["fields"] = _model_list(MigrationInventoryField, d.get("fields", []))
        d.setdefault("capabilities", [])
        d["spatial_references"] = _model_list(MigrationSpatialReferenceInfo, d.get("spatial_references", []))
        d.setdefault("style_ids", [])
        d.setdefault("external_dependency_ids", [])
        return cls(**_extract_fields(cls, d))

    def to_dict(self) -> dict[str, Any]:
        return _dataclass_to_camel_dict(self)


@dataclass(frozen=True, slots=True)
class MigrationManifestStyleAction:
    source_style_id: str
    action: str
    compatibility: MigrationCompatibilityAssessment
    format: str | None = None
    resource_ids: list[str] = field(default_factory=list)
    external_dependency_ids: list[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MigrationManifestStyleAction:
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
        return cls(**_extract_fields(cls, d))

    def to_dict(self) -> dict[str, Any]:
        return _dataclass_to_camel_dict(self)


@dataclass(frozen=True, slots=True)
class MigrationManifestReviewItem:
    source_id: str
    kind: str
    code: str
    severity: str
    reason: str
    manual_steps: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MigrationManifestReviewItem:
        d = _snake_keys(data)
        d.setdefault("manual_steps", [])
        d.setdefault("warnings", [])
        return cls(**_extract_fields(cls, d))

    def to_dict(self) -> dict[str, Any]:
        return _dataclass_to_camel_dict(self)


@dataclass(frozen=True, slots=True)
class MigrationManifestArtifact:
    source_kind: str
    source: MigrationSourceIdentity
    summary: MigrationManifestSummary
    target_resources: list[MigrationManifestTargetResource] = field(default_factory=list)
    style_actions: list[MigrationManifestStyleAction] = field(default_factory=list)
    manual_review_items: list[MigrationManifestReviewItem] = field(default_factory=list)
    unsupported_items: list[MigrationManifestReviewItem] = field(default_factory=list)
    artifact_kind: str = "honua.migration.manifest"
    artifact_version: str = "1.0"
    source_artifact_kind: str = "honua.migration.source-inventory"
    source_artifact_version: str = "1.0"

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MigrationManifestArtifact:
        d = _snake_keys(data)
        source = d.get("source")
        summary = d.get("summary")
        d["source"] = MigrationSourceIdentity.from_dict(source) if isinstance(source, dict) else source
        d["summary"] = MigrationManifestSummary.from_dict(summary) if isinstance(summary, dict) else summary
        d["target_resources"] = _model_list(MigrationManifestTargetResource, d.get("target_resources", []))
        d["style_actions"] = _model_list(MigrationManifestStyleAction, d.get("style_actions", []))
        d["manual_review_items"] = _model_list(MigrationManifestReviewItem, d.get("manual_review_items", []))
        d["unsupported_items"] = _model_list(MigrationManifestReviewItem, d.get("unsupported_items", []))
        d.setdefault("artifact_kind", "honua.migration.manifest")
        d.setdefault("artifact_version", "1.0")
        d.setdefault("source_artifact_kind", "honua.migration.source-inventory")
        d.setdefault("source_artifact_version", "1.0")
        return cls(**_extract_fields(cls, d))

    def to_dict(self) -> dict[str, Any]:
        d = _dataclass_to_camel_dict(self)
        return {
            "artifactKind": d.pop("artifactKind"),
            "artifactVersion": d.pop("artifactVersion"),
            "sourceArtifactKind": d.pop("sourceArtifactKind"),
            "sourceArtifactVersion": d.pop("sourceArtifactVersion"),
            **d,
        }


@dataclass(frozen=True, slots=True)
class MigrationParityEvidenceItem:
    id: str
    state: str
    summary: str
    evidence: list[str] = field(default_factory=list)
    remediation: list[str] = field(default_factory=list)
    related_ids: list[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MigrationParityEvidenceItem:
        d = _snake_keys(data)
        d.setdefault("evidence", [])
        d.setdefault("remediation", [])
        d.setdefault("related_ids", [])
        return cls(**_extract_fields(cls, d))

    def to_dict(self) -> dict[str, Any]:
        return _dataclass_to_camel_dict(self)


@dataclass(frozen=True, slots=True)
class MigrationParityEvidenceSection:
    id: str
    title: str
    state: str
    items: list[MigrationParityEvidenceItem] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MigrationParityEvidenceSection:
        d = _snake_keys(data)
        d["items"] = _model_list(MigrationParityEvidenceItem, d.get("items", []))
        return cls(**_extract_fields(cls, d))

    def to_dict(self) -> dict[str, Any]:
        return _dataclass_to_camel_dict(self)


@dataclass(frozen=True, slots=True)
class MigrationCutoverReadinessItem:
    id: str
    title: str
    state: str
    evidence: list[str] = field(default_factory=list)
    remediation: list[str] = field(default_factory=list)
    owner: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MigrationCutoverReadinessItem:
        d = _snake_keys(data)
        d.setdefault("evidence", [])
        d.setdefault("remediation", [])
        d.setdefault("owner", None)
        return cls(**_extract_fields(cls, d))

    def to_dict(self) -> dict[str, Any]:
        return _dataclass_to_camel_dict(self)


@dataclass(frozen=True, slots=True)
class MigrationCutoverReadinessSummary:
    state: str
    items: list[MigrationCutoverReadinessItem] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MigrationCutoverReadinessSummary:
        d = _snake_keys(data)
        d["items"] = _model_list(MigrationCutoverReadinessItem, d.get("items", []))
        return cls(**_extract_fields(cls, d))

    def to_dict(self) -> dict[str, Any]:
        return _dataclass_to_camel_dict(self)


@dataclass(frozen=True, slots=True)
class MigrationReadinessAttestationItem:
    id: str
    state: str
    evidence: list[str] = field(default_factory=list)
    owner: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MigrationReadinessAttestationItem:
        d = _snake_keys(data)
        d.setdefault("evidence", [])
        d.setdefault("owner", None)
        return cls(**_extract_fields(cls, d))

    def to_dict(self) -> dict[str, Any]:
        return _dataclass_to_camel_dict(self)


@dataclass(frozen=True, slots=True)
class MigrationReadinessAttestation:
    items: list[MigrationReadinessAttestationItem] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MigrationReadinessAttestation:
        d = _snake_keys(data)
        d["items"] = _model_list(MigrationReadinessAttestationItem, d.get("items", []))
        return cls(**_extract_fields(cls, d))

    def to_dict(self) -> dict[str, Any]:
        return _dataclass_to_camel_dict(self)


@dataclass(frozen=True, slots=True)
class MigrationParityEvidenceArtifact:
    source_kind: str
    source: MigrationSourceIdentity
    overall_state: str
    summary: str
    cutover_readiness: MigrationCutoverReadinessSummary
    manifest_available: bool = False
    sections: list[MigrationParityEvidenceSection] = field(default_factory=list)
    artifact_kind: str = "honua.migration.parity-evidence-pack"
    artifact_version: str = "1.0"

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MigrationParityEvidenceArtifact:
        d = _snake_keys(data)
        source = d.get("source")
        cutover_readiness = d.get("cutover_readiness")
        d["source"] = MigrationSourceIdentity.from_dict(source) if isinstance(source, dict) else source
        d["cutover_readiness"] = (
            MigrationCutoverReadinessSummary.from_dict(cutover_readiness)
            if isinstance(cutover_readiness, dict)
            else cutover_readiness
        )
        d.setdefault("manifest_available", False)
        d["sections"] = _model_list(MigrationParityEvidenceSection, d.get("sections", []))
        d.setdefault("artifact_kind", "honua.migration.parity-evidence-pack")
        d.setdefault("artifact_version", "1.0")
        return cls(**_extract_fields(cls, d))

    def to_dict(self) -> dict[str, Any]:
        d = _dataclass_to_camel_dict(self)
        return {
            "artifactKind": d.pop("artifactKind"),
            "artifactVersion": d.pop("artifactVersion"),
            **d,
        }


