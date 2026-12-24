"""Typed request and response models for Honua Admin scheduled exports."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from honua_sdk._masked_printing import print_without_credentials

from ._models._base import _extract_fields, _model_list, _snake_keys


class ShareExportDestinationType(StrEnum):
    """Supported destination targets for scheduled Share exports."""

    S3 = "S3"
    SFTP = "Sftp"
    WEBHOOK = "Webhook"
    AUDIT_SNAPSHOT = "AuditSnapshot"


class ShareExportScheduleState(StrEnum):
    """Lifecycle schedule states for a Share export definition."""

    ACTIVE = "Active"
    PAUSED = "Paused"


class ShareExportRunStatus(StrEnum):
    """Execution states reported for a scheduled Share export run."""

    QUEUED = "Queued"
    RUNNING = "Running"
    SUCCEEDED = "Succeeded"
    FAILED = "Failed"
    CANCELLED = "Cancelled"


def _enum_or_str(value: StrEnum | str | None) -> str | None:
    if value is None:
        return None
    return value.value if isinstance(value, StrEnum) else value


@print_without_credentials
@dataclass(frozen=True, slots=True)
class ScheduledExportRequest:
    """Request payload for creating or replacing a scheduled Share export."""

    service_name: str
    service_layer_index: int
    destination_type: ShareExportDestinationType | str
    format: str
    schedule: str
    destination_config: Mapping[str, str] = field(default_factory=dict)
    resource_id: str | None = None
    display_name: str | None = None
    schedule_state: ShareExportScheduleState | str | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "serviceName": self.service_name,
            "serviceLayerIndex": self.service_layer_index,
            "destinationType": _enum_or_str(self.destination_type),
            "destinationConfig": dict(self.destination_config),
            "format": self.format,
            "schedule": self.schedule,
        }
        if self.resource_id is not None:
            payload["resourceId"] = self.resource_id
        if self.display_name is not None:
            payload["displayName"] = self.display_name
        if self.schedule_state is not None:
            payload["scheduleState"] = _enum_or_str(self.schedule_state)
        return payload


@print_without_credentials
@dataclass(frozen=True, slots=True)
class ScheduledExport:
    """Persisted scheduled Share export definition."""

    export_id: str
    service_name: str
    service_layer_index: int
    destination_type: str
    destination_status: str
    destination_config: Mapping[str, str]
    format: str
    schedule: str
    schedule_state: str
    created_at: str
    updated_at: str
    resource_id: str | None = None
    display_name: str | None = None
    last_run_at: str | None = None
    next_run_at: str | None = None

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ScheduledExport":
        snaked = _snake_keys(dict(data))
        raw_cfg = snaked.get("destination_config")
        snaked["destination_config"] = dict(raw_cfg) if isinstance(raw_cfg, Mapping) else {}
        return cls(**_extract_fields(cls, snaked))


@print_without_credentials
@dataclass(frozen=True, slots=True)
class ScheduledExportPage:
    """Cursor-paginated list of scheduled Share export definitions."""

    items: tuple[ScheduledExport, ...]
    next_cursor: str | None = None

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ScheduledExportPage":
        snaked = _snake_keys(dict(data))
        snaked["items"] = tuple(_model_list(ScheduledExport, snaked.get("items")))
        return cls(**_extract_fields(cls, snaked))


@dataclass(frozen=True, slots=True)
class ScheduledExportQuery:
    """Filter and pagination parameters for listing scheduled Share exports."""

    service_name: str | None = None
    resource_id: str | None = None
    service_layer_index: int | None = None
    destination_type: ShareExportDestinationType | str | None = None
    schedule_state: ShareExportScheduleState | str | None = None
    cursor: str | None = None
    limit: int | None = None

    def to_params(self) -> dict[str, Any]:
        pairs = (
            ("serviceName", self.service_name),
            ("resourceId", self.resource_id),
            ("serviceLayerIndex", self.service_layer_index),
            ("destinationType", _enum_or_str(self.destination_type)),
            ("scheduleState", _enum_or_str(self.schedule_state)),
            ("cursor", self.cursor),
            ("limit", self.limit),
        )
        return {k: v for k, v in pairs if v is not None}


@print_without_credentials
@dataclass(frozen=True, slots=True)
class ScheduledExportRun:
    """Execution record for a scheduled or manually triggered Share export run."""

    run_id: str
    export_id: str
    trigger_kind: str
    status: str
    triggered_at: str
    result_artifacts: tuple[str, ...]
    job_run_id: str | None = None
    started_at: str | None = None
    completed_at: str | None = None
    target_summary: str | None = None
    last_error: str | None = None

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ScheduledExportRun":
        snaked = _snake_keys(dict(data))
        raw_artifacts = snaked.get("result_artifacts")
        snaked["result_artifacts"] = (
            tuple(str(item) for item in raw_artifacts) if isinstance(raw_artifacts, list | tuple) else ()
        )
        return cls(**_extract_fields(cls, snaked))


@dataclass(frozen=True, slots=True)
class ScheduledExportRunPage:
    """Cursor-paginated run history for a scheduled Share export."""

    items: tuple[ScheduledExportRun, ...]
    next_cursor: str | None = None

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ScheduledExportRunPage":
        snaked = _snake_keys(dict(data))
        snaked["items"] = tuple(_model_list(ScheduledExportRun, snaked.get("items")))
        return cls(**_extract_fields(cls, snaked))


@dataclass(frozen=True, slots=True)
class ScheduledExportRunsQuery:
    """Pagination parameters for listing runs of a scheduled export."""

    cursor: str | None = None
    limit: int | None = None

    def to_params(self) -> dict[str, Any]:
        pairs = (("cursor", self.cursor), ("limit", self.limit))
        return {k: v for k, v in pairs if v is not None}


__all__ = [
    "ScheduledExport",
    "ScheduledExportPage",
    "ScheduledExportQuery",
    "ScheduledExportRequest",
    "ScheduledExportRun",
    "ScheduledExportRunPage",
    "ScheduledExportRunsQuery",
    "ShareExportDestinationType",
    "ShareExportRunStatus",
    "ShareExportScheduleState",
]
