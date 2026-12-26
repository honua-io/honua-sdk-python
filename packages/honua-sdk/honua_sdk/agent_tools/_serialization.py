"""Deterministic JSON envelopes, response serializers, and error receipt mapping."""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any
from uuid import uuid4

from honua_sdk._masked_printing import print_without_credentials
from honua_sdk._redaction import redact_text
from honua_sdk.errors import (
    FailureKind,
    HonuaCapabilityNotSupportedError,
    HonuaError,
    HonuaTimeoutError,
    HonuaTransportError,
    TerminalFailureReceipt,
)
from honua_sdk.geoprocessing import GeoprocessingJob, GeoprocessingTimeoutError, SubmissionOptions
from honua_sdk.models import LayerSchema, Pagination, Query, QueryFeature, Result

from ._safety import AgentSafetyViolation

DEFAULT_JOB_WAIT_SECONDS = 120.0
DEFAULT_QUERY_LIMIT = 50
_BBOX_LENGTH = 4
_SUMMARY_MAX_CHARS = 160
_GUIDANCE_BY_KIND: Mapping[FailureKind, str] = {
    FailureKind.AUTHENTICATION: "Provide valid credentials or refresh the authentication token before retrying.",
    FailureKind.AUTHORIZATION: "Verify the caller has permission for this service, layer, or admin operation.",
    FailureKind.NOT_FOUND: "Verify the service_id, layer_id, scene_id, or process_id using a discovery tool first.",
    FailureKind.VALIDATION: "Inspect the error message and field_errors, then adjust arguments to match the schema.",
    FailureKind.CONFLICT: "Refresh the target resource state or supply a unique idempotency key before retrying.",
    FailureKind.THROTTLED: "Wait for retry_after_seconds before retrying or reduce request frequency.",
    FailureKind.UNAVAILABLE: "The server is temporarily unavailable; retry with backoff if retryable is true.",
    FailureKind.UNKNOWN: "Inspect the error code and correlation_id, or verify parameters before retrying.",
}


class UnconfirmedSubmissionError(HonuaError):
    """A job was submitted, but no answer says whether it exists."""

    def __init__(self, cause: Exception, idempotency_key: str) -> None:
        self.cause = cause
        self.idempotency_key = idempotency_key
        super().__init__(str(cause))

    @property
    def guidance(self) -> str:
        """What the agent does next."""
        return (
            "The job may be running. To get its job_id, call honua_gp_execute again with the same process_id, inputs, "
            f"and idempotency_key {self.idempotency_key!r}. This does not start a second job. "
            "If it keeps failing, ask a person before you leave idempotency_key out, because that submits a new job."
        )


@print_without_credentials
@dataclass(frozen=True, slots=True)
class DispatchOutcome:
    """Internal result returned by a single tool handler before response budgeting.

    ``without_result`` is what a call that has already taken effect reports when its result is over the size limit.
    """

    data: Any
    shortened_to: int | None = None
    without_result: Mapping[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class RowLimit:
    """The number of rows that a call asked for, and the number that it was allowed."""

    requested: int | None
    applied: int
    offset: int = 0

    def when_lowered(self) -> int | None:
        """Return the applied limit when it replaced a higher requested one."""
        return self.applied if self.requested is not None and self.requested > self.applied else None

    def when_more_rows_exist(self, returned: int) -> int | None:
        """Return the applied limit unless the caller got every row that it asked for."""
        return self.applied if self.requested is None or returned < self.requested else None


@print_without_credentials
@dataclass(frozen=True, slots=True)
class ToolErrorDetail:
    """Machine-readable error envelope returned inside :class:`ToolResult`."""

    code: str
    kind: str
    message: str
    retryable: bool
    guidance: str
    transport_status: int | None = None
    retry_after_seconds: float | None = None
    correlation_id: str | None = None
    field_errors: tuple[dict[str, Any], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        """Serialize this error detail into a JSON-compatible dictionary."""
        payload: dict[str, Any] = {
            "code": self.code,
            "kind": self.kind,
            "message": self.message,
            "retryable": self.retryable,
            "guidance": self.guidance,
        }
        if self.transport_status is not None:
            payload["transport_status"] = self.transport_status
        if self.retry_after_seconds is not None:
            payload["retry_after_seconds"] = self.retry_after_seconds
        if self.correlation_id is not None:
            payload["correlation_id"] = self.correlation_id
        if self.field_errors:
            payload["field_errors"] = list(self.field_errors)
        return payload


@print_without_credentials
@dataclass(frozen=True, slots=True)
class ToolResult:
    """Deterministic JSON-serializable envelope returned by every toolkit invocation."""

    tool: str
    ok: bool
    data: Any = None
    error: ToolErrorDetail | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Serialize this tool result into a JSON-compatible dictionary."""
        payload: dict[str, Any] = {"tool": self.tool, "ok": self.ok}
        if self.ok:
            payload["data"] = self.data
        if self.error is not None:
            payload["error"] = self.error.to_dict()
        if self.metadata:
            payload["metadata"] = dict(self.metadata)
        return payload

    def to_json(self) -> str:
        """Encode this tool result as deterministic JSON."""
        return json.dumps(self.to_dict(), sort_keys=True, ensure_ascii=False)


def _serialize_receipt(receipt: TerminalFailureReceipt, message: str) -> ToolErrorDetail:
    serialized_fields = tuple(
        {
            key: redact_text(value) if isinstance(value, str) else value
            for key, value in (
                ("code", item.code),
                ("severity", item.severity),
                ("path", item.path),
                ("field_id", item.field_id),
                ("item_index", item.item_index),
                ("message", item.message),
            )
            if value is not None
        }
        for item in receipt.field_errors
    )
    return ToolErrorDetail(
        code=receipt.code,
        kind=receipt.kind.value,
        message=redact_text(message),
        retryable=receipt.retryable,
        guidance=_GUIDANCE_BY_KIND.get(receipt.kind, _GUIDANCE_BY_KIND[FailureKind.UNKNOWN]),
        transport_status=receipt.transport_status,
        retry_after_seconds=receipt.retry_after_seconds,
        correlation_id=receipt.correlation_id,
        field_errors=serialized_fields,
    )


def _serialize_non_receipt_error(exc: BaseException) -> ToolErrorDetail:
    scrubbed = redact_text(str(exc))
    if isinstance(exc, HonuaTimeoutError | TimeoutError):
        return ToolErrorDetail(
            code="request_timeout",
            kind=FailureKind.UNAVAILABLE.value,
            message=scrubbed or "Request timed out.",
            retryable=True,
            guidance="Retry with a smaller limit, narrower filter, or longer timeout_seconds.",
        )
    if isinstance(exc, HonuaTransportError | OSError):
        return ToolErrorDetail(
            code="transport_error",
            kind=FailureKind.UNAVAILABLE.value,
            message=scrubbed or "Network transport failure.",
            retryable=True,
            guidance="Check server connectivity and retry with backoff.",
        )
    if isinstance(exc, HonuaCapabilityNotSupportedError):
        return ToolErrorDetail(
            code="capability_not_supported",
            kind=FailureKind.VALIDATION.value,
            message=scrubbed,
            retryable=False,
            guidance="Inspect available capabilities before calling this operation.",
        )
    if isinstance(exc, KeyError):
        tool_ref = exc.args[0] if exc.args else exc
        return ToolErrorDetail(
            code="unknown_tool",
            kind=FailureKind.NOT_FOUND.value,
            message=redact_text(f"Unknown tool: {tool_ref}."),
            retryable=False,
            guidance="Call list_tools() to inspect registered tool names.",
        )
    if isinstance(exc, ValueError | TypeError):
        return ToolErrorDetail(
            code="invalid_arguments",
            kind=FailureKind.VALIDATION.value,
            message=scrubbed,
            retryable=False,
            guidance="Check required arguments and value types against the tool JSON Schema.",
        )
    return ToolErrorDetail(
        code="honua_error",
        kind=FailureKind.UNKNOWN.value,
        message=scrubbed or type(exc).__name__,
        retryable=False,
        guidance=_GUIDANCE_BY_KIND[FailureKind.UNKNOWN],
    )


def serialize_error(exc: BaseException) -> ToolErrorDetail:
    """Convert any SDK, safety, or validation exception into a structured :class:`ToolErrorDetail`."""
    if isinstance(exc, AgentSafetyViolation):
        return ToolErrorDetail(
            code=exc.code,
            kind="safety",
            message=redact_text(exc.message),
            retryable=exc.retryable,
            guidance=redact_text(exc.guidance),
        )
    if isinstance(exc, GeoprocessingTimeoutError):
        return ToolErrorDetail(
            code="job_still_running",
            kind=FailureKind.UNAVAILABLE.value,
            message=redact_text(str(exc)),
            retryable=False,
            guidance=redact_text(_advise_job_check(exc.job_id)),
        )
    if isinstance(exc, UnconfirmedSubmissionError):
        return replace(serialize_error(exc.cause), retryable=True, guidance=exc.guidance)
    receipt = getattr(exc, "receipt", None)
    if isinstance(receipt, TerminalFailureReceipt):
        return _serialize_receipt(receipt, str(exc))
    return _serialize_non_receipt_error(exc)


def _advise_job_check(job_id: str) -> str:
    return f"Call honua_gp_get_job with job_id {job_id!r} to check this job again. Do not submit it a second time."


def serialize_job(job: GeoprocessingJob) -> dict[str, Any]:
    """Serialize what identifies a job and its last known status."""
    return {"job_id": job.job_id, "status": job.status, "process_id": job.process_id}


def serialize_unfinished_job(job: GeoprocessingJob, reason: str) -> DispatchOutcome:
    """Report a submitted job without its outputs, why they are missing, and how to get them."""
    data = {**serialize_job(job), "detail": redact_text(reason), "next_step": _advise_job_check(job.job_id)}
    return DispatchOutcome(data=data)


def serialize_finished_job(job: GeoprocessingJob, results: Mapping[str, Any]) -> DispatchOutcome:
    """Report a finished job with its outputs, or without them when they are over the size limit."""
    omitted = {
        "detail": "The job finished. Its results are over the size limit of this tool, so they are left out.",
        "next_step": f"Do not submit the job again. Read the results of job {job.job_id!r} with the SDK, or pass its "
        "output to another process.",
    }
    identity = serialize_job(job)
    return DispatchOutcome(data={**identity, "results": results}, without_result={**identity, **omitted})


def _iso_or_none(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def serialize_scene_summary(scene: Any) -> dict[str, Any]:
    """Serialize a ``HonuaSceneSummary`` into a JSON-compatible dictionary."""
    return {
        "id": scene.id,
        "name": scene.name,
        "description": scene.description,
        "capabilities": list(scene.capabilities),
        "attribution": list(scene.attribution),
        "serving_format": scene.serving_format,
        "content_kind": scene.content_kind,
        "updated_at": _iso_or_none(scene.updated_at),
    }


def serialize_scene_resolution(resolution: Any) -> dict[str, Any]:
    """Serialize a ``HonuaSceneResolution`` into a JSON-compatible dictionary."""
    endpoints = [
        {
            "kind": ep.kind,
            "format": ep.format,
            "url": ep.url,
            "media_type": ep.media_type,
            "requires_authentication": ep.requires_authentication,
            "access_mode": ep.access.mode if ep.access is not None else None,
        }
        for ep in resolution.endpoints
    ]
    return {
        "scene_id": resolution.scene_id,
        "tileset_url": resolution.tileset_url,
        "terrain_url": resolution.terrain_url,
        "capabilities": list(resolution.capabilities),
        "serving_format": resolution.serving_format,
        "content_kind": resolution.content_kind,
        "expires_at": _iso_or_none(resolution.expires_at),
        "endpoints": endpoints,
    }


def serialize_search_result(page: Any, limit: RowLimit) -> DispatchOutcome:
    """Serialize a sharing search page and enforce the applied row limit."""
    items = list(page.results)
    bounded = items[: limit.applied]
    has_more = len(items) > len(bounded) or page.next_start > 0
    payload = {
        "query": page.query,
        "total": page.total,
        "start": page.start,
        "num": len(bounded),
        "next_start": page.next_start,
        "results": [
            {
                "id": item.id,
                "title": item.title,
                "type": item.type,
                "owner": item.owner,
                "access": item.access,
                "url": item.url,
                "snippet": item.snippet,
                "tags": list(item.tags),
            }
            for item in bounded
        ],
    }
    shortened_to = limit.when_more_rows_exist(len(bounded)) if has_more else limit.when_lowered()
    return DispatchOutcome(data=payload, shortened_to=shortened_to)


def require_str(args: Mapping[str, Any], key: str) -> str:
    """Extract a required non-empty string argument."""
    value = args.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Argument {key!r} must be a non-empty string.")
    return value


def require_int(args: Mapping[str, Any], key: str) -> int:
    """Extract a required integer argument (excluding booleans)."""
    value = args.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"Argument {key!r} must be an integer.")
    return value


def optional_str_list(args: Mapping[str, Any], key: str) -> list[str] | None:
    """Extract an optional list of strings argument."""
    value = args.get(key)
    if value is None:
        return None
    if not isinstance(value, Sequence) or isinstance(value, str | bytes):
        raise ValueError(f"Argument {key!r} must be a list of strings.")
    if not all(isinstance(item, str) for item in value):
        raise ValueError(f"Argument {key!r} must contain only strings.")
    return list(value)


def optional_positive_int(args: Mapping[str, Any], key: str, default: int) -> int:
    """Extract an optional integer >= 1 argument (falling back to *default* when omitted or None)."""
    value = args.get(key)
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"Argument {key!r} must be an integer >= 1.")
    return value


def optional_positive_finite_float(args: Mapping[str, Any], key: str, default: float) -> float:
    """Extract an optional finite float > 0 argument (falling back to *default* when omitted or None)."""
    value = args.get(key)
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError(f"Argument {key!r} must be a positive finite number.")
    parsed = float(value)
    if not math.isfinite(parsed) or parsed <= 0.0:
        raise ValueError(f"Argument {key!r} must be a positive finite number.")
    return parsed


def optional_bbox(args: Mapping[str, Any]) -> tuple[float, float, float, float] | None:
    """Extract an optional 4-number finite bounding box ``[min_x, min_y, max_x, max_y]``."""
    raw = args.get("bbox")
    if raw is None:
        return None
    if not isinstance(raw, Sequence) or isinstance(raw, str | bytes) or len(raw) != _BBOX_LENGTH:
        raise ValueError("Argument 'bbox' must be a list of 4 finite numbers.")
    coords: list[float] = []
    for item in raw:
        if isinstance(item, bool) or not isinstance(item, int | float) or not math.isfinite(float(item)):
            raise ValueError("Argument 'bbox' must be a list of 4 finite numbers.")
        coords.append(float(item))
    return (coords[0], coords[1], coords[2], coords[3])


def compact_process_list(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Summarize a process catalog to id, title, and one-line purpose."""
    raw_items = payload.get("processes")
    summaries: list[dict[str, Any]] = []
    if isinstance(raw_items, Sequence) and not isinstance(raw_items, str | bytes):
        for entry in raw_items:
            if not isinstance(entry, Mapping):
                continue
            item: dict[str, Any] = {"id": entry.get("id")}
            title = entry.get("title")
            if isinstance(title, str) and title.strip():
                item["title"] = title.strip()
            description = entry.get("description")
            if isinstance(description, str) and description.strip():
                first_line = description.strip().splitlines()[0].strip()
                item["summary"] = first_line[:_SUMMARY_MAX_CHARS]
            summaries.append(item)
    return {"processes": summaries, "count": len(summaries)}


def build_source_query_args(args: Mapping[str, Any], max_features: int) -> tuple[str, int, Query, int]:
    """Parse ``honua_query_features`` arguments into a canonical :class:`Query` and cap."""
    service_id = require_str(args, "service_id")
    layer_id = require_int(args, "layer_id")
    raw_where = args.get("where")
    where = "1=1" if raw_where is None else str(raw_where)
    fields = optional_str_list(args, "out_fields") or ["*"]
    include_geometry = bool(args.get("return_geometry", False))
    requested_limit = optional_positive_int(args, "limit", min(DEFAULT_QUERY_LIMIT, max_features))
    effective_limit = min(requested_limit, max_features)
    offset = require_int(args, "offset") if args.get("offset") is not None else None
    crs = require_int(args, "out_sr") if args.get("out_sr") is not None else None
    query = Query(
        where=where,
        fields=fields,
        order_by=optional_str_list(args, "order_by"),
        bbox=optional_bbox(args),
        include_geometry=include_geometry,
        crs=crs,
        pagination=Pagination(
            limit=effective_limit + 1,
            page_size=effective_limit + 1,
            offset=offset,
        ),
    )
    return service_id, layer_id, query, effective_limit


def _serialize_query_feature(feature: QueryFeature) -> dict[str, Any]:
    item: dict[str, Any] = {"attributes": dict(feature.properties)}
    if feature.id is not None:
        item["id"] = feature.id
    if feature.geometry is not None:
        item["geometry"] = feature.geometry
    return item


def serialize_query_result(result: Result[QueryFeature], limit: RowLimit) -> DispatchOutcome:
    """Serialize a canonical :class:`Result` with returned count and next offset."""
    bounded = result.features[: limit.applied]
    has_more = len(result.features) > len(bounded) or bool(result.exceeded_transfer_limit)
    payload: dict[str, Any] = {
        "features": [_serialize_query_feature(feat) for feat in bounded],
        "protocol": result.protocol,
        "returned_count": len(bounded),
        "exceededTransferLimit": has_more,
        "next_offset": (limit.offset + len(bounded)) if has_more else None,
    }
    if isinstance(result.total_count, int) and not isinstance(result.total_count, bool):
        payload["total_count"] = result.total_count
    shortened_to = limit.when_more_rows_exist(len(bounded)) if has_more else limit.when_lowered()
    return DispatchOutcome(data=payload, shortened_to=shortened_to)


def serialize_layer_schema(schema: LayerSchema) -> dict[str, Any]:
    """Serialize a typed :class:`LayerSchema` into a deterministic JSON dictionary."""
    fields_payload = [
        {
            "name": entry.name,
            "type": str(entry.type),
            **({"alias": entry.alias} if entry.alias is not None else {}),
            **({"length": entry.length} if entry.length is not None else {}),
            "nullable": entry.nullable,
        }
        for entry in schema.fields
    ]
    payload: dict[str, Any] = {
        "id": schema.layer_id,
        "name": schema.name,
        "geometryType": schema.geometry_type,
        "srid": schema.srid,
        "objectIdField": schema.object_id_field,
        "fields": fields_payload,
    }
    if schema.spatial_reference is not None:
        payload["spatialReference"] = dict(schema.spatial_reference)
    if schema.extent is not None:
        payload["extent"] = {
            "xmin": schema.extent.xmin,
            "ymin": schema.extent.ymin,
            "xmax": schema.extent.xmax,
            "ymax": schema.extent.ymax,
        }
    return payload


def parse_gp_execute_args(args: Mapping[str, Any]) -> tuple[str, dict[str, Any], SubmissionOptions, float]:
    """Parse ``honua_gp_execute`` arguments into typed geoprocessing inputs."""
    process_id = require_str(args, "process_id")
    raw_inputs = args.get("inputs")
    if not isinstance(raw_inputs, Mapping):
        raise ValueError("Argument 'inputs' must be a JSON object.")
    timeout = optional_positive_finite_float(args, "timeout_seconds", DEFAULT_JOB_WAIT_SECONDS)
    raw_key = args.get("idempotency_key")
    key = raw_key if isinstance(raw_key, str) else str(uuid4())
    return process_id, dict(raw_inputs), SubmissionOptions(idempotency_key=key), timeout
