"""Bridge generating and invoking agent tool schemas from ``honua_admin.raw``."""

from __future__ import annotations

import inspect
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, cast

from ._safety import AgentSafetyViolation, SafetyViolationCode, SafetyViolationInfo, ToolEffect
from ._schemas import ToolSpec

_ADMIN_OPERATIONS: Mapping[Any, Any] | None = None
_RAW_REQUEST_CLS: Any = None

try:
    from honua_admin.raw import (
        ADMIN_OPERATIONS as _IMPORTED_ADMIN_OPERATIONS,
    )
    from honua_admin.raw import (
        RawRequest as _IMPORTED_RAW_REQUEST,
    )

    _ADMIN_OPERATIONS = _IMPORTED_ADMIN_OPERATIONS
    _RAW_REQUEST_CLS = _IMPORTED_RAW_REQUEST
except ImportError:  # pragma: no cover - optional sibling package
    pass

_PATH_PARAM_RE = re.compile(r"\{([^{}]+)\}")
_CAMEL_BOUNDARY_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_MIN_PRINTABLE_ORD = 0x20
_FORBIDDEN_ADMIN_HEADERS = frozenset(
    {
        "authorization",
        "proxy-authorization",
        "x-api-key",
        "x-honua-token",
        "cookie",
        "set-cookie",
        "host",
        "x-forwarded-host",
        "x-forwarded-for",
        "forwarded",
        "content-length",
        "transfer-encoding",
    }
)
DEFAULT_ADMIN_TOOL_PREFIX = "honua_admin_"


@dataclass(frozen=True, slots=True)
class AdminToolFilter:
    """Selection criteria for exposing ``honua_admin.raw`` operations as agent tools."""

    tags: frozenset[str] | None = None
    operation_ids: frozenset[str] | None = None
    include_mutating: bool = False
    tool_prefix: str = DEFAULT_ADMIN_TOOL_PREFIX


def _require_admin_catalog() -> Mapping[str, Any]:
    if _ADMIN_OPERATIONS is None:
        raise ImportError(
            "honua-admin is required to build or invoke admin raw tool schemas. "
            "Install with: pip install honua-admin"
        )
    return cast(Mapping[str, Any], _ADMIN_OPERATIONS)


def admin_tool_name(operation_id: str, prefix: str = DEFAULT_ADMIN_TOOL_PREFIX) -> str:
    """Convert an Admin OpenAPI ``operationId`` into a deterministic snake_case tool name."""
    snake = _CAMEL_BOUNDARY_RE.sub("_", operation_id).replace("-", "_").lower()
    return f"{prefix}{snake}"


def _matches_filter(descriptor: Any, criteria: AdminToolFilter) -> bool:
    if descriptor.mutating and not criteria.include_mutating:
        return False
    if criteria.operation_ids is not None and descriptor.operation_id not in criteria.operation_ids:
        return False
    if criteria.tags is not None:
        wanted = {tag.lower() for tag in criteria.tags}
        present = {tag.lower() for tag in descriptor.tags}
        if not (wanted & present):
            return False
    return True


def _build_body_schema(content_types: Sequence[str]) -> dict[str, Any]:
    takes_fields = not content_types or any("json" in name or "form" in name for name in content_types)
    if takes_fields:
        return {
            "type": "object",
            "description": "Optional JSON request body payload.",
            "additionalProperties": True,
        }
    return {"type": "string", "description": f"Request body as {' or '.join(content_types)} text."}


def _build_operation_schema(descriptor: Any) -> dict[str, Any]:
    path_params = _PATH_PARAM_RE.findall(descriptor.path)
    properties: dict[str, Any] = {}
    required: list[str] = []
    if path_params:
        properties["path_params"] = {
            "type": "object",
            "description": f"Path template values for {descriptor.path}.",
            "properties": {
                param: {"type": "string", "description": f"Path parameter '{param}'."}
                for param in path_params
            },
            "required": list(path_params),
            "additionalProperties": False,
        }
        required.append("path_params")
    properties["query_params"] = {
        "type": "object",
        "description": "Optional query-string parameters.",
        "additionalProperties": True,
    }
    properties["headers"] = {
        "type": "object",
        "description": "Optional request headers.",
        "additionalProperties": {"type": "string"},
    }
    if descriptor.request_content_types or descriptor.mutating:
        properties["body"] = _build_body_schema(descriptor.request_content_types)
        properties["idempotency_key"] = {
            "type": "string",
            "description": "Optional Idempotency-Key header value for safe retries.",
        }
    if descriptor.mutating:
        properties["confirmation_token"] = {
            "type": "string",
            "description": "Host-issued confirmation token when required by AgentSafetyPolicy.",
        }
    schema: dict[str, Any] = {
        "type": "object",
        "properties": properties,
        "additionalProperties": False,
    }
    if required:
        schema["required"] = required
    return schema


def _descriptor_to_tool_spec(descriptor: Any, prefix: str) -> ToolSpec:
    summary = descriptor.summary or descriptor.operation_id
    mutating = bool(descriptor.mutating)
    effect = ToolEffect.MUTATION if mutating else ToolEffect.READ
    description = f"[{descriptor.method} {descriptor.path}] {summary}"
    if mutating:
        description = f"{description} (mutating; requires allow_mutations=True)."
    return ToolSpec(
        name=admin_tool_name(descriptor.operation_id, prefix),
        title=summary,
        description=description,
        effect=effect,
        mutating=mutating,
        tags=("admin", *tuple(descriptor.tags)),
        input_schema=_build_operation_schema(descriptor),
    )


def build_admin_raw_tool_schemas(
    tool_filter: AdminToolFilter | None = None,
) -> tuple[ToolSpec, ...]:
    """Generate JSON-Schema :class:`ToolSpec` entries directly from ``honua_admin.raw.ADMIN_OPERATIONS``."""
    catalog = _require_admin_catalog()
    criteria = tool_filter or AdminToolFilter()
    specs: list[ToolSpec] = []
    for operation_id in sorted(catalog):
        descriptor = catalog[operation_id]
        if _matches_filter(descriptor, criteria):
            specs.append(_descriptor_to_tool_spec(descriptor, criteria.tool_prefix))
    return tuple(specs)


def build_admin_operation_map(
    tool_filter: AdminToolFilter | None = None,
) -> dict[str, str]:
    """Map generated admin tool names back to their OpenAPI ``operationId``."""
    catalog = _require_admin_catalog()
    criteria = tool_filter or AdminToolFilter()
    mapping: dict[str, str] = {}
    for operation_id in sorted(catalog):
        descriptor = catalog[operation_id]
        if _matches_filter(descriptor, criteria):
            mapping[admin_tool_name(operation_id, criteria.tool_prefix)] = operation_id
    return mapping


def _validate_admin_headers(raw_headers: Any, operation_id: str) -> dict[str, str] | None:
    if raw_headers is None:
        return None
    if not isinstance(raw_headers, Mapping):
        raise ValueError("Argument 'headers' must be a mapping of strings.")
    cleaned: dict[str, str] = {}
    for raw_key, raw_val in raw_headers.items():
        key = str(raw_key)
        val = str(raw_val)
        if key.strip().lower() in _FORBIDDEN_ADMIN_HEADERS or any(ord(ch) < _MIN_PRINTABLE_ORD for ch in key + val):
            raise AgentSafetyViolation(
                SafetyViolationInfo(
                    code=SafetyViolationCode.INVALID_ARGUMENT,
                    tool_name=operation_id,
                    message=f"Header {key!r} cannot be overridden by agent tool arguments.",
                    guidance="Configure credentials and host routing on RawAdminClient rather than tool headers.",
                )
            )
        cleaned[key] = val
    return cleaned or None


def _build_raw_request(operation_id: str, arguments: Mapping[str, Any]) -> Any:
    _require_admin_catalog()
    path_params = arguments.get("path_params")
    query_params = arguments.get("query_params")
    idempotency_key = arguments.get("idempotency_key")
    return _RAW_REQUEST_CLS(
        path=dict(path_params) if isinstance(path_params, Mapping) else None,
        query=dict(query_params) if isinstance(query_params, Mapping) else None,
        body=arguments.get("body"),
        headers=_validate_admin_headers(arguments.get("headers"), operation_id),
        idempotency_key=str(idempotency_key) if isinstance(idempotency_key, str) else None,
    )


def _format_raw_response(response: Any) -> dict[str, Any]:
    return {
        "operation_id": response.operation_id,
        "status_code": response.status_code,
        "data": response.data,
    }


def invoke_admin_operation_sync(
    admin_client: Any,
    operation_id: str,
    arguments: Mapping[str, Any],
) -> dict[str, Any]:
    """Execute one mapped ``honua_admin.raw`` operation synchronously."""
    if inspect.iscoroutinefunction(admin_client.call):
        raise TypeError("Sync invoke() requires a synchronous RawAdminClient; use ainvoke() for AsyncRawAdminClient.")
    response = admin_client.call(operation_id, _build_raw_request(operation_id, arguments))
    return _format_raw_response(response)


async def invoke_admin_operation_async(
    admin_client: Any,
    operation_id: str,
    arguments: Mapping[str, Any],
) -> dict[str, Any]:
    """Execute one mapped ``honua_admin.raw`` operation asynchronously."""
    if not inspect.iscoroutinefunction(admin_client.call):
        raise TypeError("Async ainvoke() requires an AsyncRawAdminClient; use invoke() for RawAdminClient.")
    response = await admin_client.call(operation_id, _build_raw_request(operation_id, arguments))
    return _format_raw_response(response)
