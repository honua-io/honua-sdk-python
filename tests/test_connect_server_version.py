"""connect() finds the server version in every place where a server reports it."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from honua_sdk import async_connect, connect

pytestmark = pytest.mark.anyio

REPORTS = [
    ({"serverVersion": "2026.3.0"}, "2026.3.0"),
    ({"server": {"serverVersion": "2026.3.0", "apiVersion": "v1"}}, "2026.3.0"),
    ({"version": "1.4", "server": {"serverVersion": "2026.3.0"}}, "2026.3.0"),
    ({"serverVersion": None, "server": {"serverVersion": "2026.3.0"}}, "2026.3.0"),
    ({"serverVersion": "2026.4.0", "server": {"serverVersion": "2026.3.0"}}, "2026.4.0"),
    ({"version": "2026.3.0", "server": "honua"}, "2026.3.0"),
    ({"server": {"apiVersion": "v1"}}, None),
]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.parametrize("path", ["/api/v1/capabilities", "/api/v1/capabilities/manifest", "/healthz/ready"])
@pytest.mark.parametrize(("report", "version"), REPORTS)
async def test_the_server_version_is_found(path: str, report: dict[str, Any], version: str | None) -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=report) if request.url.path == path else httpx.Response(404)

    transport = httpx.MockTransport(answer)
    with connect("https://maps.example.test", transport=transport) as client:
        found = client.discovered_capabilities
    async with async_connect("https://maps.example.test", transport=transport) as async_client:
        found_async = async_client.discovered_capabilities
    assert found is not None and found_async is not None
    assert (found.server_version, found_async.server_version) == (version, version)
