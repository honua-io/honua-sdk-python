"""WebSocket transport seam, URL normalization, security checks, and lazy websockets loader."""

from __future__ import annotations

import importlib
import inspect
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol
from urllib.parse import urlencode, urlsplit

import httpx

from honua_sdk._http import (
    INSECURE_HTTP_OPT_IN_ENV,
    _has_control_character,
    _insecure_http_opted_in_by_env,
    _is_loopback_host,
    ensure_secure_credential_transport,
    join_base_path,
)
from honua_sdk._masked_printing import print_without_credentials
from honua_sdk.errors import HonuaError

from ._events import DEFAULT_MAX_MESSAGE_BYTES, FeatureStreamError

FEATURE_STREAM_PATH = "/api/v1/streaming/features"
FEATURE_STREAM_CAPABILITIES_PATH = "/api/v1/streaming/features/capabilities"

WS_CLOSE_NORMAL = 1000
WS_CLOSE_POLICY_VIOLATION = 1008
WS_CLOSE_SERVICE_RESTART = 1012
_RETRYABLE_HANDSHAKE_STATUSES = frozenset({408, 429, 500, 502, 503, 504})

CredentialMode = Literal["anonymous", "authenticated"]
InsecurePolicy = Literal["forbid", "allow"]
HandshakeDisposition = Literal["retryable", "terminal"]


class WebSocketClosedError(HonuaError):
    """Raised by a :class:`WebSocketConnection` when the underlying socket closes."""

    def __init__(self, code: int | None = None, reason: str = "") -> None:
        self.code = code
        self.reason = reason
        detail = f" ({reason})" if reason else ""
        super().__init__(f"WebSocket closed with code {code}{detail}")


class WebSocketHandshakeError(HonuaError):
    """Raised when the WebSocket upgrade handshake fails."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        disposition: HandshakeDisposition = "terminal",
    ) -> None:
        self.status_code = status_code
        self.disposition: HandshakeDisposition = disposition
        super().__init__(message)

    @property
    def retryable(self) -> bool:
        return self.disposition == "retryable"


@print_without_credentials
@dataclass(frozen=True)
class WebSocketConnectRequest:
    """Connection parameters handed to a :data:`WebSocketConnectionFactory`."""

    url: str
    headers: Mapping[str, str] = field(default_factory=dict, repr=False)
    max_message_bytes: int = DEFAULT_MAX_MESSAGE_BYTES
    open_timeout_seconds: float = 30.0


class WebSocketConnection(Protocol):
    """Minimal async WebSocket protocol allowing dependency-free test doubles."""

    async def send(self, data: str) -> None:
        """Send a UTF-8 text frame."""

    async def recv(self) -> str | bytes:
        """Receive the next WebSocket frame or raise :class:`WebSocketClosedError`."""

    async def close(self, code: int = WS_CLOSE_NORMAL, reason: str = "") -> None:
        """Close the WebSocket connection cleanly."""


WebSocketConnectionFactory = Callable[[WebSocketConnectRequest], Awaitable[WebSocketConnection]]


@print_without_credentials
@dataclass(frozen=True)
class ResolvedStreamEndpoints:
    """Normalized WebSocket stream URL, SSE stream URL, and HTTP capabilities URL."""

    websocket_base_url: str
    capabilities_url: str
    sse_base_url: str = ""


def resolve_stream_endpoints(
    base_url: str,
    *,
    credential_mode: CredentialMode = "anonymous",
    insecure_policy: InsecurePolicy = "forbid",
) -> ResolvedStreamEndpoints:
    """Normalize *base_url* into WebSocket + HTTP stream endpoints and enforce transport security."""
    candidate = base_url.strip()
    if not candidate or _has_control_character(candidate):
        raise ValueError("base_url must be a non-empty URL without control characters.")
    parsed = httpx.URL(candidate)
    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https", "ws", "wss"} or not parsed.host:
        raise ValueError("base_url must use http://, https://, ws://, or wss:// with a valid host.")
    if parsed.username or parsed.password:
        raise ValueError("base_url must not embed userinfo credentials.")

    http_scheme = "https" if scheme in {"https", "wss"} else "http"
    ws_scheme = "wss" if http_scheme == "https" else "ws"
    http_base = parsed.copy_with(scheme=http_scheme, query=None, fragment=None)
    if credential_mode == "authenticated":
        _ensure_secure_websocket_transport(http_base, insecure_policy=insecure_policy)

    stream_path = _resolve_endpoint_path(http_base, FEATURE_STREAM_PATH)
    caps_path = _resolve_endpoint_path(http_base, FEATURE_STREAM_CAPABILITIES_PATH)
    ws_url = str(http_base.copy_with(scheme=ws_scheme, path=stream_path))
    sse_url = str(http_base.copy_with(scheme=http_scheme, path=stream_path))
    caps_url = str(http_base.copy_with(scheme=http_scheme, path=caps_path))
    return ResolvedStreamEndpoints(
        websocket_base_url=ws_url,
        capabilities_url=caps_url,
        sse_base_url=sse_url,
    )


def _resolve_endpoint_path(base: httpx.URL, target_path: str) -> str:
    clean_base = base.path.rstrip("/")
    if clean_base.endswith(FEATURE_STREAM_PATH):
        prefix = clean_base[: -len(FEATURE_STREAM_PATH)]
        return f"{prefix}{target_path}"
    return join_base_path(base, target_path)


def _ensure_secure_websocket_transport(
    http_equivalent: httpx.URL,
    *,
    insecure_policy: InsecurePolicy,
) -> None:
    if insecure_policy == "allow" or _insecure_http_opted_in_by_env():
        return
    if http_equivalent.scheme != "http" or _is_loopback_host(http_equivalent.host):
        return
    try:
        ensure_secure_credential_transport(http_equivalent, has_credentials=True)
    except ValueError as exc:
        raise ValueError(
            f"Refusing to send credentials over cleartext WebSocket/HTTP to {http_equivalent.host!r}. "
            "Use wss:// or https://, or opt in explicitly with "
            f"`allow_insecure_http=True` or {INSECURE_HTTP_OPT_IN_ENV}=1."
        ) from exc


def build_stream_connect_url(websocket_base_url: str, query_params: Mapping[str, str]) -> str:
    if not query_params:
        return websocket_base_url
    return f"{websocket_base_url}?{urlencode(query_params)}"


class _WebsocketsAdapter:
    """Thin adapter around a ``websockets`` client connection."""

    def __init__(self, socket: Any, closed_exc_type: type[BaseException]) -> None:
        self._socket = socket
        self._closed_exc_type = closed_exc_type

    async def send(self, data: str) -> None:
        try:
            await self._socket.send(data)
        except self._closed_exc_type as exc:
            raise _translate_closed(exc) from exc

    async def recv(self) -> str | bytes:
        try:
            frame = await self._socket.recv()
        except self._closed_exc_type as exc:
            raise _translate_closed(exc) from exc
        if isinstance(frame, str | bytes):
            return frame
        return bytes(frame)

    async def close(self, code: int = WS_CLOSE_NORMAL, reason: str = "") -> None:
        await self._socket.close(code=code, reason=reason)


def _translate_closed(exc: BaseException) -> WebSocketClosedError:
    rcvd = getattr(exc, "rcvd", None)
    code = getattr(rcvd, "code", None) if rcvd is not None else getattr(exc, "code", None)
    reason = getattr(rcvd, "reason", "") if rcvd is not None else getattr(exc, "reason", "")
    return WebSocketClosedError(
        code=code if isinstance(code, int) else None,
        reason=reason if isinstance(reason, str) else "",
    )


def _extract_handshake_status(exc: BaseException) -> int | None:
    response = getattr(exc, "response", None)
    status = getattr(response, "status_code", None) if response is not None else getattr(exc, "status_code", None)
    return status if isinstance(status, int) and not isinstance(status, bool) else None


def _translate_handshake_error(exc: BaseException) -> WebSocketHandshakeError:
    status_code = _extract_handshake_status(exc)
    disposition: HandshakeDisposition = (
        "retryable" if (status_code is None or status_code in _RETRYABLE_HANDSHAKE_STATUSES) else "terminal"
    )
    detail = f"HTTP {status_code}" if status_code is not None else type(exc).__name__
    return WebSocketHandshakeError(
        f"WebSocket handshake failed ({detail}).",
        status_code=status_code,
        disposition=disposition,
    )


def _import_websockets_modules() -> tuple[Any, type[BaseException], tuple[type[BaseException], ...]]:
    try:
        exceptions_mod = importlib.import_module("websockets.exceptions")
        closed_exc: type[BaseException] = exceptions_mod.ConnectionClosed
    except ModuleNotFoundError as exc:
        raise FeatureStreamError(
            "missing-dependency",
            "Real-time FeatureStream WebSockets require the optional 'realtime' dependency. "
            "Install it with: pip install 'honua-sdk[realtime]'",
        ) from exc
    handshake_types = tuple(
        exc_type
        for name in ("InvalidStatus", "InvalidStatusCode", "InvalidHandshake", "WebSocketException")
        if isinstance((exc_type := getattr(exceptions_mod, name, None)), type)
        and issubclass(exc_type, BaseException)
    )
    try:
        client_mod = importlib.import_module("websockets.asyncio.client")
    except ModuleNotFoundError:
        client_mod = importlib.import_module("websockets.client")
    return client_mod, closed_exc, handshake_types


def _without_redirects(connect: Any) -> Any:
    """Return *connect* so that it reports a redirected handshake instead of sending the headers on."""
    if not isinstance(connect, type):
        return connect

    class _DirectConnect(connect):  # type: ignore[misc]
        def process_redirect(self, exc: Exception) -> Exception:
            return exc

        def handle_redirect(self, uri: str) -> None:
            raise WebSocketHandshakeError("WebSocket handshake failed (redirected).")

    return _DirectConnect


async def default_websocket_connect(request: WebSocketConnectRequest) -> WebSocketConnection:
    """Open a WebSocket using the optional ``websockets`` package (imported lazily).

    A redirected handshake raises :class:`WebSocketHandshakeError`; the headers go only to ``request.url``.
    """
    client_mod, closed_exc, handshake_types = _import_websockets_modules()
    connect_fn = _without_redirects(client_mod.connect)
    headers = dict(request.headers)
    kwargs: dict[str, Any] = {
        "max_size": request.max_message_bytes,
        "open_timeout": request.open_timeout_seconds,
    }
    if client_mod.__name__ == "websockets.asyncio.client":
        kwargs["additional_headers"] = headers
    else:
        kwargs["extra_headers"] = headers
    reads_proxy_variables = "proxy" in inspect.signature(connect_fn).parameters
    if reads_proxy_variables and _is_loopback_host(urlsplit(request.url).hostname or ""):
        kwargs["proxy"] = None
    try:
        socket = await connect_fn(request.url, **kwargs)
    except closed_exc as exc:
        raise _translate_closed(exc) from exc
    except handshake_types as exc:
        raise _translate_handshake_error(exc) from exc
    return _WebsocketsAdapter(socket, closed_exc)
