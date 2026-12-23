"""Shared request/response encoding helpers for ``honua_admin.raw``."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, cast

import httpx
from honua_sdk.http import check_content, decode_json, encode_path_segment

from .generated import ADMIN_OPERATIONS, AdminOperationDescriptor, AdminOperationId

_PATH_PARAM_RE = re.compile(r"\{([^}]+)\}")
_HTTP_NO_CONTENT = 204


@dataclass(frozen=True, slots=True)
class RawRequest:
    """Parameters and body for one raw Admin REST operation call."""

    path: Mapping[str, Any] | None = None
    query: Mapping[str, Any] | None = None
    body: Any = None
    headers: Mapping[str, str] | None = None
    content_type: str | None = None
    files: Mapping[str, Any] | None = None
    data: Mapping[str, Any] | None = None
    timeout: float | httpx.Timeout | None = None
    idempotency_key: str | None = None


@dataclass(frozen=True, slots=True)
class RawResponse:
    """Decoded response payload and underlying HTTP response for one raw call."""

    operation_id: AdminOperationId
    status_code: int
    data: Any
    headers: httpx.Headers
    response: httpx.Response


def normalize_base_path(base_path: str) -> str:
    """Ensure a leading slash and strip trailing slashes from an admin base path."""
    stripped = base_path.strip()
    if not stripped:
        return ""
    rooted = stripped if stripped.startswith("/") else f"/{stripped}"
    return rooted.rstrip("/")


def lookup_operation(operation_id: str) -> AdminOperationDescriptor:
    """Look up an Admin OpenAPI operation descriptor by ``operationId``."""
    operations = cast(Mapping[str, AdminOperationDescriptor], ADMIN_OPERATIONS)
    descriptor = operations.get(operation_id)
    if descriptor is None:
        raise KeyError(f"Unknown Honua Admin operationId: {operation_id!r}")
    return descriptor


def interpolate_path(template: str, params: Mapping[str, Any] | None) -> str:
    """Substitute and percent-encode ``{param}`` segments in an OpenAPI route template."""
    supplied = params or {}
    used: set[str] = set()

    def _replace(match: re.Match[str]) -> str:
        name = match.group(1)
        value = supplied.get(name)
        if value is None or value == "":
            raise ValueError(f"Missing required admin path parameter: {name}")
        used.add(name)
        return encode_path_segment(str(value))

    rendered = _PATH_PARAM_RE.sub(_replace, template)
    unknown = sorted(set(supplied) - used)
    if unknown:
        raise ValueError(f"Unknown admin path parameter(s) for {template}: {', '.join(unknown)}")
    return rendered


def build_operation_path(base_path: str, template: str, params: Mapping[str, Any] | None) -> str:
    """Build the full server-relative path for an operation."""
    return f"{normalize_base_path(base_path)}{interpolate_path(template, params)}"


def _format_query_scalar(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def encode_query(query: Mapping[str, Any] | None) -> list[tuple[str, str]] | None:
    """Encode query parameters, skipping ``None`` and expanding list/tuple values."""
    if not query:
        return None
    pairs: list[tuple[str, str]] = []
    for name, value in query.items():
        if value is None:
            continue
        if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
            pairs.extend((name, _format_query_scalar(item)) for item in value if item is not None)
        else:
            pairs.append((name, _format_query_scalar(value)))
    return pairs or None


def _default_content_type(declared: tuple[str, ...]) -> str:
    if "application/json" in declared:
        return "application/json"
    return declared[0] if declared else "application/json"


def _has_header(headers: Mapping[str, str], target: str) -> bool:
    lowered = target.lower()
    return any(key.lower() == lowered for key in headers)


def _encode_body(
    descriptor: AdminOperationDescriptor,
    request: RawRequest,
    headers: dict[str, str],
) -> dict[str, Any]:
    if request.files is not None or request.data is not None:
        if request.body is not None:
            raise ValueError("Provide either `body` or `files`/`data`, not both.")
        return {"files": request.files, "data": request.data}
    if request.body is None:
        return {}
    selected = request.content_type or _default_content_type(descriptor.request_content_types)
    if selected == "multipart/form-data":
        if not isinstance(request.body, Mapping):
            raise ValueError("multipart/form-data body must be a mapping or passed via `files`/`data`.")
        return {"data": {key: _format_query_scalar(val) for key, val in request.body.items() if val is not None}}
    lowered_selected = selected.lower()
    if "json" in lowered_selected and "ndjson" not in lowered_selected:
        if request.content_type is not None and not _has_header(headers, "Content-Type"):
            headers["Content-Type"] = selected
        return {"json_body": request.body}
    if not _has_header(headers, "Content-Type"):
        headers["Content-Type"] = selected
    if isinstance(request.body, (bytes, bytearray)):
        return {"content": bytes(request.body)}
    raw_text = request.body if isinstance(request.body, str) else str(request.body)
    return {"content": raw_text.encode("utf-8")}


def build_request_options(descriptor: AdminOperationDescriptor, request: RawRequest) -> dict[str, Any]:
    """Assemble transport-ready request options for ``_send_raw_request``."""
    headers = dict(request.headers) if request.headers else {}
    options: dict[str, Any] = {
        "params": encode_query(request.query),
        "headers": headers or None,
        "timeout": request.timeout,
        "idempotency_key": request.idempotency_key,
    }
    options.update(_encode_body(descriptor, request, headers))
    if headers:
        options["headers"] = headers
    return options


def decode_response(response: httpx.Response) -> Any:
    """Decode a raw Admin API HTTP response by status code and media type."""
    if response.status_code == _HTTP_NO_CONTENT or not response.content:
        return None
    media_type = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    check_content(response)
    if "ndjson" in media_type or media_type.startswith("text/") or "xml" in media_type:
        return response.text
    if "json" in media_type:
        return decode_json(response)
    return response.content
