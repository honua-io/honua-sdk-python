"""Agent-facing JSON-Schema tool definitions, safety policies, and executors."""

from __future__ import annotations

from honua_sdk._redaction import redact_text

from ._executor import (
    HonuaAgentToolkit,
    ToolErrorDetail,
    ToolkitOptions,
    ToolResult,
    serialize_error,
)
from ._safety import (
    DEFAULT_MAX_FEATURES,
    DEFAULT_MAX_RESPONSE_BYTES,
    AgentSafetyPolicy,
    AgentSafetyViolation,
    ConfirmationCallback,
    ConfirmationRequest,
    DnsResolver,
    SafetyViolationCode,
    SafetyViolationInfo,
    ToolEffect,
    measure_json_bytes,
    sanitize_data,
)
from ._schemas import (
    CORE_TOOL_SPECS,
    ToolRegistry,
    ToolSpec,
    default_tool_registry,
)

__all__ = [
    "CORE_TOOL_SPECS",
    "DEFAULT_MAX_FEATURES",
    "DEFAULT_MAX_RESPONSE_BYTES",
    "AgentSafetyPolicy",
    "AgentSafetyViolation",
    "ConfirmationCallback",
    "ConfirmationRequest",
    "DnsResolver",
    "HonuaAgentToolkit",
    "SafetyViolationCode",
    "SafetyViolationInfo",
    "ToolEffect",
    "ToolErrorDetail",
    "ToolRegistry",
    "ToolResult",
    "ToolSpec",
    "ToolkitOptions",
    "default_tool_registry",
    "measure_json_bytes",
    "redact_text",
    "sanitize_data",
    "serialize_error",
]
