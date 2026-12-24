"""Bounded JSON-RPC 2.0 and incremental SSE decoding helpers for MCP clients."""

from __future__ import annotations

import codecs
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import httpx

from honua_sdk._auth_core import normalize_auth_headers
from honua_sdk._error_text import error_details, explained_message
from honua_sdk._http import (
    _resolve_dynamic_auth_headers_async,
    build_sensitive_auth_headers,
    to_http_error,
)
from honua_sdk._json_parse_errors import JSON_PARSE_ERRORS
from honua_sdk._stream_bounds import _read_bounded, _read_bounded_async, _validate_content_length_bound
from honua_sdk.auth import AuthProvider
from honua_sdk.errors import HonuaError, TerminalFailureReceipt

from ._mcp_models import (
    MCP_PROTOCOL_VERSION_HEADER,
    MCP_SESSION_HEADER,
    HonuaMcpError,
    McpClientConfig,
)


async def _resolve_async_auth_headers(provider: Any) -> dict[str, str]:
    return await _resolve_dynamic_auth_headers_async(provider)


def _resolve_sync_auth_headers(provider: Any) -> dict[str, str]:
    if provider is None:
        return {}
    if not isinstance(provider, AuthProvider):
        raise TypeError("Sync HonuaMcpClient requires a synchronous AuthProvider.")
    return normalize_auth_headers(provider.auth_headers())


def _base_mcp_headers(
    config: McpClientConfig,
    *,
    protocol_version: str | None,
    session_id: str | None,
) -> dict[str, str]:
    headers: dict[str, str] = {
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }
    headers.update(config.extra_headers)
    headers.update(
        build_sensitive_auth_headers(
            api_key=config.api_key,
            bearer_token=config.bearer_token,
        )
    )
    if protocol_version:
        headers[MCP_PROTOCOL_VERSION_HEADER] = protocol_version
    if session_id:
        headers[MCP_SESSION_HEADER] = session_id
    return headers


@dataclass
class _SseRpcCollector:
    """Byte-bounded incremental SSE reader stopping as soon as the matching JSON-RPC event arrives."""

    max_bytes: int
    expected_id: int | None = None
    data_lines: list[str] = field(default_factory=list)
    total_bytes: int = 0
    fallback: str | None = None
    _decoder: codecs.IncrementalDecoder = field(
        default_factory=lambda: codecs.getincrementaldecoder("utf-8")(errors="replace"),
        init=False,
        repr=False,
    )
    _pending: str = field(default="", init=False, repr=False)

    def _add_bytes(self, count: int, status_code: int) -> None:
        self.total_bytes += count
        if self.total_bytes > self.max_bytes:
            raise HonuaMcpError(
                f"MCP response exceeded maximum allowed size of {self.max_bytes} bytes.",
                details={"status_code": status_code},
            )

    def _check_event(self, payload: str) -> str | None:
        stripped = payload.strip()
        if not stripped:
            return None
        try:
            parsed = json.loads(stripped)
        except JSON_PARSE_ERRORS:
            return None
        if not isinstance(parsed, Mapping) or ("result" not in parsed and "error" not in parsed):
            return None
        if self.expected_id is not None:
            return stripped if parsed.get("id") == self.expected_id else None
        if self.fallback is None:
            self.fallback = stripped
        return stripped

    def _process_line(self, line: str) -> str | None:
        if not line:
            if not self.data_lines:
                return None
            joined = "\n".join(self.data_lines)
            self.data_lines.clear()
            return self._check_event(joined)
        if line.startswith(":"):
            return None
        field_name, sep, value = line.partition(":")
        if sep and value.startswith(" "):
            value = value[1:]
        if field_name == "data":
            self.data_lines.append(value)
        return None

    def feed_chunk(self, chunk: bytes, status_code: int) -> str | None:
        if not chunk:
            return None
        self._add_bytes(len(chunk), status_code)
        text = self._pending + self._decoder.decode(chunk, final=False)
        if text.endswith("\r"):
            carry = "\r"
            text = text[:-1]
        else:
            carry = ""
        parts = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        self._pending = parts.pop() + carry
        for line in parts:
            matched = self._process_line(line)
            if matched is not None:
                return matched
        return None

    def finalize(self) -> str | None:
        tail = self._pending + self._decoder.decode(b"", final=True)
        self._pending = ""
        if tail:
            for line in tail.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
                matched = self._process_line(line)
                if matched is not None:
                    return matched
        if self.data_lines:
            joined = "\n".join(self.data_lines)
            self.data_lines.clear()
            matched = self._check_event(joined)
            if matched is not None:
                return matched
        return self.fallback


def extract_sse_jsonrpc_payload(body: str, expected_id: int | None = None) -> str | None:
    """Extract the matching JSON-RPC response payload from an MCP ``text/event-stream`` string."""
    encoded = body.encode("utf-8")
    collector = _SseRpcCollector(max_bytes=len(encoded) + 4096, expected_id=expected_id)
    matched = collector.feed_chunk(encoded, 200)
    if matched is not None and expected_id is not None:
        return matched
    return collector.finalize()


def _is_sse_response(response: httpx.Response) -> bool:
    content_type = (response.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
    return content_type == "text/event-stream"


def _attach_response_bytes(response: httpx.Response, text: str) -> None:
    response._content = text.encode("utf-8")


def _read_mcp_payload_sync(
    response: httpx.Response,
    *,
    max_bytes: int,
    expected_id: int | None = None,
) -> str:
    try:
        _validate_content_length_bound(response, max_bytes)
    except HonuaError as exc:
        raise HonuaMcpError(
            f"MCP response exceeded maximum allowed size of {max_bytes} bytes.",
            details={"status_code": response.status_code},
        ) from exc

    if _is_sse_response(response):
        collector = _SseRpcCollector(max_bytes=max_bytes, expected_id=expected_id)
        for chunk in response.iter_bytes():
            matched = collector.feed_chunk(chunk, response.status_code)
            if matched is not None:
                _attach_response_bytes(response, matched)
                return matched
        final = collector.finalize()
        if final is None:
            _attach_response_bytes(response, "")
            raise HonuaMcpError(
                "MCP SSE stream did not contain a JSON-RPC response event.",
                details={"status_code": response.status_code},
            )
        _attach_response_bytes(response, final)
        return final

    try:
        raw = _read_bounded(response, max_bytes)
    except HonuaError as exc:
        raise HonuaMcpError(
            f"MCP response exceeded maximum allowed size of {max_bytes} bytes.",
            details={"status_code": response.status_code},
        ) from exc
    return raw.decode("utf-8", errors="replace")


async def _read_mcp_payload_async(
    response: httpx.Response,
    *,
    max_bytes: int,
    expected_id: int | None = None,
) -> str:
    try:
        _validate_content_length_bound(response, max_bytes)
    except HonuaError as exc:
        raise HonuaMcpError(
            f"MCP response exceeded maximum allowed size of {max_bytes} bytes.",
            details={"status_code": response.status_code},
        ) from exc

    if _is_sse_response(response):
        collector = _SseRpcCollector(max_bytes=max_bytes, expected_id=expected_id)
        async for chunk in response.aiter_bytes():
            matched = collector.feed_chunk(chunk, response.status_code)
            if matched is not None:
                _attach_response_bytes(response, matched)
                return matched
        final = collector.finalize()
        if final is None:
            _attach_response_bytes(response, "")
            raise HonuaMcpError(
                "MCP SSE stream did not contain a JSON-RPC response event.",
                details={"status_code": response.status_code},
            )
        _attach_response_bytes(response, final)
        return final

    try:
        raw = await _read_bounded_async(response, max_bytes)
    except HonuaError as exc:
        raise HonuaMcpError(
            f"MCP response exceeded maximum allowed size of {max_bytes} bytes.",
            details={"status_code": response.status_code},
        ) from exc
    return raw.decode("utf-8", errors="replace")


def _receipt_from_response(response: httpx.Response) -> TerminalFailureReceipt | None:
    if not hasattr(response, "_content"):
        response._content = b""
    return to_http_error(response).receipt


def _raise_rpc_error(err: Mapping[str, Any], *, response: httpx.Response, fallback_label: str) -> None:
    raw_code = err.get("code")
    rpc_code = int(raw_code) if isinstance(raw_code, int) and not isinstance(raw_code, bool) else None
    raw_msg = err.get("message")
    msg = str(raw_msg) if isinstance(raw_msg, str) and raw_msg.strip() else f"{fallback_label} {rpc_code}."
    data = err.get("data")
    data_body = data if isinstance(data, Mapping) else {"detail": data}
    explanations = error_details({"error": err}) + error_details(data_body)
    raise HonuaMcpError(
        explained_message(msg, explanations),
        details={
            "status_code": response.status_code,
            "rpc_code": rpc_code,
            "rpc_data": data,
            "receipt": _receipt_from_response(response),
        },
    )


def _raise_for_http_error(response: httpx.Response, payload_text: str) -> None:
    _attach_response_bytes(response, payload_text)
    try:
        rpc = json.loads(payload_text)
    except JSON_PARSE_ERRORS:
        rpc = None
    if isinstance(rpc, Mapping) and isinstance(rpc.get("error"), Mapping):
        _raise_rpc_error(rpc["error"], response=response, fallback_label="MCP request failed with JSON-RPC error")
    error = to_http_error(response)
    raise HonuaMcpError(
        f"MCP HTTP request failed with status {response.status_code}: "
        f"{explained_message(error.message, error.details)}",
        details={
            "status_code": response.status_code,
            "receipt": error.receipt,
        },
    )


def _decode_rpc_result(response: httpx.Response, json_payload: str, *, method: str) -> Mapping[str, Any]:
    try:
        envelope = json.loads(json_payload)
    except JSON_PARSE_ERRORS as exc:
        raise HonuaMcpError(
            f"MCP server returned malformed JSON-RPC payload for '{method}'.",
            details={"status_code": response.status_code},
        ) from exc
    if not isinstance(envelope, Mapping):
        raise HonuaMcpError(
            f"MCP server returned non-object JSON-RPC envelope for '{method}'.",
            details={"status_code": response.status_code},
        )
    raw_error = envelope.get("error")
    if isinstance(raw_error, Mapping):
        _raise_rpc_error(
            raw_error,
            response=response,
            fallback_label=f"MCP JSON-RPC call '{method}' failed with code",
        )
    result = envelope.get("result")
    if not isinstance(result, Mapping):
        raise HonuaMcpError(
            f"MCP server response for '{method}' did not contain a JSON object result.",
            details={"status_code": response.status_code},
        )
    return result


def _build_rpc_envelope(method: str, params: Mapping[str, Any] | None, request_id: int | None) -> bytes:
    envelope: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
    if request_id is not None:
        envelope["id"] = request_id
    if params is not None:
        envelope["params"] = dict(params)
    return json.dumps(envelope, separators=(",", ":")).encode("utf-8")
