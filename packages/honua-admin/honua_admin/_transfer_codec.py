"""Pure request builders, response parsers, and bounded stream helpers for admin transfers."""

from __future__ import annotations

import os
import shutil
import time
import uuid
from collections.abc import Mapping, Sequence
from email.message import Message
from http import HTTPStatus
from pathlib import Path
from typing import Any, BinaryIO
from urllib.parse import urlsplit

import httpx
from honua_sdk._bbox import FLAT_RULE, format_coordinate, parse_bbox
from honua_sdk._http import _is_loopback_host, join_base_path
from honua_sdk._stream_bounds import _validate_content_length_bound
from honua_sdk.errors import HonuaError, HonuaTimeoutError, HonuaTransportError
from honua_sdk.http import encode_path_segment, extract_trusted_authority

from ._export_models import (
    ExportAcceptedResponse,
    ExportJobStatus,
    LayerExportRequest,
    LayerExportResult,
)
from ._models import BackgroundImportResponse, ImportResult
from ._transfer_models import (
    DEFAULT_MAX_EXPORT_BYTES,
    DatasetImportOutcome,
    DatasetImportRequest,
    FileImportSource,
    ImportJobStatus,
    ImportReceipt,
    UrlImportSource,
)

IMPORT_UPLOAD_URL_PATH = "/api/v1/admin/import/upload-url"
IMPORT_JOB_PATH = "/api/v1/admin/import/jobs/{job_id}"
IMPORT_JOB_CANCEL_PATH = "/api/v1/admin/import/jobs/{job_id}/cancel"
LAYER_EXPORT_PATH = "/api/v1/admin/services/{service_name}/layers/{layer_index}/export"
OPERATION_STATUS_PATH = "/api/v1/admin/operations/{operation_id}"
MAX_ACCEPTED_BODY_BYTES = 65_536


def require_non_empty_id(value: str, label: str) -> str:
    """Validate and trim a non-empty identifier string."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string.")
    return value.strip()


def import_job_path(job_id: str) -> str:
    """Return the path for ``GET /api/v1/admin/import/jobs/{jobId}``."""
    return IMPORT_JOB_PATH.format(job_id=encode_path_segment(require_non_empty_id(job_id, "job_id")))


def import_job_cancel_path(job_id: str) -> str:
    """Return the path for ``POST /api/v1/admin/import/jobs/{jobId}/cancel``."""
    return IMPORT_JOB_CANCEL_PATH.format(job_id=encode_path_segment(require_non_empty_id(job_id, "job_id")))


def operation_status_path(operation_id: str) -> str:
    """Return the path for ``GET /api/v1/admin/operations/{operationId}``."""
    encoded = encode_path_segment(require_non_empty_id(operation_id, "operation_id"))
    return OPERATION_STATUS_PATH.format(operation_id=encoded)


def read_file_import_source(source: FileImportSource) -> tuple[str, bytes, str]:
    """Resolve a :class:`FileImportSource` into ``(filename, content_bytes, content_type)``."""
    raw_file = source.file
    filename = source.filename
    if isinstance(raw_file, (Path, str)):
        path = Path(raw_file)
        filename = filename if filename is not None else path.name
        content = path.read_bytes()
    elif isinstance(raw_file, bytes):
        content = raw_file
    else:
        content = raw_file.read()
        if not isinstance(content, bytes):
            raise TypeError("file must contain binary bytes.")
    if not filename or not filename.strip():
        raise ValueError("filename must not be empty.")
    if not content:
        raise ValueError("file is empty or the stream is exhausted.")
    return filename.strip(), content, source.content_type


def build_multipart_import_fields(request: DatasetImportRequest) -> dict[str, str]:
    """Build multipart form fields matching ``ImportEndpoints.ParseMultipartImportUploadAsync``."""
    optional_fields: tuple[tuple[str, Any], ...] = (
        ("TargetSchema", request.target_schema),
        ("UploadId", request.upload_id),
        ("SourceSrid", request.source_srid),
        ("SourceLayer", request.source_layer),
        ("TargetSrid", request.target_srid),
        ("DatumTransformationWkid", request.datum_transformation_wkid),
        ("DatumTransformationName", request.datum_transformation_name),
        ("CoordinateEpoch", request.coordinate_epoch),
        ("LoadMode", "Replace" if request.overwrite_existing else None),
        ("ForceBackground", "true" if request.force_background else None),
        ("TrackProgress", "true" if request.track_progress else None),
    )
    fields: dict[str, str] = {"TableName": request.table_name.strip()}
    for key, value in optional_fields:
        if value is None:
            continue
        text = str(value).strip()
        if text:
            fields[key] = text
    return fields


def build_url_import_payload(request: DatasetImportRequest) -> dict[str, Any]:
    """Build camelCase JSON body matching ``ImportUrlImportRequest``."""
    if not isinstance(request.source, UrlImportSource):
        raise TypeError("URL import requires a UrlImportSource.")
    for name, value in (("source_layer", request.source_layer), ("upload_id", request.upload_id)):
        if value is not None and value.strip():
            raise ValueError(f"The server does not accept {name} for a URL import. Use a FileImportSource.")
    payload: dict[str, Any] = {
        "sourceUrl": request.source.source_url.strip(),
        "tableName": request.table_name.strip(),
    }
    optional_pairs: tuple[tuple[str, Any], ...] = (
        ("fileName", request.source.filename),
        ("targetSchema", request.target_schema),
        ("sourceSrid", request.source_srid),
        ("datumTransformationWkid", request.datum_transformation_wkid),
        ("datumTransformationName", request.datum_transformation_name),
        ("coordinateEpoch", request.coordinate_epoch),
        ("targetSrid", request.target_srid),
    )
    for key, value in optional_pairs:
        if value is not None:
            payload[key] = value
    if request.overwrite_existing:
        payload["loadMode"] = "Replace"
    if request.force_background:
        payload["forceBackground"] = True
    if request.track_progress:
        payload["trackProgress"] = True
    return payload


def receipt_from_import_result(result: ImportResult) -> ImportReceipt | None:
    """Create a completion receipt from a synchronous :class:`ImportResult`."""
    if not result.success:
        return None
    return ImportReceipt(
        table_name=result.table_name,
        format=result.format,
        feature_count=result.feature_count,
        schema=result.schema,
        physical_table_name=result.physical_table_name,
        detected_srid=result.detected_srid,
        repaired_geometry_count=result.repaired_geometry_count,
        warnings=tuple(result.warnings),
    )


def parse_import_response(status_code: int, payload: Any) -> DatasetImportOutcome:
    """Convert an HTTP 200 or 202 import response payload into :class:`DatasetImportOutcome`."""
    if not isinstance(payload, Mapping):
        raise HonuaError(f"Expected JSON object in import response, got {type(payload).__name__}.")
    data = dict(payload)
    if status_code == HTTPStatus.ACCEPTED:
        background = BackgroundImportResponse.from_dict(data)
        return DatasetImportOutcome(status="queued", job_id=background.job_id, background=background)
    result = ImportResult.from_dict(data)
    return DatasetImportOutcome(
        status="completed" if result.success else "failed",
        result=result,
        receipt=receipt_from_import_result(result),
        error_code=result.error_code,
        error_message=result.error_message,
        validation_errors=tuple(result.validation_errors),
        warnings=tuple(result.warnings),
    )


def outcome_from_import_job(
    job: ImportJobStatus,
    background: BackgroundImportResponse | None = None,
) -> DatasetImportOutcome:
    """Build a :class:`DatasetImportOutcome` from a polled :class:`ImportJobStatus`."""
    return DatasetImportOutcome(
        status=job.status,
        job_id=job.job_id,
        background=background,
        job=job,
        receipt=job.to_receipt(),
        error_code=job.error_code,
        error_message=job.error_message,
        warnings=job.warnings,
    )


def _export_bbox(bbox: str | Sequence[float]) -> str:
    coordinates = parse_bbox(bbox, FLAT_RULE)
    xmin, ymin, xmax, ymax = coordinates
    if xmin >= xmax or ymin >= ymax:
        raise ValueError("bbox requires xmin < xmax and ymin < ymax.")
    return ",".join(format_coordinate(value) for value in coordinates)


def _format_out_fields(out_fields: str | Sequence[str]) -> str | None:
    if isinstance(out_fields, str):
        trimmed = out_fields.strip()
        return trimmed or None
    names = [name.strip() for name in out_fields if isinstance(name, str) and name.strip()]
    return ",".join(names) if names else None


def build_layer_export_path_and_params(request: LayerExportRequest) -> tuple[str, dict[str, str]]:
    """Build the path and query dictionary for ``ExportEndpoints.HandleExport``."""
    path = LAYER_EXPORT_PATH.format(
        service_name=encode_path_segment(request.service_name.strip()),
        layer_index=request.layer_index,
    )
    params: dict[str, str] = {"format": request.format.strip()}
    if request.where is not None and request.where.strip():
        params["where"] = request.where.strip()
    if request.bbox is not None:
        params["bbox"] = _export_bbox(request.bbox)
    if request.out_fields is not None:
        formatted = _format_out_fields(request.out_fields)
        if formatted is not None:
            params["outFields"] = formatted
    if request.out_sr is not None:
        if isinstance(request.out_sr, bool):
            raise ValueError("out_sr must be an integer SRID.")
        params["outSR"] = str(request.out_sr)
    return path, params


def parse_content_disposition_filename(header: str | None) -> str | None:
    """Extract the sanitized basename from a ``Content-Disposition`` header."""
    if not header:
        return None
    msg = Message()
    msg["Content-Disposition"] = header
    filename = msg.get_filename()
    if not filename:
        return None
    name = Path(filename).name.strip()
    return name or None


def _under_base_path(reference: str, path: str, base_url: httpx.URL) -> str:
    prefix = base_url.path.rstrip("/")
    if not path.startswith("/") or path == prefix or path.startswith(f"{prefix}/"):
        return reference
    return join_base_path(base_url, reference)


def resolve_export_download_url(
    download_url: str,
    base_url: httpx.URL,
    approved_origins: tuple[str, ...] | None = None,
) -> tuple[httpx.URL, bool]:
    """Validate an export ``download_url`` and return ``(resolved_url, is_same_origin)``."""
    raw = require_non_empty_id(download_url, "download_url")
    parsed = urlsplit(raw)
    if parsed.netloc and not parsed.scheme:
        raise HonuaError("Refusing protocol-relative export download URL.")
    if not parsed.scheme:
        return base_url.join(_under_base_path(raw, parsed.path, base_url)), True
    target = httpx.URL(raw)
    if target.scheme not in ("http", "https") or not target.host:
        raise HonuaError(f"Unsupported export download URL scheme: {target.scheme!r}.")
    target_auth = extract_trusted_authority(target)
    base_auth = extract_trusted_authority(base_url)
    if target_auth == base_auth:
        return target, True
    if target.scheme != "https" and not _is_loopback_host(target.host):
        raise HonuaError("Refusing insecure non-loopback off-origin export download URL.")
    if approved_origins is not None:
        allowed = {extract_trusted_authority(httpx.URL(origin)) for origin in approved_origins}
        if target_auth not in allowed:
            raise HonuaError(f"Export download origin {target.host!r} is not in approved_download_origins.")
    return target, False


def poll_deadline(timeout: float | None) -> float | None:
    """Compute a monotonic deadline for polling loops."""
    return None if timeout is None else time.monotonic() + timeout


def next_poll_delay(deadline: float | None, poll_interval: float, context: str) -> float:
    """Return seconds to sleep before the next poll or raise :class:`HonuaTimeoutError`."""
    if deadline is None:
        return poll_interval
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise HonuaTimeoutError(f"Timed out waiting for {context}.")
    return min(poll_interval, remaining)


def reject_export_redirect(response: httpx.Response) -> None:
    """Refuse HTTP redirects on export downloads."""
    if response.is_redirect:
        raise HonuaError(f"Refusing redirect ({response.status_code}) during export download.")


def check_export_content_length(response: httpx.Response, max_bytes: int) -> None:
    """Enforce declared ``Content-Length`` bounds before streaming."""
    _validate_content_length_bound(response, max_bytes)


def check_export_is_complete(response: httpx.Response, bytes_written: int) -> None:
    """Refuse a body shorter or longer than its declared ``Content-Length``."""
    declared = response.headers.get("content-length", "").strip()
    if not declared.isdecimal() or response.headers.get("content-encoding", "identity").lower() != "identity":
        return
    if bytes_written != int(declared):
        raise HonuaTransportError(f"The export stopped after {bytes_written} of {declared} bytes.")


class ExportStreamSink:
    """Bounded sink that streams chunks to a file path, binary stream, or memory buffer.

    A file path receives the export only when the ``with`` block succeeds. Until
    then the bytes are in a temporary file beside it, and a file that was already
    there is unchanged.
    """

    def __init__(
        self,
        destination: Path | str | BinaryIO | None,
        max_bytes: int = DEFAULT_MAX_EXPORT_BYTES,
    ) -> None:
        if isinstance(max_bytes, bool) or max_bytes < 1:
            raise ValueError("max_bytes must be a positive integer.")
        self._destination = destination
        self._max_bytes = max_bytes
        self._path: Path | None = Path(destination) if isinstance(destination, (Path, str)) else None
        self._partial_path: Path | None = None
        self._owned_file: BinaryIO | None = None
        self._buffer: bytearray | None = bytearray() if destination is None else None
        self.bytes_written = 0

    def __enter__(self) -> ExportStreamSink:
        if self._path is not None:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            if self._path.exists() and not self._path.is_file():
                self._owned_file = self._path.open("wb")
            else:
                target = self._path.resolve()
                self._partial_path = target.with_name(f".{uuid.uuid4().hex}.part")
                self._owned_file = self._partial_path.open("xb")
        return self

    def write(self, chunk: bytes) -> None:
        """Write one chunk while enforcing ``max_bytes``."""
        if not chunk:
            return
        if self.bytes_written + len(chunk) > self._max_bytes:
            raise HonuaError(f"Export exceeded {self._max_bytes}-byte limit.")
        if self._owned_file is not None:
            self._owned_file.write(chunk)
        elif self._buffer is not None:
            self._buffer.extend(chunk)
        elif self._destination is not None and not isinstance(self._destination, (Path, str)):
            self._destination.write(chunk)
        self.bytes_written += len(chunk)

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        if self._owned_file is None:
            return
        try:
            self._owned_file.close()
            if exc_type is None:
                self._replace_destination()
        finally:
            if self._partial_path is not None:
                self._partial_path.unlink(missing_ok=True)

    def _replace_destination(self) -> None:
        if self._partial_path is None or self._path is None:
            return
        target = self._path.resolve()
        if target.exists():
            shutil.copymode(target, self._partial_path)
        os.replace(self._partial_path, target)

    def build_result(
        self,
        headers: Mapping[str, str],
        metadata: tuple[ExportAcceptedResponse | None, ExportJobStatus | None, str | None] = (None, None, None),
    ) -> LayerExportResult:
        """Assemble the completed :class:`LayerExportResult`."""
        accepted, job, download_url = metadata
        return LayerExportResult(
            status="completed",
            content=bytes(self._buffer) if self._buffer is not None else None,
            destination=self._path,
            bytes_written=self.bytes_written,
            content_type=headers.get("content-type"),
            filename=parse_content_disposition_filename(headers.get("content-disposition")),
            accepted=accepted,
            job=job,
            download_url=download_url,
            warnings=job.warnings if job is not None else (),
        )
