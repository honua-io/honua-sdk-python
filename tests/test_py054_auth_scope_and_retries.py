"""Two-host credential-scoping and retry-declaration tests across SDK clients."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import httpx
import pytest
from honua_admin import AsyncHonuaAdminClient, HonuaAdminClient
from honua_admin.raw import AsyncRawAdminClient, AsyncRawClientOptions, RawAdminClient, RawClientOptions

from honua_sdk import AsyncHonuaClient, HonuaClient, HonuaError
from honua_sdk._portal_models import PortalClientConfig
from honua_sdk._retry_core import (
    READ_REQUEST_EXTENSION,
    REPEATABLE_WRITE_EXTENSION,
    _DEFAULT_RETRY_METHODS,
    should_retry_request,
)
from honua_sdk._stream_bounds import resolve_client_request_url
from honua_sdk.async_geocoding import AsyncHonuaGeocodingClient
from honua_sdk.async_portal import AsyncHonuaPortalClient
from honua_sdk.geocoding import HonuaGeocodingClient
from honua_sdk.portal import HonuaPortalClient

_PRIMARY = "https://primary.example.test"
_FOREIGN = "https://foreign.example.test"
_SECRET = "test-api-key-value"


class _Recorder:
    def __init__(self, *, redirect_to_foreign: bool = False) -> None:
        self.redirect_to_foreign = redirect_to_foreign
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.redirect_to_foreign and request.url.host == "primary.example.test":
            return httpx.Response(302, headers={"Location": f"{_FOREIGN}/target"})
        return httpx.Response(200, json={"services": [], "folders": [], "candidates": [], "status": "ok"})


def _has_secret_header(headers: Mapping[str, str]) -> bool:
    lowered = {name.lower(): value for name, value in headers.items()}
    return lowered.get("x-api-key") == _SECRET or _SECRET in lowered.get("authorization", "")


def _assert_redirect_strips_credentials(recorder: _Recorder) -> None:
    assert len(recorder.requests) == 2
    assert recorder.requests[0].url.host == "primary.example.test"
    assert _has_secret_header(recorder.requests[0].headers)
    assert recorder.requests[1].url.host == "foreign.example.test"
    assert not _has_secret_header(recorder.requests[1].headers)


def test_sync_clients_strip_credentials_on_cross_origin_redirect() -> None:
    for factory in (
        lambda t: HonuaClient(_PRIMARY, api_key=_SECRET, follow_redirects=True, transport=t),
        lambda t: HonuaAdminClient(_PRIMARY, api_key=_SECRET, follow_redirects=True, transport=t),
        lambda t: HonuaPortalClient(
            _PRIMARY, config=PortalClientConfig(api_key=_SECRET, follow_redirects=True, transport=t)
        ),
        lambda t: RawAdminClient(
            _PRIMARY, options=RawClientOptions(api_key=_SECRET, follow_redirects=True, transport=t)
        ),
    ):
        recorder = _Recorder(redirect_to_foreign=True)
        with factory(httpx.MockTransport(recorder)) as client:
            if isinstance(client, HonuaClient):
                client._request("GET", "/rest/services")
            elif isinstance(client, HonuaAdminClient):
                client._request("GET", "/api/v1/admin/folders")
            elif isinstance(client, RawAdminClient):
                client._admin._request("GET", "/api/v1/admin/folders")
            else:
                client._client.get("/sharing/rest/portals/self")
        _assert_redirect_strips_credentials(recorder)


@pytest.mark.anyio
async def test_async_clients_strip_credentials_on_cross_origin_redirect() -> None:
    for factory in (
        lambda t: AsyncHonuaClient(_PRIMARY, api_key=_SECRET, follow_redirects=True, transport=t),
        lambda t: AsyncHonuaAdminClient(_PRIMARY, api_key=_SECRET, follow_redirects=True, transport=t),
        lambda t: AsyncHonuaPortalClient(
            _PRIMARY, config=PortalClientConfig(api_key=_SECRET, follow_redirects=True, transport=t)
        ),
        lambda t: AsyncRawAdminClient(
            _PRIMARY, options=AsyncRawClientOptions(api_key=_SECRET, follow_redirects=True, transport=t)
        ),
    ):
        recorder = _Recorder(redirect_to_foreign=True)
        async with factory(httpx.MockTransport(recorder)) as client:
            if isinstance(client, AsyncHonuaClient):
                await client._request("GET", "/rest/services")
            elif isinstance(client, AsyncHonuaAdminClient):
                await client._request("GET", "/api/v1/admin/folders")
            elif isinstance(client, AsyncRawAdminClient):
                await client._admin._request("GET", "/api/v1/admin/folders")
            else:
                await client._client.get("/sharing/rest/portals/self")
        _assert_redirect_strips_credentials(recorder)


@pytest.mark.anyio
async def test_geocoding_clients_do_not_follow_cross_origin_redirects() -> None:
    sync_rec = _Recorder(redirect_to_foreign=True)
    with HonuaGeocodingClient(_PRIMARY, api_key=_SECRET, transport=httpx.MockTransport(sync_rec)) as client:
        resp = client._client.get("/rest/services/World/GeocodeServer/findAddressCandidates")
        assert resp.status_code == 302
    assert len(sync_rec.requests) == 1
    assert sync_rec.requests[0].url.host == "primary.example.test"

    async_rec = _Recorder(redirect_to_foreign=True)
    async with AsyncHonuaGeocodingClient(
        _PRIMARY, api_key=_SECRET, transport=httpx.MockTransport(async_rec)
    ) as client:
        resp = await client._client.get("/rest/services/World/GeocodeServer/findAddressCandidates")
        assert resp.status_code == 302
    assert len(async_rec.requests) == 1
    assert async_rec.requests[0].url.host == "primary.example.test"


def test_cross_origin_absolute_continuation_is_refused() -> None:
    with pytest.raises(HonuaError, match="outside the client's configured origin"):
        resolve_client_request_url(httpx.URL(_PRIMARY), f"{_FOREIGN}/next")
    resolved = resolve_client_request_url(httpx.URL(_PRIMARY), f"{_PRIMARY}/rest/services?f=json")
    assert resolved.host == "primary.example.test"


def test_retry_eligibility_requires_explicit_declaration_for_posts() -> None:
    plain_post = httpx.Request("POST", f"{_PRIMARY}/api/v1/workflows/pub/runs", json={"idempotencyKey": "k1"})
    assert not should_retry_request(plain_post, _DEFAULT_RETRY_METHODS)

    read_post = httpx.Request(
        "POST",
        f"{_PRIMARY}/rest/services/parcels/FeatureServer/0/query",
        extensions={READ_REQUEST_EXTENSION: True},
    )
    assert should_retry_request(read_post, _DEFAULT_RETRY_METHODS)

    repeatable_post = httpx.Request(
        "POST",
        f"{_PRIMARY}/api/v1/items",
        extensions={REPEATABLE_WRITE_EXTENSION: True},
    )
    assert should_retry_request(repeatable_post, _DEFAULT_RETRY_METHODS)


def test_clients_default_to_follow_redirects_false() -> None:
    def _noop(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={})

    transport = httpx.MockTransport(_noop)
    clients: list[Any] = [
        HonuaClient(_PRIMARY, transport=transport),
        HonuaAdminClient(_PRIMARY, transport=transport),
        HonuaPortalClient(_PRIMARY, config=PortalClientConfig(transport=transport)),
        HonuaGeocodingClient(_PRIMARY, transport=transport),
        RawAdminClient(_PRIMARY, options=RawClientOptions(transport=transport)),
    ]
    for client in clients:
        try:
            http = client._admin._client if isinstance(client, RawAdminClient) else client._client
            assert http.follow_redirects is False
        finally:
            client.close()
