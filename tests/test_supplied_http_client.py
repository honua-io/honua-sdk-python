"""``with_options`` keeps the caller's HTTP client and applies its overrides to each request."""

from __future__ import annotations

import inspect
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from honua_admin import AsyncHonuaAdminClient, HonuaAdminClient
from honua_sdk import AsyncHonuaClient, HonuaClient, HonuaError
from honua_sdk._async_retry import AsyncRetryTransport
from honua_sdk._retry import RetryTransport
from honua_sdk._geoprocessing_lifecycle import _fetch_approved_artifact_async, _fetch_approved_artifact_sync
from honua_sdk._portal_models import PortalClientConfig, PortalItem
from honua_sdk.async_geocoding import AsyncHonuaGeocodingClient
from honua_sdk.async_portal import AsyncHonuaPortalClient
from honua_sdk.geocoding import HonuaGeocodingClient
from honua_sdk.portal import HonuaPortalClient
from honua_sdk.protocols import SceneAccessFetchOptions
from honua_sdk.protocols._scene_transport import _fetch_public_endpoint_async, _fetch_public_endpoint_sync

_BASE_URL = "https://gis.example.test"
_CANDIDATES = {"candidates": [{"address": "1 Main St", "location": {"x": 1, "y": 2}, "score": 100}]}
_LOCATIONS = {
    "spatialReference": {"wkid": 4326},
    "locations": [{"address": "1 Main St", "location": {"x": 1, "y": 2}, "attributes": {"ResultID": 1}}],
}
_BODIES: dict[str, Any] = {
    "/query": {"features": []},
    "/findAddressCandidates": _CANDIDATES,
    "/geocodeAddresses": _LOCATIONS,
    "/sharing/rest/search": {"results": []},
    "/api/v1/admin/version": {"data": {"version": "2026.1.0", "metadataApiVersion": "v1", "serverTime": "2026-12-22T00:00:00Z"}},
}

_DATA_CALLS: dict[str, Callable[[Any], Any]] = {
    "data": lambda client: client.query_features("parcels", 0),
    "geocoding": lambda client: client.geocoder().forward_geocode("1 Main St"),
    "batch geocoding": lambda client: client.geocoder().batch_geocode(["1 Main St"]),
    "item search": lambda client: client.portal().search("parcels"),
}
_CALLS = [
    *((HonuaClient, httpx.Client, call) for call in _DATA_CALLS.values()),
    *((AsyncHonuaClient, httpx.AsyncClient, call) for call in _DATA_CALLS.values()),
    (HonuaAdminClient, httpx.Client, lambda client: client.get_version()),
    (AsyncHonuaAdminClient, httpx.AsyncClient, lambda client: client.get_version()),
]
_CALL_IDS = [
    *(f"sync {name}" for name in _DATA_CALLS),
    *(f"async {name}" for name in _DATA_CALLS),
    "sync admin",
    "async admin",
]
_CLIENTS = [
    (HonuaClient, httpx.Client),
    (AsyncHonuaClient, httpx.AsyncClient),
    (HonuaAdminClient, httpx.Client),
    (AsyncHonuaAdminClient, httpx.AsyncClient),
]


class _Server:
    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        body = next((body for suffix, body in _BODIES.items() if request.url.path.endswith(suffix)), {})
        return httpx.Response(200, json=body)


async def _finish(outcome: Any) -> Any:
    return await outcome if inspect.isawaitable(outcome) else outcome


@pytest.mark.anyio
@pytest.mark.parametrize(("client_type", "http_type", "call"), _CALLS, ids=_CALL_IDS)
async def test_shorter_timeout_keeps_the_supplied_client(client_type: Any, http_type: Any, call: Any) -> None:
    server = _Server()
    supplied = http_type(
        base_url=_BASE_URL, headers={"X-API-Key": "caller-key"}, transport=httpx.MockTransport(server)
    )
    clone = client_type(_BASE_URL, client=supplied).with_options(timeout=1, max_retries=2)

    await _finish(call(clone))

    (request,) = server.requests
    assert clone._client is supplied
    assert request.headers["X-API-Key"] == "caller-key"
    assert request.extensions["timeout"] == {"connect": 1, "read": 1, "write": 1, "pool": 1}
    assert request.extensions["honua_max_retries"] == 2


@pytest.mark.anyio
@pytest.mark.parametrize(("client_type", "http_type"), _CLIENTS)
@pytest.mark.parametrize("timeout", [1.0, 30.0, 60.0])
async def test_a_clone_never_owns_the_shared_client(client_type: Any, http_type: Any, timeout: float) -> None:
    original = client_type(_BASE_URL, transport=httpx.MockTransport(_Server()))
    clone = original.with_options(timeout=timeout)

    await _finish(clone.close())

    assert clone._client is original._client
    assert not original._client.is_closed
    await _finish(original.close())
    assert original._client.is_closed


@pytest.mark.parametrize(("client_type", "http_type"), _CLIENTS)
def test_changing_the_base_url_of_a_supplied_client_raises(client_type: Any, http_type: Any) -> None:
    supplied = http_type(base_url=_BASE_URL)
    client = client_type(_BASE_URL, client=supplied)

    for source in (client, client.with_options(timeout=1)):
        with pytest.raises(ValueError, match=r"base_url.*supplied"):
            source.with_options(base_url="https://other.example.test")


@pytest.mark.anyio
@pytest.mark.parametrize(("client_type", "http_type"), _CLIENTS)
async def test_a_new_base_url_keeps_the_sticky_timeout(client_type: Any, http_type: Any) -> None:
    server = _Server()
    original = client_type(_BASE_URL, transport=httpx.MockTransport(server))
    clone = original.with_options(timeout=2).with_options(base_url="https://other.example.test")

    call = _DATA_CALLS["data"] if client_type in (HonuaClient, AsyncHonuaClient) else lambda c: c.get_version()
    await _finish(call(clone))

    (request,) = server.requests
    assert request.url.host == "other.example.test"
    assert request.extensions["timeout"]["read"] == 2


@pytest.mark.anyio
@pytest.mark.parametrize("client_type", [HonuaClient, AsyncHonuaClient])
async def test_artifacts_from_another_origin_use_the_sticky_timeout(client_type: Any) -> None:
    server = _Server()
    clone = client_type(_BASE_URL, transport=httpx.MockTransport(server)).with_options(timeout=3)
    fetch: Any = _fetch_approved_artifact_sync if client_type is HonuaClient else _fetch_approved_artifact_async

    await _finish(fetch(clone, "https://files.example.test/result.tif"))

    assert server.requests[0].extensions["timeout"]["read"] == 3


@pytest.mark.anyio
@pytest.mark.parametrize("client_type", [HonuaAdminClient, AsyncHonuaAdminClient])
async def test_exports_from_another_origin_use_the_sticky_timeout(client_type: Any) -> None:
    from honua_admin import TransferRequestOptions

    server = _Server()
    clone = client_type(_BASE_URL, transport=httpx.MockTransport(server)).with_options(timeout=3)
    options = TransferRequestOptions(approved_download_origins=("https://files.example.test",))

    await _finish(clone.download_export("https://files.example.test/export.zip", request_options=options))

    assert server.requests[0].extensions["timeout"]["read"] == 3


async def _read_scene_asset(client: Any, url: str) -> None:
    fetch: Any = _fetch_public_endpoint_sync if isinstance(client, HonuaClient) else _fetch_public_endpoint_async
    await _finish(fetch(client, url, {"error_cls": HonuaError, "fetch_options": SceneAccessFetchOptions()}))


async def _read_artifact(client: Any, url: str) -> None:
    fetch: Any = _fetch_approved_artifact_sync if isinstance(client, HonuaClient) else _fetch_approved_artifact_async
    await _finish(fetch(client, url))


async def _download_export(client: Any, url: str) -> None:
    from honua_admin import TransferRequestOptions

    options = TransferRequestOptions(approved_download_origins=("https://files.example.test",))
    await _finish(client.download_export(url, request_options=options))


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("client_type", "http_type", "read"),
    [
        (HonuaClient, httpx.Client, _read_scene_asset),
        (AsyncHonuaClient, httpx.AsyncClient, _read_scene_asset),
        (HonuaClient, httpx.Client, _read_artifact),
        (AsyncHonuaClient, httpx.AsyncClient, _read_artifact),
        (HonuaAdminClient, httpx.Client, _download_export),
        (AsyncHonuaAdminClient, httpx.AsyncClient, _download_export),
    ],
)
async def test_other_origins_are_reached_over_the_routes_of_the_supplied_client_without_its_key(
    client_type: Any, http_type: Any, read: Any
) -> None:
    configured, files = _Server(), _Server()
    supplied = http_type(
        base_url=_BASE_URL,
        headers={"X-API-Key": "caller-key"},
        transport=httpx.MockTransport(configured),
        mounts={"all://files.example.test": httpx.MockTransport(files)},
    )

    await read(client_type(_BASE_URL, client=supplied), "https://files.example.test/file.zip")

    (request,) = files.requests
    assert configured.requests == []
    assert "x-api-key" not in request.headers
    assert not supplied.is_closed


class _RecoveringServer(_Server):
    """Loses one connection and refuses one request before it answers."""

    def __call__(self, request: httpx.Request) -> httpx.Response:
        answer = super().__call__(request)
        if len(self.requests) == 1:
            raise httpx.ConnectError("reset")
        return httpx.Response(503, headers={"Retry-After": "0"}) if len(self.requests) == 2 else answer


@pytest.mark.anyio
@pytest.mark.parametrize("client_type", [HonuaAdminClient, AsyncHonuaAdminClient])
@pytest.mark.parametrize("supplies_client", [True, False])
async def test_an_export_of_another_origin_is_retried_without_the_key(
    client_type: Any, supplies_client: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("honua_sdk._retry_core.random.uniform", lambda *_: 0.0)
    files = _RecoveringServer()
    is_async = client_type is AsyncHonuaAdminClient
    if supplies_client:
        retries = (AsyncRetryTransport if is_async else RetryTransport)(httpx.MockTransport(files))
        http_type = httpx.AsyncClient if is_async else httpx.Client
        client = client_type(_BASE_URL, client=http_type(headers={"X-API-Key": "k"}, transport=retries, base_url=_BASE_URL))
    else:
        client = client_type(_BASE_URL, api_key="k", transport=httpx.MockTransport(files))

    await _download_export(client, "https://files.example.test/file.zip")

    assert len(files.requests) == 3
    assert not any("x-api-key" in request.headers for request in files.requests)
_CONSTRUCTORS = [
    *_CLIENTS,
    (HonuaGeocodingClient, httpx.Client),
    (AsyncHonuaGeocodingClient, httpx.AsyncClient),
]


@pytest.mark.parametrize(("client_type", "http_type"), _CONSTRUCTORS)
@pytest.mark.parametrize("bound_to", ["https://other.example.test", "https://gis.example.test/other"])
def test_a_supplied_client_for_another_address_is_refused(client_type: Any, http_type: Any, bound_to: str) -> None:
    with pytest.raises(ValueError, match=r"names https://gis\.example\.test/, .* bound to https://"):
        client_type(_BASE_URL, client=http_type(base_url=bound_to))


@pytest.mark.anyio
@pytest.mark.parametrize(("client_type", "http_type"), _CONSTRUCTORS)
async def test_a_supplied_client_without_an_address_uses_the_base_url(client_type: Any, http_type: Any) -> None:
    server = _Server()
    client = client_type(f"{_BASE_URL}/gis", client=http_type(transport=httpx.MockTransport(server)))
    calls = {"Admin": lambda c: c.get_version(), "Geocoding": lambda c: c.forward_geocode("1 Main St")}
    call = next((call for name, call in calls.items() if name in client_type.__name__), _DATA_CALLS["data"])

    await _finish(call(client))

    assert str(server.requests[0].url).startswith(f"{_BASE_URL}/gis/")


_ITEM = {"id": "roads", "type": "Feature Service", "url": "/rest/services/roads/FeatureServer"}


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("portal_type", "http_type"),
    [(HonuaPortalClient, httpx.Client), (AsyncHonuaPortalClient, httpx.AsyncClient)],
)
@pytest.mark.parametrize("token", [None, "portal-token"])
async def test_a_feature_service_of_a_portal_is_read_over_the_supplied_client(
    portal_type: Any, http_type: Any, token: str | None
) -> None:
    server, unused = _Server(), _Server()
    supplied = http_type(
        timeout=7.0, transport=httpx.MockTransport(unused), mounts={"all://gis.example.test": httpx.MockTransport(server)}
    )
    portal = portal_type(f"{_BASE_URL}/portal", token=token, config=PortalClientConfig(client=supplied))

    opened = await _finish(portal.open_feature_service(PortalItem.from_dict(_ITEM)))
    await _finish(opened.feature_server.query(0))
    await _finish(opened.close())

    (request,) = server.requests
    assert unused.requests == []
    assert request.url.path == "/portal/rest/services/roads/FeatureServer/0/query"
    assert request.headers.get("authorization") == (f"Bearer {token}" if token else None)
    assert request.extensions["timeout"]["read"] == 7.0
    assert not supplied.is_closed


@pytest.mark.anyio
@pytest.mark.parametrize(("client_type", "http_type"), _CLIENTS[:2])
async def test_a_portal_of_a_client_reads_a_service_over_its_supplied_client(client_type: Any, http_type: Any) -> None:
    server, unused = _Server(), _Server()
    supplied = http_type(
        transport=httpx.MockTransport(unused), mounts={"all://gis.example.test": httpx.MockTransport(server)}
    )
    portal = client_type(_BASE_URL, client=supplied).portal(token="portal-token")

    opened = await _finish(portal.open_feature_service(PortalItem.from_dict(_ITEM)))
    await _finish(opened.feature_server.query(0))

    (request,) = server.requests
    assert unused.requests == []
    assert request.headers["authorization"] == "Bearer portal-token"


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("portal_type", "http_type"), [(HonuaPortalClient, httpx.Client), (AsyncHonuaPortalClient, httpx.AsyncClient)]
)
async def test_the_geocoder_of_an_opened_service_uses_the_address_of_the_service(portal_type: Any, http_type: Any) -> None:
    server = _Server()
    supplied = http_type(base_url=_BASE_URL, transport=httpx.MockTransport(server))
    portal = portal_type(f"{_BASE_URL}/portal", config=PortalClientConfig(client=supplied))
    item = PortalItem.from_dict(
        {"id": "a1", "type": "Feature Service", "url": f"{_BASE_URL}/portal/rest/services/parcels/FeatureServer"}
    )

    opened = await _finish(portal.open_feature_service(item))
    await _finish(opened.client.geocoder().forward_geocode("1 Main St"))

    assert server.requests[-1].url.path.startswith("/portal/rest/services/")
