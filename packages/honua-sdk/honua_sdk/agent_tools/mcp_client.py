"""Streamable-HTTP + SSE JSON-RPC 2.0 Model Context Protocol (MCP) clients.

Provides synchronous (:class:`HonuaMcpClient`) and asynchronous
(:class:`AsyncHonuaMcpClient`) MCP clients supporting both
``application/json`` and ``text/event-stream`` (SSE) responses, session
negotiation via ``Mcp-Session-Id``, protocol version headers
(``MCP-Protocol-Version``), bounded response reading, and structured
:class:`HonuaMcpError` exceptions with failure receipts.
"""

from __future__ import annotations

import itertools
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import TracebackType
from typing import Any

import httpx

from honua_sdk._auth_core import normalize_auth_headers
from honua_sdk._http import (
    _build_sensitive_auth_headers,
    _ensure_secure_credential_transport,
    _resolve_dynamic_auth_headers_async,
    _sanitize_transport_message,
    _to_http_error,
)
from honua_sdk.auth import AsyncAuthProvider, AuthProvider
from honua_sdk.errors import HonuaError, TerminalFailureReceipt

__all__ = [
    "DEFAULT_MCP_MAX_RESPONSE_BYTES",
    "DEFAULT_MCP_PROTOCOL_VERSION",
    "MCP_PROTOCOL_VERSION_HEADER",
    "MCP_SESSION_HEADER",
    "AsyncHonuaMcpClient",
    "HonuaMcpClient",
    "HonuaMcpError",
    "McpCallToolResult",
    "McpClientConfig",
    "McpContentBlock",
    "McpImplementationInfo",
    "McpInitializeResult",
    "McpListResourcesResult",
    "McpListToolsResult",
    "McpReadResourceResult",
    "McpResourceContent",
    "McpResourceInfo",
    "McpToolInfo",
    "extract_sse_jsonrpc_payload",
]

MCP_SESSION_HEADER = "Mcp-Session-Id"
MCP_PROTOCOL_VERSION_HEADER = "MCP-Protocol-Version"
DEFAULT_MCP_PROTOCOL_VERSION = "2025-03-26"
DEFAULT_MCP_MAX_RESPONSE_BYTES = 10 * 1024 * 1024
_HTTP_NOT_FOUND = 404


class HonuaMcpError(HonuaError):
    """Error raised for MCP HTTP transport, SSE framing, or JSON-RPC failures."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        rpc_code: int | None = None,
        rpc_data: Any = None,
        receipt: TerminalFailureReceipt | None = None,
    ) -> None:
        self.status_code = status_code
        self.rpc_code = rpc_code
        self.rpc_data = rpc_data
        self.receipt = receipt
        super().__init__(message)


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
        cleaned = self.endpoint_url.strip()
        if not cleaned:
            raise ValueError("endpoint_url must be a non-empty HTTP or HTTPS URL.")
        parsed = httpx.URL(cleaned)
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.host:
            raise ValueError("endpoint_url must use http:// or https:// with a valid host.")
        if parsed.username or parsed.password:
            raise ValueError("endpoint_url must not embed credentials.")
        if isinstance(self.max_response_bytes, bool) or self.max_response_bytes <= 0:
            raise ValueError("max_response_bytes must be a positive integer.")
        if isinstance(self.timeout, bool) or self.timeout <= 0:
            raise ValueError("timeout must be a positive number.")
        has_creds = bool(self.api_key or self.bearer_token or self.auth_provider is not None)
        if has_creds and not self.allow_insecure_http:
            _ensure_secure_credential_transport(parsed, has_credentials=True)


def _split_sse_events(body: str) -> list[str]:
    events: list[str] = []
    data_lines: list[str] = []
    for raw_line in body.splitlines():
        line = raw_line.rstrip("\r")
        if not line:
            if data_lines:
                events.append("\n".join(data_lines))
                data_lines = []
            continue
        if line.startswith(":"):
            continue
        field_name, sep, value = line.partition(":")
        if sep and value.startswith(" "):
            value = value[1:]
        if field_name == "data":
            data_lines.append(value)
    if data_lines:
        events.append("\n".join(data_lines))
    return events


def extract_sse_jsonrpc_payload(body: str, expected_id: int | None = None) -> str | None:
    """Extract the matching JSON-RPC response payload from an MCP ``text/event-stream`` body.

    Iterates SSE events (delimited by blank lines), joins multi-line ``data:``
    fields, and returns the first JSON-RPC response whose ``id`` matches
    ``expected_id`` (or the first JSON-RPC response containing ``result`` or
    ``error`` when ``expected_id`` is ``None``). Server-initiated notifications
    without ``id`` are skipped.
    """
    fallback: str | None = None
    for payload in _split_sse_events(body):
        stripped = payload.strip()
        if not stripped:
            continue
        try:
            parsed = json.loads(stripped)
        except ValueError:
            continue
        if not isinstance(parsed, Mapping) or ("result" not in parsed and "error" not in parsed):
            continue
        if expected_id is not None:
            if parsed.get("id") == expected_id:
                return stripped
        elif fallback is None:
            fallback = stripped
    return fallback


def _extract_json_payload(response: httpx.Response, body: str, *, expected_id: int | None = None) -> str:
    content_type = (response.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
    if content_type == "text/event-stream":
        extracted = extract_sse_jsonrpc_payload(body, expected_id=expected_id)
        if extracted is None:
            raise HonuaMcpError(
                "MCP SSE stream did not contain a JSON-RPC response event.",
                status_code=response.status_code,
            )
        return extracted
    return body


def _receipt_from_response(response: httpx.Response) -> TerminalFailureReceipt | None:
    return _to_http_error(response).receipt


def _raise_for_http_error(response: httpx.Response, body: str) -> None:
    receipt = _receipt_from_response(response)
    try:
        payload = _extract_json_payload(response, body)
        rpc = json.loads(payload)
    except (HonuaMcpError, ValueError):
        rpc = None
    if isinstance(rpc, Mapping) and isinstance(rpc.get("error"), Mapping):
        err = rpc["error"]
        raw_code = err.get("code")
        rpc_code = int(raw_code) if isinstance(raw_code, int) and not isinstance(raw_code, bool) else None
        raw_msg = err.get("message")
        msg = (
            str(raw_msg)
            if isinstance(raw_msg, str) and raw_msg.strip()
            else f"MCP request failed with JSON-RPC error {rpc_code}."
        )
        raise HonuaMcpError(
            msg,
            status_code=response.status_code,
            rpc_code=rpc_code,
            rpc_data=err.get("data"),
            receipt=receipt,
        )
    raise HonuaMcpError(
        f"MCP HTTP request failed with status {response.status_code}.",
        status_code=response.status_code,
        receipt=receipt,
    )


def _decode_rpc_result(response: httpx.Response, body: str, *, method: str, expected_id: int) -> Mapping[str, Any]:
    json_payload = _extract_json_payload(response, body, expected_id=expected_id)
    try:
        envelope = json.loads(json_payload)
    except ValueError as exc:
        raise HonuaMcpError(
            f"MCP server returned malformed JSON-RPC payload for '{method}'.",
            status_code=response.status_code,
        ) from exc
    if not isinstance(envelope, Mapping):
        raise HonuaMcpError(
            f"MCP server returned non-object JSON-RPC envelope for '{method}'.",
            status_code=response.status_code,
        )
    raw_error = envelope.get("error")
    if isinstance(raw_error, Mapping):
        raw_code = raw_error.get("code")
        rpc_code = int(raw_code) if isinstance(raw_code, int) and not isinstance(raw_code, bool) else None
        raw_msg = raw_error.get("message")
        msg = (
            str(raw_msg)
            if isinstance(raw_msg, str) and raw_msg.strip()
            else f"MCP JSON-RPC call '{method}' failed with code {rpc_code}."
        )
        raise HonuaMcpError(
            msg,
            status_code=response.status_code,
            rpc_code=rpc_code,
            rpc_data=raw_error.get("data"),
            receipt=_receipt_from_response(response),
        )
    result = envelope.get("result")
    if not isinstance(result, Mapping):
        raise HonuaMcpError(
            f"MCP server response for '{method}' did not contain a JSON object result.",
            status_code=response.status_code,
        )
    return result


def _build_rpc_envelope(method: str, params: Mapping[str, Any] | None, request_id: int | None) -> dict[str, Any]:
    envelope: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
    if request_id is not None:
        envelope["id"] = request_id
    if params is not None:
        envelope["params"] = dict(params)
    return envelope


def _read_bounded_sync(response: httpx.Response, max_bytes: int) -> str:
    declared = response.headers.get("content-length")
    if declared is not None:
        try:
            if int(declared) > max_bytes:
                raise HonuaMcpError(
                    f"MCP response exceeded maximum allowed size of {max_bytes} bytes.",
                    status_code=response.status_code,
                )
        except ValueError:
            pass
    chunks = bytearray()
    for chunk in response.iter_bytes():
        if len(chunks) + len(chunk) > max_bytes:
            raise HonuaMcpError(
                f"MCP response exceeded maximum allowed size of {max_bytes} bytes.",
                status_code=response.status_code,
            )
        chunks.extend(chunk)
    return chunks.decode("utf-8", errors="replace")


async def _read_bounded_async(response: httpx.Response, max_bytes: int) -> str:
    declared = response.headers.get("content-length")
    if declared is not None:
        try:
            if int(declared) > max_bytes:
                raise HonuaMcpError(
                    f"MCP response exceeded maximum allowed size of {max_bytes} bytes.",
                    status_code=response.status_code,
                )
        except ValueError:
            pass
    chunks = bytearray()
    async for chunk in response.aiter_bytes():
        if len(chunks) + len(chunk) > max_bytes:
            raise HonuaMcpError(
                f"MCP response exceeded maximum allowed size of {max_bytes} bytes.",
                status_code=response.status_code,
            )
        chunks.extend(chunk)
    return chunks.decode("utf-8", errors="replace")


class AsyncHonuaMcpClient:
    """Asynchronous Streamable-HTTP + SSE JSON-RPC 2.0 MCP client."""

    def __init__(
        self,
        config: McpClientConfig,
        *,
        http_client: httpx.AsyncClient | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._config = config
        self._owns_client = http_client is None
        self._http = http_client or httpx.AsyncClient(
            timeout=config.timeout,
            follow_redirects=False,
            transport=transport,
        )
        self._id_counter = itertools.count(1)
        self._session_id: str | None = None
        self._negotiated_protocol_version: str = config.protocol_version

    @property
    def session_id(self) -> str | None:
        """Active ``Mcp-Session-Id`` negotiated during :meth:`initialize`, if any."""
        return self._session_id

    @property
    def negotiated_protocol_version(self) -> str:
        """Active ``MCP-Protocol-Version`` negotiated during :meth:`initialize`."""
        return self._negotiated_protocol_version

    async def __aenter__(self) -> AsyncHonuaMcpClient:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._owns_client:
            await self._http.aclose()

    async def initialize(
        self,
        *,
        protocol_version: str | None = None,
        client_info: McpImplementationInfo | None = None,
        capabilities: Mapping[str, Any] | None = None,
    ) -> McpInitializeResult:
        """Perform the MCP ``initialize`` handshake and send ``notifications/initialized``."""
        version = (protocol_version or self._config.protocol_version).strip() or DEFAULT_MCP_PROTOCOL_VERSION
        info = client_info or McpImplementationInfo(
            name=self._config.client_name,
            version=self._config.client_version,
        )
        params = {
            "protocolVersion": version,
            "capabilities": dict(capabilities) if capabilities is not None else {},
            "clientInfo": info.to_dict(),
        }
        payload, session_id = await self._send_rpc("initialize", params, include_protocol_header=False)
        if session_id:
            self._session_id = session_id
        result = McpInitializeResult.from_dict(payload, session_id=self._session_id)
        if result.protocol_version:
            self._negotiated_protocol_version = result.protocol_version
        await self._send_notification("notifications/initialized", None)
        return result

    async def list_tools(self, *, cursor: str | None = None) -> McpListToolsResult:
        """List remote tools via MCP ``tools/list``."""
        params = {"cursor": cursor} if cursor is not None else None
        payload, _ = await self._send_rpc("tools/list", params)
        return McpListToolsResult.from_dict(payload)

    async def call_tool(
        self,
        name: str,
        arguments: Mapping[str, Any] | None = None,
    ) -> McpCallToolResult:
        """Invoke a remote MCP tool via ``tools/call``."""
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Tool name must be a non-empty string.")
        params: dict[str, Any] = {
            "name": name.strip(),
            "arguments": dict(arguments) if arguments is not None else {},
        }
        payload, _ = await self._send_rpc("tools/call", params)
        return McpCallToolResult.from_dict(payload)

    async def list_resources(self, *, cursor: str | None = None) -> McpListResourcesResult:
        """List remote resources via MCP ``resources/list``."""
        params = {"cursor": cursor} if cursor is not None else None
        payload, _ = await self._send_rpc("resources/list", params)
        return McpListResourcesResult.from_dict(payload)

    async def read_resource(self, uri: str) -> McpReadResourceResult:
        """Read a remote MCP resource via ``resources/read``."""
        if not isinstance(uri, str) or not uri.strip():
            raise ValueError("Resource uri must be a non-empty string.")
        payload, _ = await self._send_rpc("resources/read", {"uri": uri.strip()})
        return McpReadResourceResult.from_dict(payload)

    async def terminate_session(self) -> None:
        """Terminate the active Streamable-HTTP MCP session via HTTP ``DELETE``."""
        session_id = self._session_id
        self._session_id = None
        if not session_id:
            return
        headers = await self._build_headers(include_protocol_header=True, session_override=session_id)
        try:
            async with self._http.stream("DELETE", self._config.endpoint_url, headers=headers) as response:
                if not response.is_success and response.status_code != _HTTP_NOT_FOUND:
                    body = await _read_bounded_async(response, self._config.max_response_bytes)
                    _raise_for_http_error(response, body)
        except httpx.HTTPError as exc:
            raise HonuaMcpError(
                f"Failed to terminate MCP session: {_sanitize_transport_message(str(exc))}"
            ) from exc

    async def _send_rpc(
        self,
        method: str,
        params: Mapping[str, Any] | None,
        *,
        include_protocol_header: bool = True,
    ) -> tuple[Mapping[str, Any], str | None]:
        request_id = next(self._id_counter)
        envelope = _build_rpc_envelope(method, params, request_id)
        headers = await self._build_headers(include_protocol_header=include_protocol_header)
        try:
            async with self._http.stream(
                "POST",
                self._config.endpoint_url,
                headers=headers,
                content=json.dumps(envelope, separators=(",", ":")).encode("utf-8"),
            ) as response:
                body = await _read_bounded_async(response, self._config.max_response_bytes)
                session_id = response.headers.get(MCP_SESSION_HEADER)
                if not response.is_success:
                    _raise_for_http_error(response, body)
                return _decode_rpc_result(response, body, method=method, expected_id=request_id), session_id
        except httpx.HTTPError as exc:
            raise HonuaMcpError(
                f"MCP transport error during '{method}': {_sanitize_transport_message(str(exc))}"
            ) from exc

    async def _send_notification(self, method: str, params: Mapping[str, Any] | None) -> None:
        envelope = _build_rpc_envelope(method, params, None)
        headers = await self._build_headers(include_protocol_header=True)
        try:
            async with self._http.stream(
                "POST",
                self._config.endpoint_url,
                headers=headers,
                content=json.dumps(envelope, separators=(",", ":")).encode("utf-8"),
            ) as response:
                if not response.is_success:
                    body = await _read_bounded_async(response, self._config.max_response_bytes)
                    _raise_for_http_error(response, body)
        except httpx.HTTPError as exc:
            raise HonuaMcpError(
                f"MCP transport error during notification '{method}': {_sanitize_transport_message(str(exc))}"
            ) from exc

    async def _build_headers(
        self,
        *,
        include_protocol_header: bool,
        session_override: str | None = None,
    ) -> dict[str, str]:
        headers: dict[str, str] = {
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        }
        headers.update(self._config.extra_headers)
        headers.update(
            _build_sensitive_auth_headers(
                api_key=self._config.api_key,
                bearer_token=self._config.bearer_token,
            )
        )
        if self._config.auth_provider is not None:
            headers.update(await _resolve_dynamic_auth_headers_async(self._config.auth_provider))
        if include_protocol_header and self._negotiated_protocol_version:
            headers[MCP_PROTOCOL_VERSION_HEADER] = self._negotiated_protocol_version
        active_session = session_override if session_override is not None else self._session_id
        if active_session:
            headers[MCP_SESSION_HEADER] = active_session
        return headers


class HonuaMcpClient:
    """Synchronous Streamable-HTTP + SSE JSON-RPC 2.0 MCP client."""

    def __init__(
        self,
        config: McpClientConfig,
        *,
        http_client: httpx.Client | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._config = config
        self._owns_client = http_client is None
        self._http = http_client or httpx.Client(
            timeout=config.timeout,
            follow_redirects=False,
            transport=transport,
        )
        self._id_counter = itertools.count(1)
        self._session_id: str | None = None
        self._negotiated_protocol_version: str = config.protocol_version

    @property
    def session_id(self) -> str | None:
        """Active ``Mcp-Session-Id`` negotiated during :meth:`initialize`, if any."""
        return self._session_id

    @property
    def negotiated_protocol_version(self) -> str:
        """Active ``MCP-Protocol-Version`` negotiated during :meth:`initialize`."""
        return self._negotiated_protocol_version

    def __enter__(self) -> HonuaMcpClient:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        if self._owns_client:
            self._http.close()

    def initialize(
        self,
        *,
        protocol_version: str | None = None,
        client_info: McpImplementationInfo | None = None,
        capabilities: Mapping[str, Any] | None = None,
    ) -> McpInitializeResult:
        """Perform the MCP ``initialize`` handshake and send ``notifications/initialized``."""
        version = (protocol_version or self._config.protocol_version).strip() or DEFAULT_MCP_PROTOCOL_VERSION
        info = client_info or McpImplementationInfo(
            name=self._config.client_name,
            version=self._config.client_version,
        )
        params = {
            "protocolVersion": version,
            "capabilities": dict(capabilities) if capabilities is not None else {},
            "clientInfo": info.to_dict(),
        }
        payload, session_id = self._send_rpc("initialize", params, include_protocol_header=False)
        if session_id:
            self._session_id = session_id
        result = McpInitializeResult.from_dict(payload, session_id=self._session_id)
        if result.protocol_version:
            self._negotiated_protocol_version = result.protocol_version
        self._send_notification("notifications/initialized", None)
        return result

    def list_tools(self, *, cursor: str | None = None) -> McpListToolsResult:
        """List remote tools via MCP ``tools/list``."""
        params = {"cursor": cursor} if cursor is not None else None
        payload, _ = self._send_rpc("tools/list", params)
        return McpListToolsResult.from_dict(payload)

    def call_tool(
        self,
        name: str,
        arguments: Mapping[str, Any] | None = None,
    ) -> McpCallToolResult:
        """Invoke a remote MCP tool via ``tools/call``."""
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Tool name must be a non-empty string.")
        params: dict[str, Any] = {
            "name": name.strip(),
            "arguments": dict(arguments) if arguments is not None else {},
        }
        payload, _ = self._send_rpc("tools/call", params)
        return McpCallToolResult.from_dict(payload)

    def list_resources(self, *, cursor: str | None = None) -> McpListResourcesResult:
        """List remote resources via MCP ``resources/list``."""
        params = {"cursor": cursor} if cursor is not None else None
        payload, _ = self._send_rpc("resources/list", params)
        return McpListResourcesResult.from_dict(payload)

    def read_resource(self, uri: str) -> McpReadResourceResult:
        """Read a remote MCP resource via ``resources/read``."""
        if not isinstance(uri, str) or not uri.strip():
            raise ValueError("Resource uri must be a non-empty string.")
        payload, _ = self._send_rpc("resources/read", {"uri": uri.strip()})
        return McpReadResourceResult.from_dict(payload)

    def terminate_session(self) -> None:
        """Terminate the active Streamable-HTTP MCP session via HTTP ``DELETE``."""
        session_id = self._session_id
        self._session_id = None
        if not session_id:
            return
        headers = self._build_headers(include_protocol_header=True, session_override=session_id)
        try:
            with self._http.stream("DELETE", self._config.endpoint_url, headers=headers) as response:
                if not response.is_success and response.status_code != _HTTP_NOT_FOUND:
                    body = _read_bounded_sync(response, self._config.max_response_bytes)
                    _raise_for_http_error(response, body)
        except httpx.HTTPError as exc:
            raise HonuaMcpError(
                f"Failed to terminate MCP session: {_sanitize_transport_message(str(exc))}"
            ) from exc

    def _send_rpc(
        self,
        method: str,
        params: Mapping[str, Any] | None,
        *,
        include_protocol_header: bool = True,
    ) -> tuple[Mapping[str, Any], str | None]:
        request_id = next(self._id_counter)
        envelope = _build_rpc_envelope(method, params, request_id)
        headers = self._build_headers(include_protocol_header=include_protocol_header)
        try:
            with self._http.stream(
                "POST",
                self._config.endpoint_url,
                headers=headers,
                content=json.dumps(envelope, separators=(",", ":")).encode("utf-8"),
            ) as response:
                body = _read_bounded_sync(response, self._config.max_response_bytes)
                session_id = response.headers.get(MCP_SESSION_HEADER)
                if not response.is_success:
                    _raise_for_http_error(response, body)
                return _decode_rpc_result(response, body, method=method, expected_id=request_id), session_id
        except httpx.HTTPError as exc:
            raise HonuaMcpError(
                f"MCP transport error during '{method}': {_sanitize_transport_message(str(exc))}"
            ) from exc

    def _send_notification(self, method: str, params: Mapping[str, Any] | None) -> None:
        envelope = _build_rpc_envelope(method, params, None)
        headers = self._build_headers(include_protocol_header=True)
        try:
            with self._http.stream(
                "POST",
                self._config.endpoint_url,
                headers=headers,
                content=json.dumps(envelope, separators=(",", ":")).encode("utf-8"),
            ) as response:
                if not response.is_success:
                    body = _read_bounded_sync(response, self._config.max_response_bytes)
                    _raise_for_http_error(response, body)
        except httpx.HTTPError as exc:
            raise HonuaMcpError(
                f"MCP transport error during notification '{method}': {_sanitize_transport_message(str(exc))}"
            ) from exc

    def _build_headers(
        self,
        *,
        include_protocol_header: bool,
        session_override: str | None = None,
    ) -> dict[str, str]:
        headers: dict[str, str] = {
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        }
        headers.update(self._config.extra_headers)
        headers.update(
            _build_sensitive_auth_headers(
                api_key=self._config.api_key,
                bearer_token=self._config.bearer_token,
            )
        )
        if self._config.auth_provider is not None:
            if not isinstance(self._config.auth_provider, AuthProvider):
                raise TypeError("Sync HonuaMcpClient requires a synchronous AuthProvider.")
            headers.update(normalize_auth_headers(self._config.auth_provider.auth_headers()))
        if include_protocol_header and self._negotiated_protocol_version:
            headers[MCP_PROTOCOL_VERSION_HEADER] = self._negotiated_protocol_version
        active_session = session_override if session_override is not None else self._session_id
        if active_session:
            headers[MCP_SESSION_HEADER] = active_session
        return headers
