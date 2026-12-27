"""Typed models for admin layer export operations."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, BinaryIO

import httpx
from honua_sdk._masked_printing import print_without_credentials
from honua_sdk.errors import HonuaResponseError
from honua_sdk.http import apply_call_options, merge_request_headers

from ._models import _snake_keys
from ._transfer_models import (
    DEFAULT_MAX_EXPORT_BYTES,
    TERMINAL_TRANSFER_STATES,
    TransferJobState,
    TransferRequestOptions,
    _opt_float,
    _opt_int,
    _opt_str,
    _str_tuple,
    parse_transfer_state,
)


@print_without_credentials
@dataclass(frozen=True, slots=True)
class LayerExportRequest:
    """Parameters for ``GET /api/v1/admin/services/{serviceName}/layers/{layerIndex}/export``."""

    service_name: str
    layer_index: int
    format: str
    where: str | None = None
    bbox: str | tuple[float, float, float, float] | None = None
    out_fields: str | Sequence[str] | None = None
    out_sr: int | None = None
    destination: Path | str | BinaryIO | None = None
    max_bytes: int = DEFAULT_MAX_EXPORT_BYTES

    def __post_init__(self) -> None:
        if not isinstance(self.service_name, str) or not self.service_name.strip():
            raise ValueError("service_name must be a non-empty string.")
        if isinstance(self.layer_index, bool) or not isinstance(self.layer_index, int) or self.layer_index < 0:
            raise ValueError("layer_index must be a non-negative integer.")
        if not isinstance(self.format, str) or not self.format.strip():
            raise ValueError("format must be a non-empty string.")
        if isinstance(self.max_bytes, bool) or not isinstance(self.max_bytes, int) or self.max_bytes < 1:
            raise ValueError("max_bytes must be a positive integer.")


@print_without_credentials
@dataclass(frozen=True, slots=True)
class ExportAcceptedResponse:
    """HTTP 202 payload returned when a large layer export is queued asynchronously."""

    operation_id: str
    message: str
    total_features: int
    status_url: str

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ExportAcceptedResponse:
        """Parse an ``ExportAcceptedResponse`` JSON payload."""
        d = _snake_keys(dict(data))
        return cls(
            operation_id=str(d.get("operation_id") or d.get("job_id") or ""),
            message=str(d.get("message") or ""),
            total_features=int(d.get("total_features") or 0),
            status_url=str(d.get("status_url") or ""),
        )


@print_without_credentials
@dataclass(frozen=True, slots=True)
class ExportJobStatus:
    """Status snapshot returned by ``GET /api/v1/admin/operations/{operationId}`` for exports."""

    job_id: str
    status: TransferJobState
    format: str = ""
    service_name: str = ""
    service_layer_index: int | None = None
    total_features: int = 0
    processed_features: int = 0
    output_size_bytes: int = 0
    download_url: str | None = None
    percent_complete: float | None = None
    started_at: str | None = None
    completed_at: str | None = None
    duration: str | None = None
    error_message: str | None = None
    warnings: tuple[str, ...] = ()
    current_phase: str | None = None

    @property
    def is_terminal(self) -> bool:
        """Return whether the export job has reached a terminal state."""
        return self.status in TERMINAL_TRANSFER_STATES

    @property
    def succeeded(self) -> bool:
        """Return whether the export job completed without failure."""
        return self.status == "completed"

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ExportJobStatus:
        """Parse an ``ExportProgress`` JSON payload."""
        d = _snake_keys(dict(data))
        return cls(
            job_id=str(d.get("job_id") or d.get("operation_id") or ""),
            status=parse_transfer_state(d.get("status")),
            format=str(d.get("format") or ""),
            service_name=str(d.get("service_name") or ""),
            service_layer_index=_opt_int(d, "service_layer_index"),
            total_features=int(d.get("total_features") or 0),
            processed_features=int(d.get("processed_features") or 0),
            output_size_bytes=int(d.get("output_size_bytes") or 0),
            download_url=_opt_str(d, "download_url"),
            percent_complete=_opt_float(d, "percent_complete"),
            started_at=_opt_str(d, "started_at"),
            completed_at=_opt_str(d, "completed_at"),
            duration=_opt_str(d, "duration"),
            error_message=_opt_str(d, "error_message"),
            warnings=_str_tuple(d.get("warnings")),
            current_phase=_opt_str(d, "current_phase"),
        )


@print_without_credentials
@dataclass(frozen=True, slots=True)
class LayerExportResult:
    """Unified typed result for synchronous streamed or asynchronous layer exports."""

    status: TransferJobState
    content: bytes | None = None
    destination: Path | None = None
    bytes_written: int = 0
    content_type: str | None = None
    filename: str | None = None
    accepted: ExportAcceptedResponse | None = None
    job: ExportJobStatus | None = None
    download_url: str | None = None
    error_message: str | None = None
    warnings: tuple[str, ...] = ()

    @property
    def is_terminal(self) -> bool:
        """Return whether the export has reached a terminal state."""
        return self.status in TERMINAL_TRANSFER_STATES

    @property
    def succeeded(self) -> bool:
        """Return whether the export completed successfully."""
        return self.status == "completed"


@print_without_credentials
@dataclass(frozen=True, slots=True)
class ExportStreamMetadata:
    """Async job metadata attached to a streamed export result."""

    accepted: ExportAcceptedResponse | None = None
    job: ExportJobStatus | None = None
    download_url: str | None = None


@print_without_credentials
@dataclass(frozen=True, slots=True)
class StreamRequestConfig:
    """Per-call options and owning admin client for a same-origin export stream."""

    options: TransferRequestOptions | None
    client: object


@print_without_credentials
@dataclass(frozen=True, slots=True)
class StreamTarget:
    """Destination, byte ceiling, and async metadata for a streamed export."""

    destination: Path | str | BinaryIO | None = None
    max_bytes: int = DEFAULT_MAX_EXPORT_BYTES
    metadata: ExportStreamMetadata = field(default_factory=ExportStreamMetadata)


def transfer_request_kwargs(options: TransferRequestOptions | None) -> dict[str, Any]:
    """Extract optional timeout and extra headers for admin JSON requests."""
    if options is None:
        return {}
    return {"timeout": options.timeout, "extra_headers": options.extra_headers}


def require_json_object(payload: Any, label: str, *, status_code: int = 200) -> Mapping[str, Any]:
    """Ensure a decoded response payload is a JSON object."""
    if not isinstance(payload, Mapping):
        message = f"Expected JSON object in {label} response, got {type(payload).__name__}."
        raise HonuaResponseError(status_code, message, body=payload)
    return payload


def build_same_origin_stream_kwargs(
    url: httpx.URL,
    params: Mapping[str, str] | None,
    config: StreamRequestConfig,
) -> dict[str, Any]:
    """Assemble ``httpx`` stream kwargs from the call options and owning client in *config*."""
    options = config.options
    extra_headers = options.extra_headers if options is not None else None
    timeout = options.timeout if options is not None else None
    kwargs: dict[str, Any] = {
        "method": "GET",
        "url": url,
        "params": params,
        "headers": merge_request_headers(None, extra_headers, None),
        "follow_redirects": False,
    }
    apply_call_options(kwargs, config.client, timeout)
    return kwargs
