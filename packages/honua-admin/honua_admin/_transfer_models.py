"""Typed models for admin dataset import and layer export operations."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO, Literal

import httpx
from honua_sdk._masked_printing import print_without_credentials

from ._models import BackgroundImportResponse, ImportResult, _snake_keys

DEFAULT_MAX_EXPORT_BYTES = 512 * 1024 * 1024
DEFAULT_POLL_INTERVAL_SECONDS = 0.5
DEFAULT_POLL_TIMEOUT_SECONDS = 300.0

TransferJobState = Literal["queued", "processing", "completed", "failed", "cancelled"]
TERMINAL_TRANSFER_STATES: frozenset[TransferJobState] = frozenset(
    {"completed", "failed", "cancelled"}
)

_STATUS_BY_INT: dict[int, TransferJobState] = {
    0: "queued",
    1: "processing",
    2: "completed",
    3: "failed",
    4: "cancelled",
}

_STATUS_BY_NAME: dict[str, TransferJobState] = {
    "queued": "queued",
    "processing": "processing",
    "completed": "completed",
    "failed": "failed",
    "cancelled": "cancelled",
    "canceled": "cancelled",
}


def parse_transfer_state(raw: Any) -> TransferJobState:
    """Normalize a server integer or string operation status into a canonical state."""
    if isinstance(raw, int) and not isinstance(raw, bool):
        state = _STATUS_BY_INT.get(raw)
        if state is not None:
            return state
    if isinstance(raw, str):
        state = _STATUS_BY_NAME.get(raw.strip().lower())
        if state is not None:
            return state
    raise ValueError(f"Unrecognized operation status: {raw!r}")


def _opt_str(data: Mapping[str, Any], key: str) -> str | None:
    value = data.get(key)
    return str(value) if value is not None else None


def _opt_int(data: Mapping[str, Any], key: str) -> int | None:
    value = data.get(key)
    if value is None or isinstance(value, bool):
        return None
    return int(value)


def _opt_float(data: Mapping[str, Any], key: str) -> float | None:
    value = data.get(key)
    if value is None or isinstance(value, bool):
        return None
    return float(value)


def _parse_bool(raw: Any) -> bool:
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str):
        return raw.strip().lower() in {"true", "1", "yes"}
    return bool(raw)


def _str_tuple(raw: Any) -> tuple[str, ...]:
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return ()
    return tuple(str(item) for item in raw)


@dataclass(frozen=True, slots=True)
class TransferPollOptions:
    """Polling cadence and timeout for asynchronous import or export jobs."""

    poll_interval: float = DEFAULT_POLL_INTERVAL_SECONDS
    timeout: float | None = DEFAULT_POLL_TIMEOUT_SECONDS

    def __post_init__(self) -> None:
        if isinstance(self.poll_interval, bool) or not math.isfinite(self.poll_interval) or self.poll_interval < 0:
            raise ValueError("poll_interval must be a finite non-negative number.")
        if self.timeout is not None and (
            isinstance(self.timeout, bool) or not math.isfinite(self.timeout) or self.timeout <= 0
        ):
            raise ValueError("timeout must be a finite positive number or None.")


@print_without_credentials
@dataclass(frozen=True, slots=True)
class TransferRequestOptions:
    """Per-request HTTP options for dataset import and layer export calls."""

    timeout: float | httpx.Timeout | None = None
    extra_headers: Mapping[str, str] | None = None
    idempotency_key: str | None = None
    approved_download_origins: tuple[str, ...] | None = None
    max_bytes: int = DEFAULT_MAX_EXPORT_BYTES

    def __post_init__(self) -> None:
        if isinstance(self.max_bytes, bool) or not isinstance(self.max_bytes, int) or self.max_bytes < 1:
            raise ValueError("max_bytes must be a positive integer.")


@dataclass(frozen=True, slots=True)
class FileImportSource:
    """Multipart file source for :class:`DatasetImportRequest`."""

    file: bytes | BinaryIO | Path | str
    filename: str | None = None
    content_type: str = "application/octet-stream"


@print_without_credentials
@dataclass(frozen=True, slots=True)
class UrlImportSource:
    """Remote URL source for :class:`DatasetImportRequest`."""

    source_url: str
    filename: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.source_url, str) or not self.source_url.strip():
            raise ValueError("source_url must be a non-empty string.")


@dataclass(frozen=True, slots=True)
class DatasetImportRequest:
    """Parameters for ``POST /api/v1/admin/import/upload`` or ``upload-url``."""

    source: FileImportSource | UrlImportSource
    table_name: str
    target_schema: str | None = None
    source_srid: int | None = None
    source_layer: str | None = None
    target_srid: int | None = None
    datum_transformation_wkid: int | None = None
    datum_transformation_name: str | None = None
    coordinate_epoch: float | None = None
    overwrite_existing: bool = False
    force_background: bool = False
    track_progress: bool = False
    upload_id: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.table_name, str) or not self.table_name.strip():
            raise ValueError("table_name must be a non-empty string.")


@print_without_credentials
@dataclass(frozen=True, slots=True)
class ImportReceipt:
    """Typed completion receipt for a finished dataset import."""

    table_name: str
    format: str | int
    feature_count: int = 0
    schema: str | None = None
    physical_table_name: str | None = None
    connection_id: str | None = None
    detected_srid: int | None = None
    stored_srid: int | None = None
    reprojected: bool = False
    repaired_geometry_count: int = 0
    service_name: str | None = None
    published_layer_id: int | None = None
    warnings: tuple[str, ...] = ()


@print_without_credentials
@dataclass(frozen=True, slots=True)
class ImportJobStatus:
    """Status snapshot returned by ``GET /api/v1/admin/import/jobs/{jobId}``."""

    job_id: str
    status: TransferJobState
    table_name: str
    format: str | int
    features_processed: int = 0
    estimated_total_features: int | None = None
    batches_committed: int = 0
    failed_features: int = 0
    repaired_features: int = 0
    bytes_read: int = 0
    total_bytes: int | None = None
    percent_complete: float | None = None
    schema: str | None = None
    physical_table_name: str | None = None
    connection_id: str | None = None
    file_name: str | None = None
    source_kind: str = "file"
    source_url: str | None = None
    cloud_file_id: str | None = None
    upload_id: str | None = None
    detected_srid: int | None = None
    source_srid: int | None = None
    stored_srid: int | None = None
    reprojected: bool = False
    service_name: str | None = None
    published_layer_id: int | None = None
    started_at: str | None = None
    completed_at: str | None = None
    duration: str | None = None
    error_message: str | None = None
    error_code: str | None = None
    warnings: tuple[str, ...] = ()
    current_phase: str | None = None
    operation_instance_id: str | None = None
    correlation_id: str | None = None
    audit_id: str | None = None
    proposal_id: str | None = None

    @property
    def is_terminal(self) -> bool:
        """Return whether the import job has reached a terminal state."""
        return self.status in TERMINAL_TRANSFER_STATES

    @property
    def succeeded(self) -> bool:
        """Return whether the import job completed without failure."""
        return self.status == "completed"

    def to_receipt(self) -> ImportReceipt | None:
        """Build a typed completion receipt when the job completed."""
        if self.status != "completed":
            return None
        return ImportReceipt(
            table_name=self.table_name,
            format=self.format,
            feature_count=self.features_processed,
            schema=self.schema,
            physical_table_name=self.physical_table_name,
            connection_id=self.connection_id,
            detected_srid=self.detected_srid,
            stored_srid=self.stored_srid,
            reprojected=self.reprojected,
            repaired_geometry_count=self.repaired_features,
            service_name=self.service_name,
            published_layer_id=self.published_layer_id,
            warnings=self.warnings,
        )

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ImportJobStatus:
        """Parse an ``ImportProgress`` JSON payload."""
        d = _snake_keys(dict(data))
        published_layer_id = _opt_int(d, "published_layer_id")
        if published_layer_id is None:
            published_layer_id = _opt_int(d, "layer_id")
        return cls(
            job_id=str(d.get("job_id") or d.get("operation_id") or ""),
            status=parse_transfer_state(d.get("status")),
            table_name=str(d.get("table_name") or ""),
            format=d.get("format", ""),
            features_processed=int(d.get("features_processed") or 0),
            estimated_total_features=_opt_int(d, "estimated_total_features"),
            batches_committed=int(d.get("batches_committed") or 0),
            failed_features=int(d.get("failed_features") or 0),
            repaired_features=int(d.get("repaired_features") or 0),
            bytes_read=int(d.get("bytes_read") or 0),
            total_bytes=_opt_int(d, "total_bytes"),
            percent_complete=_opt_float(d, "percent_complete"),
            schema=_opt_str(d, "schema"),
            physical_table_name=_opt_str(d, "physical_table_name"),
            connection_id=_opt_str(d, "connection_id"),
            file_name=_opt_str(d, "file_name"),
            source_kind=str(d.get("source_kind") or "file"),
            source_url=_opt_str(d, "source_url"),
            cloud_file_id=_opt_str(d, "cloud_file_id"),
            upload_id=_opt_str(d, "upload_id"),
            detected_srid=_opt_int(d, "detected_srid"),
            source_srid=_opt_int(d, "source_srid"),
            stored_srid=_opt_int(d, "stored_srid"),
            reprojected=_parse_bool(d.get("reprojected", False)),
            service_name=_opt_str(d, "service_name"),
            published_layer_id=published_layer_id,
            started_at=_opt_str(d, "started_at"),
            completed_at=_opt_str(d, "completed_at"),
            duration=_opt_str(d, "duration"),
            error_message=_opt_str(d, "error_message"),
            error_code=_opt_str(d, "error_code"),
            warnings=_str_tuple(d.get("warnings")),
            current_phase=_opt_str(d, "current_phase"),
            operation_instance_id=_opt_str(d, "operation_instance_id"),
            correlation_id=_opt_str(d, "correlation_id"),
            audit_id=_opt_str(d, "audit_id"),
            proposal_id=_opt_str(d, "proposal_id"),
        )


@dataclass(frozen=True, slots=True)
class CancelImportJobResponse:
    """Response from ``POST /api/v1/admin/import/jobs/{jobId}/cancel``."""

    job_id: str
    message: str

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> CancelImportJobResponse:
        """Parse a ``CancelImportJobResponse`` JSON payload."""
        d = _snake_keys(dict(data))
        return cls(job_id=str(d.get("job_id") or ""), message=str(d.get("message") or ""))


@print_without_credentials
@dataclass(frozen=True, slots=True)
class DatasetImportOutcome:
    """Unified typed outcome for synchronous or asynchronous dataset imports."""

    status: TransferJobState
    job_id: str | None = None
    result: ImportResult | None = None
    background: BackgroundImportResponse | None = None
    job: ImportJobStatus | None = None
    receipt: ImportReceipt | None = None
    error_code: str | None = None
    error_message: str | None = None
    validation_errors: tuple[Mapping[str, Any], ...] = ()
    warnings: tuple[str, ...] = ()

    @property
    def is_terminal(self) -> bool:
        """Return whether the import has reached a terminal state."""
        return self.status in TERMINAL_TRANSFER_STATES

    @property
    def succeeded(self) -> bool:
        """Return whether the import completed successfully."""
        return self.status == "completed"


__all__ = [
    "DEFAULT_MAX_EXPORT_BYTES",
    "DEFAULT_POLL_INTERVAL_SECONDS",
    "DEFAULT_POLL_TIMEOUT_SECONDS",
    "TERMINAL_TRANSFER_STATES",
    "CancelImportJobResponse",
    "DatasetImportOutcome",
    "DatasetImportRequest",
    "FileImportSource",
    "ImportJobStatus",
    "ImportReceipt",
    "TransferJobState",
    "TransferPollOptions",
    "TransferRequestOptions",
    "UrlImportSource",
    "parse_transfer_state",
]
