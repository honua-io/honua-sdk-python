"""Service, import, and secure-connection admin models."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ._base import _extract_fields, _snake_keys


@dataclass(frozen=True, slots=True)
class AdminServiceSummary:
    """Admin-API view of a published service (name + protocol roll-up).

    Distinct from :class:`honua_sdk.models.ServiceSummary` (which is the
    data-plane catalog summary).
    """

    service_name: str
    description: str | None
    layer_count: int
    enabled_protocols: list[str]
    folder_id: str | None = None
    folder_name: str | None = None
    public_name: str | None = None
    title: str | None = None
    folder_mutation_issues: list[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AdminServiceSummary:
        d = _snake_keys(data)
        d.setdefault("enabled_protocols", [])
        return cls(**_extract_fields(cls, d))


# Deprecated alias preserved for back-compat with callers (and
# honua_admin._client / _async_client) that still import ``ServiceSummary``
# from this module. Prefer :class:`AdminServiceSummary` in new code.
ServiceSummary = AdminServiceSummary


@dataclass(frozen=True, slots=True)
class ImportResult:
    """Completed file import, including logical and physical table identities.

    A successful HTTP response may still have ``success=False`` when dataset
    validation fails. Inspect ``error_code`` and ``validation_errors`` then.
    ``format`` retains the server's file-format value; ``duration`` is a
    serialized .NET TimeSpan.
    """

    success: bool
    table_name: str
    format: str | int
    feature_count: int = 0
    physical_table_name: str | None = None
    schema: str | None = None
    source_kind: str = "file"
    source_url: str | None = None
    upload_id: str | None = None
    cloud_file_id: str | None = None
    detected_srid: int | None = None
    error_message: str | None = None
    error_code: str | None = None
    validation_errors: list[dict[str, Any]] = field(default_factory=list)
    repaired_geometry_count: int = 0
    duration: str | None = None
    warnings: list[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ImportResult:
        return cls(**_extract_fields(cls, _snake_keys(data)))


@dataclass(frozen=True, slots=True)
class BackgroundImportResponse:
    """Accepted import job. Status and cancel URLs are returned by the server."""

    job_id: str
    message: str
    status_url: str
    cancel_url: str
    upload_id: str | None = None
    operation_instance_id: str | None = None
    correlation_id: str | None = None
    audit_id: str | None = None
    proposal_id: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> BackgroundImportResponse:
        return cls(**_extract_fields(cls, _snake_keys(data)))


@dataclass(frozen=True, slots=True)
class AccessPolicyResponse:
    allow_anonymous: bool
    allow_anonymous_write: bool
    allowed_roles: list[str]
    allowed_write_roles: list[str]

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AccessPolicyResponse:
        d = _snake_keys(data)
        d.setdefault("allowed_roles", [])
        d.setdefault("allowed_write_roles", [])
        return cls(**_extract_fields(cls, d))


@dataclass(frozen=True, slots=True)
class TimeInfoResponse:
    start_time_field: str | None
    end_time_field: str | None
    track_id_field: str | None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TimeInfoResponse:
        d = _snake_keys(data)
        return cls(**_extract_fields(cls, d))


@dataclass(frozen=True, slots=True)
class MapServerSettings:
    max_image_width: int
    max_image_height: int
    default_image_width: int
    default_image_height: int
    default_dpi: int
    default_format: str
    default_transparent: bool
    max_features_per_layer: int

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MapServerSettings:
        d = _snake_keys(data)
        return cls(**_extract_fields(cls, d))


@dataclass(frozen=True, slots=True)
class ServiceSettingsResponse:
    service_name: str
    enabled_protocols: list[str]
    available_protocols: list[str]
    access_policy: AccessPolicyResponse | None
    time_info: TimeInfoResponse | None
    map_server: MapServerSettings | None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ServiceSettingsResponse:
        d = _snake_keys(data)
        d.setdefault("enabled_protocols", [])
        d.setdefault("available_protocols", [])
        ap = d.get("access_policy")
        ti = d.get("time_info")
        ms = d.get("map_server")
        d["access_policy"] = AccessPolicyResponse.from_dict(ap) if isinstance(ap, dict) else None
        d["time_info"] = TimeInfoResponse.from_dict(ti) if isinstance(ti, dict) else None
        d["map_server"] = MapServerSettings.from_dict(ms) if isinstance(ms, dict) else None
        return cls(**_extract_fields(cls, d))


@dataclass(frozen=True, slots=True)
class SecureConnectionSummary:
    connection_id: str
    name: str
    description: str | None
    host: str
    port: int
    database_name: str
    username: str
    ssl_required: bool
    ssl_mode: str | None
    storage_type: str | None
    is_active: bool
    health_status: str | None
    last_health_check: str | None
    created_at: str | None
    created_by: str | None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SecureConnectionSummary:
        d = _snake_keys(data)
        return cls(**_extract_fields(cls, d))


@dataclass(frozen=True, slots=True)
class SecureConnectionDetail:
    connection_id: str
    name: str
    description: str | None
    host: str
    port: int
    database_name: str
    username: str
    ssl_required: bool
    ssl_mode: str | None
    storage_type: str | None
    is_active: bool
    health_status: str | None
    last_health_check: str | None
    created_at: str | None
    created_by: str | None
    credential_reference: str | None
    encryption_version: int | None
    updated_at: str | None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SecureConnectionDetail:
        d = _snake_keys(data)
        return cls(**_extract_fields(cls, d))


@dataclass(frozen=True, slots=True)
class ConnectionTestResult:
    connection_id: str | None
    connection_name: str | None
    is_healthy: bool
    tested_at: str | None
    message: str | None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ConnectionTestResult:
        d = _snake_keys(data)
        return cls(**_extract_fields(cls, d))


@dataclass(frozen=True, slots=True)
class EncryptionValidationResult:
    is_valid: bool
    current_key_version: int | None
    validated_at: str | None
    message: str | None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> EncryptionValidationResult:
        d = _snake_keys(data)
        return cls(**_extract_fields(cls, d))


@dataclass(frozen=True, slots=True)
class KeyRotationResult:
    previous_key_version: int | None
    new_key_version: int | None
    rotated_at: str | None
    message: str | None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> KeyRotationResult:
        d = _snake_keys(data)
        return cls(**_extract_fields(cls, d))


