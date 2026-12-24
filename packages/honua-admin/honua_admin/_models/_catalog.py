"""Folder, metadata catalog, manifest, and proposal admin models."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from honua_sdk._masked_printing import print_without_credentials

from ._base import _extract_fields, _snake_keys


@dataclass(frozen=True, slots=True)
class OperationProposalSummary:
    """One row of ``GET /api/v1/admin/proposals``."""

    proposal_id: str
    kind: str
    status: str
    summary: str
    risk_level: str
    created_at: str | None = None
    updated_at: str | None = None
    requested_by: str | None = None
    requested_by_agent: str | None = None
    finding_id: str | None = None
    autonomy_rule: str | None = None
    action_discriminator: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> OperationProposalSummary:
        d = _snake_keys(data)
        return cls(**_extract_fields(cls, d))


@print_without_credentials
@dataclass(frozen=True, slots=True)
class OperationProposalDetail:
    """A guardrail-routed operation proposal and its resolution state."""

    proposal_id: str
    kind: str
    status: str
    summary: str
    risk_level: str
    diff: list[str] = field(default_factory=list)
    dry_run: list[str] = field(default_factory=list)
    blocking_reasons: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    created_at: str | None = None
    updated_at: str | None = None
    requested_by: str | None = None
    requested_by_agent: str | None = None
    finding_id: str | None = None
    autonomy_rule: str | None = None
    action_discriminator: str | None = None
    guardrail_tier: str | None = None
    resolved_by: str | None = None
    resolution_reason: str | None = None
    execution_operation_id: str | None = None
    resolved_at: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> OperationProposalDetail:
        d = _snake_keys(data)
        for name in ("diff", "dry_run", "blocking_reasons", "warnings"):
            if not isinstance(d.get(name), list):
                d.pop(name, None)
        return cls(**_extract_fields(cls, d))


@dataclass(frozen=True, slots=True)
class FolderMetadata:
    """Identity and display metadata for one catalog Folder."""

    id: str
    name: str
    title: str | None = None
    tenant: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> FolderMetadata:
        return cls(**_extract_fields(cls, _snake_keys(data)))


@print_without_credentials
@dataclass(frozen=True, slots=True)
class Folder:
    """One catalog Folder and its permanent previous path names."""

    metadata: FolderMetadata
    previous_names: list[str] = field(default_factory=list)
    deleted: bool = False

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Folder:
        values = _snake_keys(data)
        values["metadata"] = FolderMetadata.from_dict(values["metadata"])
        return cls(**_extract_fields(cls, values))


@print_without_credentials
@dataclass(frozen=True, slots=True)
class ResourceMetadata:
    id: str | None
    name: str
    namespace: str
    labels: dict[str, str]
    annotations: dict[str, str]
    resource_version: str | None
    generation: int | None
    created_at: str | None
    updated_at: str | None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ResourceMetadata:
        d = _snake_keys(data)
        d.setdefault("id", None)
        d.setdefault("labels", {})
        d.setdefault("annotations", {})
        d.setdefault("resource_version", None)
        d.setdefault("generation", None)
        d.setdefault("created_at", None)
        d.setdefault("updated_at", None)
        return cls(**_extract_fields(cls, d))


@print_without_credentials
@dataclass(frozen=True, slots=True)
class MetadataResource:
    api_version: str
    kind: str
    metadata: ResourceMetadata
    spec: dict[str, Any]
    status: dict[str, Any] | None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MetadataResource:
        d = _snake_keys(data)
        md = d.get("metadata")
        d["metadata"] = ResourceMetadata.from_dict(md) if isinstance(md, dict) else md
        d.setdefault("spec", {})
        d.setdefault("status", None)
        return cls(**_extract_fields(cls, d))

    def to_dict(self) -> dict[str, Any]:
        """Serialise back to camelCase dict for API requests."""
        md = self.metadata
        meta_dict: dict[str, Any] = {
            "name": md.name,
            "namespace": md.namespace,
            "labels": md.labels,
            "annotations": md.annotations,
        }
        if md.id is not None:
            meta_dict["id"] = md.id
        if md.resource_version is not None:
            meta_dict["resourceVersion"] = md.resource_version
        if md.generation is not None:
            meta_dict["generation"] = md.generation
        if md.created_at is not None:
            meta_dict["createdAt"] = md.created_at
        if md.updated_at is not None:
            meta_dict["updatedAt"] = md.updated_at

        result: dict[str, Any] = {
            "apiVersion": self.api_version,
            "kind": self.kind,
            "metadata": meta_dict,
            "spec": self.spec,
        }
        if self.status is not None:
            result["status"] = self.status
        return result


@dataclass(frozen=True, slots=True)
class MetadataResourceIdentifier:
    kind: str
    namespace: str
    name: str

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MetadataResourceIdentifier:
        d = _snake_keys(data)
        return cls(**_extract_fields(cls, d))


@dataclass(frozen=True, slots=True)
class ManifestApplySummary:
    created: int
    updated: int
    deleted: int
    skipped: int

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ManifestApplySummary:
        d = _snake_keys(data)
        return cls(**_extract_fields(cls, d))


@dataclass(frozen=True, slots=True)
class ManifestApplyEntry:
    action: str
    resource: MetadataResourceIdentifier
    message: str | None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ManifestApplyEntry:
        d = _snake_keys(data)
        res = d.get("resource")
        d["resource"] = MetadataResourceIdentifier.from_dict(res) if isinstance(res, dict) else res
        return cls(**_extract_fields(cls, d))


@dataclass(frozen=True, slots=True)
class ManifestApplyResult:
    dry_run: bool
    summary: ManifestApplySummary
    entries: list[ManifestApplyEntry]

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ManifestApplyResult:
        d = _snake_keys(data)
        s = d.get("summary")
        d["summary"] = ManifestApplySummary.from_dict(s) if isinstance(s, dict) else s
        raw_entries = d.get("entries") or []
        d["entries"] = [ManifestApplyEntry.from_dict(e) for e in raw_entries]
        return cls(**_extract_fields(cls, d))


@dataclass(frozen=True, slots=True)
class MetadataManifest:
    api_version: str
    generated_at: str | None
    resources: list[MetadataResource]
    drifted_resources: list[MetadataResourceIdentifier]
    manifest_hash: str | None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MetadataManifest:
        d = _snake_keys(data)
        raw_res = d.get("resources") or []
        d["resources"] = [MetadataResource.from_dict(r) for r in raw_res]
        raw_drifted = d.get("drifted_resources") or []
        d["drifted_resources"] = [MetadataResourceIdentifier.from_dict(r) for r in raw_drifted]
        return cls(**_extract_fields(cls, d))


