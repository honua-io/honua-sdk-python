"""Typed models, configuration, and structured errors for MCP HTTP + SSE clients."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, TypedDict

from honua_sdk._arguments import address, time_limit
from honua_sdk._credential_headers import carry_credential
from honua_sdk._http import ensure_secure_credential_transport, validate_auth_configuration
from honua_sdk._masked_printing import print_without_credentials
from honua_sdk._redaction import authorizes_a_request, redact_document, redact_text
from honua_sdk.auth import AsyncAuthProvider, AuthProvider
from honua_sdk.errors import HonuaError, HonuaInvalidArgumentError, TerminalFailureReceipt

MCP_SESSION_HEADER = "Mcp-Session-Id"
MCP_PROTOCOL_VERSION_HEADER = "MCP-Protocol-Version"
DEFAULT_MCP_PROTOCOL_VERSION = "2025-03-26"
DEFAULT_MCP_MAX_RESPONSE_BYTES = 10 * 1024 * 1024


class McpErrorDetails(TypedDict, total=False):
    """Structured error metadata attached to :class:`HonuaMcpError`."""

    status_code: int | None
    rpc_code: int | None
    rpc_data: Any
    receipt: TerminalFailureReceipt | None


class HonuaMcpError(HonuaError):
    """Error raised for MCP HTTP transport, SSE framing, or JSON-RPC failures."""

    def __init__(self, message: str, *, details: McpErrorDetails | None = None) -> None:
        info = details or {}
        self.status_code: int | None = info.get("status_code")
        self.rpc_code: int | None = info.get("rpc_code")
        self.rpc_data: Any = redact_document(info.get("rpc_data")).value
        self.receipt: TerminalFailureReceipt | None = info.get("receipt")
        super().__init__(redact_text(message))


@dataclass(frozen=True)
class McpImplementationInfo:
    """MCP client or server implementation identity."""

    name: str
    version: str

    def to_dict(self) -> dict[str, str]:
        return {"name": self.name, "version": self.version}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> McpImplementationInfo:
        return cls(name=str(data.get("name", "")), version=str(data.get("version", "")))


@print_without_credentials
@dataclass(frozen=True)
class McpInitializeResult:
    """Typed result of the MCP ``initialize`` handshake."""

    protocol_version: str
    capabilities: Mapping[str, Any] = field(default_factory=dict)
    server_info: McpImplementationInfo | None = None
    instructions: str | None = None
    session_id: str | None = None
    raw: Mapping[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_dict(
        cls,
        data: Mapping[str, Any],
        *,
        session_id: str | None = None,
    ) -> McpInitializeResult:
        raw_caps = data.get("capabilities")
        raw_info = data.get("serverInfo")
        raw_instructions = data.get("instructions")
        return cls(
            protocol_version=str(data.get("protocolVersion", "")),
            capabilities=dict(raw_caps) if isinstance(raw_caps, Mapping) else {},
            server_info=McpImplementationInfo.from_dict(raw_info) if isinstance(raw_info, Mapping) else None,
            instructions=str(raw_instructions) if isinstance(raw_instructions, str) else None,
            session_id=session_id,
            raw=dict(data),
        )


@print_without_credentials
@dataclass(frozen=True)
class McpToolInfo:
    """Descriptor for one tool returned by ``tools/list``."""

    name: str
    description: str | None = None
    input_schema: Mapping[str, Any] = field(default_factory=dict)
    annotations: Mapping[str, Any] | None = None

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> McpToolInfo:
        raw_desc = data.get("description")
        raw_schema = data.get("inputSchema")
        raw_annotations = data.get("annotations")
        return cls(
            name=str(data.get("name", "")),
            description=str(raw_desc) if isinstance(raw_desc, str) else None,
            input_schema=dict(raw_schema) if isinstance(raw_schema, Mapping) else {},
            annotations=dict(raw_annotations) if isinstance(raw_annotations, Mapping) else None,
        )


@dataclass(frozen=True)
class McpListToolsResult:
    """Paginated response from MCP ``tools/list``."""

    tools: tuple[McpToolInfo, ...] = ()
    next_cursor: str | None = None

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> McpListToolsResult:
        raw_tools = data.get("tools")
        tools = (
            tuple(McpToolInfo.from_dict(item) for item in raw_tools if isinstance(item, Mapping))
            if isinstance(raw_tools, list)
            else ()
        )
        raw_cursor = data.get("nextCursor")
        return cls(
            tools=tools,
            next_cursor=str(raw_cursor) if isinstance(raw_cursor, str) and raw_cursor else None,
        )


@print_without_credentials
@dataclass(frozen=True)
class McpContentBlock:
    """Content item returned inside an MCP ``tools/call`` result."""

    type: str
    text: str | None = None
    data: str | None = None
    mime_type: str | None = None
    raw: Mapping[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> McpContentBlock:
        raw_text = data.get("text")
        raw_data = data.get("data")
        raw_mime = data.get("mimeType")
        return cls(
            type=str(data.get("type", "text")),
            text=str(raw_text) if isinstance(raw_text, str) else None,
            data=str(raw_data) if isinstance(raw_data, str) else None,
            mime_type=str(raw_mime) if isinstance(raw_mime, str) else None,
            raw=dict(data),
        )


@print_without_credentials
@dataclass(frozen=True)
class McpCallToolResult:
    """Typed response from MCP ``tools/call``."""

    content: tuple[McpContentBlock, ...] = ()
    is_error: bool = False
    structured_content: Mapping[str, Any] | None = None
    raw: Mapping[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> McpCallToolResult:
        raw_content = data.get("content")
        blocks = (
            tuple(McpContentBlock.from_dict(item) for item in raw_content if isinstance(item, Mapping))
            if isinstance(raw_content, list)
            else ()
        )
        raw_structured = data.get("structuredContent")
        return cls(
            content=blocks,
            is_error=bool(data.get("isError", False)),
            structured_content=dict(raw_structured) if isinstance(raw_structured, Mapping) else None,
            raw=dict(data),
        )


@print_without_credentials
@dataclass(frozen=True)
class McpResourceInfo:
    """Descriptor for one resource returned by ``resources/list``."""

    uri: str
    name: str
    description: str | None = None
    mime_type: str | None = None

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> McpResourceInfo:
        raw_desc = data.get("description")
        raw_mime = data.get("mimeType")
        return cls(
            uri=str(data.get("uri", "")),
            name=str(data.get("name", "")),
            description=str(raw_desc) if isinstance(raw_desc, str) else None,
            mime_type=str(raw_mime) if isinstance(raw_mime, str) else None,
        )


@dataclass(frozen=True)
class McpListResourcesResult:
    """Paginated response from MCP ``resources/list``."""

    resources: tuple[McpResourceInfo, ...] = ()
    next_cursor: str | None = None

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> McpListResourcesResult:
        raw_resources = data.get("resources")
        resources = (
            tuple(McpResourceInfo.from_dict(item) for item in raw_resources if isinstance(item, Mapping))
            if isinstance(raw_resources, list)
            else ()
        )
        raw_cursor = data.get("nextCursor")
        return cls(
            resources=resources,
            next_cursor=str(raw_cursor) if isinstance(raw_cursor, str) and raw_cursor else None,
        )


@print_without_credentials
@dataclass(frozen=True)
class McpResourceContent:
    """Single resource body item returned by ``resources/read``."""

    uri: str
    mime_type: str | None = None
    text: str | None = None
    blob: str | None = None

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> McpResourceContent:
        raw_mime = data.get("mimeType")
        raw_text = data.get("text")
        raw_blob = data.get("blob")
        return cls(
            uri=str(data.get("uri", "")),
            mime_type=str(raw_mime) if isinstance(raw_mime, str) else None,
            text=str(raw_text) if isinstance(raw_text, str) else None,
            blob=str(raw_blob) if isinstance(raw_blob, str) else None,
        )


@dataclass(frozen=True)
class McpReadResourceResult:
    """Typed response from MCP ``resources/read``."""

    contents: tuple[McpResourceContent, ...] = ()

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> McpReadResourceResult:
        raw_contents = data.get("contents")
        contents = (
            tuple(McpResourceContent.from_dict(item) for item in raw_contents if isinstance(item, Mapping))
            if isinstance(raw_contents, list)
            else ()
        )
        return cls(contents=contents)


@dataclass(frozen=True)
class McpPromptArgument:
    """Descriptor for one argument accepted by an MCP prompt."""

    name: str
    description: str | None = None
    required: bool = False

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> McpPromptArgument:
        raw_desc = data.get("description")
        return cls(
            name=str(data.get("name", "")),
            description=str(raw_desc) if isinstance(raw_desc, str) else None,
            required=bool(data.get("required", False)),
        )


@dataclass(frozen=True)
class McpPromptInfo:
    """Descriptor for one prompt returned by ``prompts/list``."""

    name: str
    description: str | None = None
    arguments: tuple[McpPromptArgument, ...] = ()

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> McpPromptInfo:
        raw_desc = data.get("description")
        raw_args = data.get("arguments")
        arguments = (
            tuple(McpPromptArgument.from_dict(item) for item in raw_args if isinstance(item, Mapping))
            if isinstance(raw_args, list)
            else ()
        )
        return cls(
            name=str(data.get("name", "")),
            description=str(raw_desc) if isinstance(raw_desc, str) else None,
            arguments=arguments,
        )


@dataclass(frozen=True)
class McpListPromptsResult:
    """Paginated response from MCP ``prompts/list``."""

    prompts: tuple[McpPromptInfo, ...] = ()
    next_cursor: str | None = None

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> McpListPromptsResult:
        raw_prompts = data.get("prompts")
        prompts = (
            tuple(McpPromptInfo.from_dict(item) for item in raw_prompts if isinstance(item, Mapping))
            if isinstance(raw_prompts, list)
            else ()
        )
        raw_cursor = data.get("nextCursor")
        return cls(
            prompts=prompts,
            next_cursor=str(raw_cursor) if isinstance(raw_cursor, str) and raw_cursor else None,
        )


@dataclass(frozen=True)
class McpPromptMessage:
    """One rendered prompt message returned by ``prompts/get``."""

    role: str
    content: McpContentBlock
    raw: Mapping[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> McpPromptMessage:
        raw_content = data.get("content")
        content = (
            McpContentBlock.from_dict(raw_content)
            if isinstance(raw_content, Mapping)
            else McpContentBlock(type="text", text=str(raw_content) if raw_content is not None else None)
        )
        return cls(
            role=str(data.get("role", "user")),
            content=content,
            raw=dict(data),
        )


@dataclass(frozen=True)
class McpGetPromptResult:
    """Typed response from MCP ``prompts/get``."""

    messages: tuple[McpPromptMessage, ...] = ()
    description: str | None = None
    raw: Mapping[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> McpGetPromptResult:
        raw_desc = data.get("description")
        raw_messages = data.get("messages")
        messages = (
            tuple(McpPromptMessage.from_dict(item) for item in raw_messages if isinstance(item, Mapping))
            if isinstance(raw_messages, list)
            else ()
        )
        return cls(
            messages=messages,
            description=str(raw_desc) if isinstance(raw_desc, str) else None,
            raw=dict(data),
        )


@print_without_credentials
@dataclass(frozen=True)
class McpClientConfig:
    """Configuration for :class:`HonuaMcpClient` and :class:`AsyncHonuaMcpClient`."""

    endpoint_url: str
    protocol_version: str = DEFAULT_MCP_PROTOCOL_VERSION
    client_name: str = "honua-sdk-python"
    client_version: str = "0.5.1"
    max_response_bytes: int = DEFAULT_MCP_MAX_RESPONSE_BYTES
    timeout: float = 30.0
    api_key: str | None = field(default=None, repr=False)
    bearer_token: str | None = field(default=None, repr=False)
    auth_provider: AuthProvider | AsyncAuthProvider | None = field(default=None, repr=False)
    allow_insecure_http: bool = False
    extra_headers: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        parsed = address("endpoint_url", self.endpoint_url)
        if parsed.username or parsed.password:
            raise ValueError("endpoint_url must not embed credentials.")
        if isinstance(self.max_response_bytes, bool) or self.max_response_bytes <= 0:
            raise ValueError("max_response_bytes must be a positive integer.")
        seconds = time_limit(self.timeout)
        if not isinstance(seconds, float) or seconds <= 0:
            raise HonuaInvalidArgumentError("timeout must be a positive number.")
        object.__setattr__(self, "timeout", seconds)
        validate_auth_configuration(
            api_key=self.api_key, bearer_token=self.bearer_token, auth_provider=self.auth_provider
        )
        has_creds = (
            bool(self.api_key or self.bearer_token or self.auth_provider is not None)
            or carry_credential(self.extra_headers)
            or any(authorizes_a_request(name) for name in parsed.params)
        )
        if has_creds and not self.allow_insecure_http:
            ensure_secure_credential_transport(parsed, has_credentials=True)
