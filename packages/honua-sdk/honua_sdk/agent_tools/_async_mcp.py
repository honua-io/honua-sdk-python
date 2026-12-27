"""Asynchronous Streamable-HTTP + SSE JSON-RPC 2.0 Model Context Protocol (MCP) client."""

from __future__ import annotations

import itertools
from collections.abc import Mapping
from contextlib import AbstractAsyncContextManager
from types import TracebackType
from typing import Any

import httpx

from honua_sdk._call_options import has_own_credentials
from honua_sdk._default_transport import AsyncDefaultTransport
from honua_sdk._http import HTTP_LIBRARY_ERRORS, ensure_secure_credential_transport, to_transport_error

from ._mcp_codec import (
    _base_mcp_headers,
    _build_rpc_envelope,
    _decode_rpc_result,
    _raise_for_http_error,
    _read_mcp_payload_async,
    _resolve_async_auth_headers,
    extract_sse_jsonrpc_payload,
)
from ._mcp_models import (
    DEFAULT_MCP_MAX_RESPONSE_BYTES,
    DEFAULT_MCP_PROTOCOL_VERSION,
    MCP_PROTOCOL_VERSION_HEADER,
    MCP_SESSION_HEADER,
    HonuaMcpError,
    McpCallToolResult,
    McpClientConfig,
    McpContentBlock,
    McpErrorDetails,
    McpImplementationInfo,
    McpInitializeResult,
    McpListResourcesResult,
    McpListToolsResult,
    McpReadResourceResult,
    McpResourceContent,
    McpResourceInfo,
    McpToolInfo,
)
from ._mcp_prompt_models import (
    McpGetPromptResult,
    McpListPromptsResult,
    McpPromptArgument,
    McpPromptInfo,
    McpPromptMessage,
)

# gen_sync: async-only-start
_SYNC_MCP_REEXPORT_PLACEHOLDER = None
# gen_sync: async-only-end

__all__ = [
    "DEFAULT_MCP_MAX_RESPONSE_BYTES",
    "DEFAULT_MCP_PROTOCOL_VERSION",
    "MCP_PROTOCOL_VERSION_HEADER",
    "MCP_SESSION_HEADER",
    "AsyncHonuaMcpClient",
    "HonuaMcpError",
    "McpCallToolResult",
    "McpClientConfig",
    "McpContentBlock",
    "McpErrorDetails",
    "McpGetPromptResult",
    "McpImplementationInfo",
    "McpInitializeResult",
    "McpListPromptsResult",
    "McpListResourcesResult",
    "McpListToolsResult",
    "McpPromptArgument",
    "McpPromptInfo",
    "McpPromptMessage",
    "McpReadResourceResult",
    "McpResourceContent",
    "McpResourceInfo",
    "McpToolInfo",
    "extract_sse_jsonrpc_payload",
]

_HTTP_NOT_FOUND = 404


class AsyncHonuaMcpClient:
    """Asynchronous Streamable-HTTP + SSE JSON-RPC 2.0 MCP client.

    No request follows a redirect, also when *http_client* is set to follow them.
    """

    def __init__(
        self,
        config: McpClientConfig,
        *,
        http_client: httpx.AsyncClient | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if http_client is not None:
            ensure_secure_credential_transport(
                config.endpoint_url,
                has_credentials=has_own_credentials(http_client),
                allow_insecure_http=config.allow_insecure_http,
            )
        self._config = config
        self._owns_client = http_client is None
        self._http = http_client or httpx.AsyncClient(
            timeout=config.timeout,
            follow_redirects=False,
            transport=transport or AsyncDefaultTransport(),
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
        payload, session_id = await self._send_rpc("initialize", params, protocol_version=None)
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
        payload, _ = await self._send_rpc(
            "tools/list", params, protocol_version=self._negotiated_protocol_version
        )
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
        payload, _ = await self._send_rpc(
            "tools/call", params, protocol_version=self._negotiated_protocol_version
        )
        return McpCallToolResult.from_dict(payload)

    async def list_resources(self, *, cursor: str | None = None) -> McpListResourcesResult:
        """List remote resources via MCP ``resources/list``."""
        params = {"cursor": cursor} if cursor is not None else None
        payload, _ = await self._send_rpc(
            "resources/list", params, protocol_version=self._negotiated_protocol_version
        )
        return McpListResourcesResult.from_dict(payload)

    async def read_resource(self, uri: str) -> McpReadResourceResult:
        """Read a remote MCP resource via ``resources/read``."""
        if not isinstance(uri, str) or not uri.strip():
            raise ValueError("Resource uri must be a non-empty string.")
        payload, _ = await self._send_rpc(
            "resources/read",
            {"uri": uri.strip()},
            protocol_version=self._negotiated_protocol_version,
        )
        return McpReadResourceResult.from_dict(payload)

    async def list_prompts(self, *, cursor: str | None = None) -> McpListPromptsResult:
        """List remote prompts via MCP ``prompts/list``."""
        params = {"cursor": cursor} if cursor is not None else None
        payload, _ = await self._send_rpc(
            "prompts/list", params, protocol_version=self._negotiated_protocol_version
        )
        return McpListPromptsResult.from_dict(payload)

    async def get_prompt(
        self,
        name: str,
        arguments: Mapping[str, str] | None = None,
    ) -> McpGetPromptResult:
        """Retrieve a rendered remote prompt via MCP ``prompts/get``."""
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Prompt name must be a non-empty string.")
        params: dict[str, Any] = {"name": name.strip()}
        if arguments is not None:
            params["arguments"] = {str(key): str(val) for key, val in arguments.items()}
        payload, _ = await self._send_rpc(
            "prompts/get", params, protocol_version=self._negotiated_protocol_version
        )
        return McpGetPromptResult.from_dict(payload)

    async def terminate_session(self) -> None:
        """Terminate the active Streamable-HTTP MCP session via HTTP ``DELETE``."""
        session_id = self._session_id
        self._session_id = None
        if not session_id:
            return
        headers = await self._build_headers(
            protocol_version=self._negotiated_protocol_version,
            session_id=session_id,
        )
        try:
            async with self._exchange("DELETE", headers) as response:
                if not response.is_success and response.status_code != _HTTP_NOT_FOUND:
                    body = await _read_mcp_payload_async(
                        response, max_bytes=self._config.max_response_bytes
                    )
                    _raise_for_http_error(response, body)
        except HTTP_LIBRARY_ERRORS as exc:
            raise HonuaMcpError(
                f"Failed to terminate MCP session: {to_transport_error(exc)}"
            ) from exc

    async def _send_rpc(
        self,
        method: str,
        params: Mapping[str, Any] | None,
        *,
        protocol_version: str | None,
    ) -> tuple[Mapping[str, Any], str | None]:
        request_id = next(self._id_counter)
        content = _build_rpc_envelope(method, params, request_id)
        headers = await self._build_headers(protocol_version=protocol_version, session_id=self._session_id)
        try:
            async with self._exchange("POST", headers, content) as response:
                session_id = response.headers.get(MCP_SESSION_HEADER)
                if not response.is_success:
                    err_body = await _read_mcp_payload_async(
                        response, max_bytes=self._config.max_response_bytes
                    )
                    _raise_for_http_error(response, err_body)
                payload = await _read_mcp_payload_async(
                    response,
                    max_bytes=self._config.max_response_bytes,
                    expected_id=request_id,
                )
                return _decode_rpc_result(response, payload, method=method), session_id
        except HTTP_LIBRARY_ERRORS as exc:
            raise HonuaMcpError(
                f"MCP transport error during '{method}': {to_transport_error(exc)}"
            ) from exc

    async def _send_notification(self, method: str, params: Mapping[str, Any] | None) -> None:
        content = _build_rpc_envelope(method, params, None)
        headers = await self._build_headers(
            protocol_version=self._negotiated_protocol_version,
            session_id=self._session_id,
        )
        try:
            async with self._exchange("POST", headers, content) as response:
                if not response.is_success:
                    body = await _read_mcp_payload_async(
                        response, max_bytes=self._config.max_response_bytes
                    )
                    _raise_for_http_error(response, body)
        except HTTP_LIBRARY_ERRORS as exc:
            raise HonuaMcpError(
                f"MCP transport error during notification '{method}': {to_transport_error(exc)}"
            ) from exc

    def _exchange(
        self, method: str, headers: Mapping[str, str], content: bytes | None = None
    ) -> AbstractAsyncContextManager[httpx.Response]:
        return self._http.stream(
            method, self._config.endpoint_url, headers=headers, content=content, follow_redirects=False
        )

    async def _build_headers(
        self,
        *,
        protocol_version: str | None,
        session_id: str | None,
    ) -> dict[str, str]:
        headers = _base_mcp_headers(
            self._config,
            protocol_version=protocol_version,
            session_id=session_id,
        )
        if self._config.auth_provider is not None:
            headers.update(await _resolve_async_auth_headers(self._config.auth_provider))
        return headers
