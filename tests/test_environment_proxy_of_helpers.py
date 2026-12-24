"""The calls that open an HTTP client of their own use the proxy that the environment names."""

from __future__ import annotations

import inspect
from collections.abc import Callable, Iterator
from contextlib import suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from typing import Any

import httpx
import pytest

from honua_admin import AsyncHonuaAdminClient, HonuaAdminClient
from honua_sdk import HonuaError, diagnostics
from honua_sdk._async_cog import AsyncCogSession
from honua_sdk._cog import CogSession
from honua_sdk._default_transport import AsyncRetryingClientRoutes, RetryingClientRoutes
from honua_sdk._oauth_common import OAuthEndpointRequest, post_revocation_form, post_revocation_form_async
from honua_sdk._oauth_discovery import OidcDiscovery
from honua_sdk.agent_tools.mcp_client import AsyncHonuaMcpClient, HonuaMcpClient, McpClientConfig
from honua_sdk.auth import RefreshableBearerTokenProvider
from honua_sdk.diagnostics import DiagnosticSafetyError
from honua_sdk.realtime import AsyncFeatureStreamClient, FeatureStreamConfig

pytestmark = pytest.mark.anyio

_SERVER = "https://gis.example.test"
_REVOCATION = OAuthEndpointRequest(f"{_SERVER}/revoke", {"token": "t"}, timeout_seconds=5.0)


class _Tunnel(BaseHTTPRequestHandler):
    """Refuses every tunnel and records where it would have led."""

    targets: list[str]

    def do_CONNECT(self) -> None:
        type(self).targets.append(self.path)
        self.send_error(403)

    def log_message(self, *_: Any) -> None:
        return


@pytest.fixture
def tunnel_targets(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    targets: list[str] = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), type("Handler", (_Tunnel,), {"targets": targets}))
    Thread(target=server.serve_forever, daemon=True).start()
    for name in ("ALL_PROXY", "NO_PROXY", "all_proxy", "no_proxy", "https_proxy"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HTTPS_PROXY", f"http://127.0.0.1:{server.server_port}")
    yield targets
    server.shutdown()
    server.server_close()


def _stream(**options: Any) -> AsyncFeatureStreamClient:
    return AsyncFeatureStreamClient(FeatureStreamConfig(_SERVER, open_timeout_seconds=5.0, **options))


def _replay() -> Any:
    bundle = diagnostics.create_diagnostic_bundle(
        content_classification="internal",
        redaction_acknowledged=True,
        share_with_support=False,
        bundle_id="doctor-replay-proxy",
        granted_by="test",
        exchanges=[{"method": "GET", "url": "https://source.test/healthz/ready"}],
    )
    return diagnostics.replay_diagnostic_bundle(bundle, _SERVER)


_CALLS: dict[str, Callable[[], Any]] = {
    "diagnostics": lambda: diagnostics.probe_capabilities(_SERVER),
    "diagnostics replay": _replay,
    "MCP": lambda: HonuaMcpClient(McpClientConfig(_SERVER)).initialize(),
    "async MCP": lambda: AsyncHonuaMcpClient(McpClientConfig(_SERVER)).initialize(),
    "event stream": lambda: _stream(transport="sse").connect(),
    "stream capabilities": lambda: _stream().get_capabilities(),
    "sign-in discovery": lambda: OidcDiscovery.discover(_SERVER),
    "async sign-in discovery": lambda: OidcDiscovery.discover_async(_SERVER),
    "token revocation": lambda: post_revocation_form(_REVOCATION),
    "async token revocation": lambda: post_revocation_form_async(_REVOCATION),
    "raster file": lambda: CogSession.open(f"{_SERVER}/a.tif").inspect(),
    "async raster file": lambda: AsyncCogSession.open(f"{_SERVER}/a.tif").inspect(),
}


@pytest.mark.parametrize("name", _CALLS)
async def test_the_call_asks_the_proxy_for_a_tunnel(name: str, tunnel_targets: list[str]) -> None:
    with suppress(HonuaError, DiagnosticSafetyError):
        outcome = _CALLS[name]()
        if inspect.isawaitable(outcome):
            await outcome

    assert set(tunnel_targets) == {"gis.example.test:443"}


@pytest.mark.parametrize(
    ("client_type", "routes_type"),
    [(HonuaAdminClient, RetryingClientRoutes), (AsyncHonuaAdminClient, AsyncRetryingClientRoutes)],
    ids=["sync", "async"],
)
async def test_the_connections_of_a_client_come_without_its_renewal_of_credentials(client_type: Any, routes_type: Any) -> None:
    renewals: list[str] = []

    def renew() -> str:
        renewals.append("token")
        return "token"

    def refuse(_: httpx.Request) -> httpx.Response:
        return httpx.Response(401)

    client = client_type(
        _SERVER, auth_provider=RefreshableBearerTokenProvider(renew), transport=httpx.MockTransport(refuse)
    )
    request = httpx.Request("GET", f"{_SERVER}/export")

    if client_type is HonuaAdminClient:
        response = routes_type(client._client).handle_request(request)
    else:
        response = await routes_type(client._client).handle_async_request(request)

    assert response.status_code == 401
    assert renewals == []
    assert client._client._transport._auth_refresh is not None
