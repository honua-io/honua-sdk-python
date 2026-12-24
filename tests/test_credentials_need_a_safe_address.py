"""A credential goes to the configured origin only, and over plain HTTP only when the caller opts in."""

from __future__ import annotations

import importlib
import inspect
from collections.abc import Callable
from typing import Any
from urllib.parse import quote

import httpx
import pytest

from honua_admin import AsyncHonuaAdminClient, CreateSecureConnectionRequest, HonuaAdminClient
from honua_sdk import AsyncHonuaClient, HonuaClient, HonuaError
from honua_sdk.agent_tools.mcp_client import AsyncHonuaMcpClient, HonuaMcpClient, McpClientConfig
from honua_sdk.async_geocoding import AsyncHonuaGeocodingClient
from honua_sdk.async_portal import AsyncHonuaPortalClient
from honua_sdk.auth import ClientCredentialsAuthProvider, ClientCredentialsConfig
from honua_sdk.cog import AsyncCogSession, CogSession, CogSessionOptions, HonuaCogError
from honua_sdk.geocoding import HonuaGeocodingClient
from honua_sdk._portal_models import PortalClientConfig
from honua_sdk.portal import HonuaPortalClient
from honua_sdk.realtime import FeatureStreamConfig

pytestmark = pytest.mark.anyio

_CONFIGURED = "https://data.example.test"
_PLAIN = "http://data.example.test"
_KEY = {"X-API-Key": "key"}
_CLIENTS = [HonuaClient, AsyncHonuaClient]


async def _finish(outcome: Any) -> Any:
    return await outcome if inspect.isawaitable(outcome) else outcome


class _Redirect:
    """Sends every request on to another origin and records what arrives there."""

    def __init__(self, status: int = 307, *, keeps_query: bool = False) -> None:
        self.status = status
        self.keeps_query = keeps_query
        self.arrived: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "other.example.test":
            self.arrived.append(request)
            return httpx.Response(200, json={})
        target = request.url.raw_path.decode() if self.keeps_query else request.url.path
        return httpx.Response(self.status, headers={"Location": f"https://other.example.test{target}"})


def _supplied(client_type: Any, handler: Any, **options: Any) -> Any:
    kind = httpx.AsyncClient if client_type.__name__.startswith("Async") else httpx.Client
    return kind(transport=httpx.MockTransport(handler), base_url=_CONFIGURED, follow_redirects=True, **options)


@pytest.mark.parametrize("client_type", [HonuaPortalClient, AsyncHonuaPortalClient])
@pytest.mark.parametrize("supplied", [True, False], ids=["supplied client", "own client"])
async def test_a_password_is_not_sent_on_to_another_origin(client_type: Any, *, supplied: bool) -> None:
    server = _Redirect()
    own = {"transport": httpx.MockTransport(server), "follow_redirects": True}
    config = PortalClientConfig(**({"client": _supplied(client_type, server)} if supplied else own))
    portal = client_type(_CONFIGURED, config=config)

    with pytest.raises(HonuaError):
        await _finish(portal.generate_token("user", "password"))

    assert server.arrived == []


@pytest.mark.parametrize("client_type", _CLIENTS)
@pytest.mark.parametrize("name", ["X-API-Key", "X-Honua-Token", "Cookie", "Proxy-Authorization", "X-Client-Secret", "Ocp-Apim-Subscription-Key", "X-Custom"])
async def test_no_credential_header_follows_a_redirect(client_type: Any, name: str) -> None:
    server = _Redirect(302)
    client = client_type(_CONFIGURED, transport=httpx.MockTransport(server), follow_redirects=True)

    await _finish(client._request("GET", "/items", extra_headers={name: "secret", "Accept-Language": "haw"}))

    (request,) = server.arrived
    assert (name in request.headers, request.headers["Accept-Language"]) == (False, "haw")


@pytest.mark.parametrize("client_type", _CLIENTS)
@pytest.mark.parametrize(
    ("client_options", "call"),
    [
        ({}, {"extra_headers": _KEY}),
        ({}, {"params": {"api_key": "secret"}}),
        ({"headers": _KEY}, {}),
        ({"headers": {"X-Functions-Key": "secret"}}, {}),
        ({"auth": ("user", "password")}, {}),
        ({"cookies": {"session": "secret"}}, {}),
        ({"params": {"api_key": "secret"}}, {}),
    ],
    ids=["header of the call", "parameter of the call", "header", "gateway key", "basic auth", "cookie", "parameter"],
)
async def test_a_supplied_client_follows_no_redirect_with_a_credential(
    client_type: Any, client_options: dict[str, Any], call: dict[str, Any]
) -> None:
    server = _Redirect()
    client = client_type(_CONFIGURED, client=_supplied(client_type, server, **client_options))

    with pytest.raises(HonuaError):
        await _finish(client._request("GET", "/items", **call))

    assert server.arrived == []


@pytest.mark.parametrize("client_type", _CLIENTS)
@pytest.mark.parametrize("name", ["token", "api_key", "X-Amz-Signature"])
async def test_no_credential_parameter_follows_a_redirect(client_type: Any, name: str) -> None:
    server = _Redirect(302, keeps_query=True)
    client = client_type(_CONFIGURED, transport=httpx.MockTransport(server), follow_redirects=True)

    with pytest.raises(HonuaError, match="repeats a credential"):
        await _finish(client.query_features("parcels", 0, extra_params={name: "a secret/value"}))

    assert server.arrived == []


@pytest.mark.parametrize("client_type", _CLIENTS)
async def test_a_credential_does_not_travel_inside_another_parameter(client_type: Any) -> None:
    arrived: list[str] = []

    def server(request: httpx.Request) -> httpx.Response:
        arrived.append(request.url.host)
        back = quote(str(request.url), safe="")
        return httpx.Response(302, headers={"Location": f"https://login.example.test/?return={back}"})

    client = client_type(_CONFIGURED, transport=httpx.MockTransport(server), follow_redirects=True)

    with pytest.raises(HonuaError, match="repeats a credential"):
        await _finish(client._request("GET", "/items", params={"api_key": "a secret/+value"}))

    assert arrived == ["data.example.test"]


@pytest.mark.parametrize("client_type", _CLIENTS)
async def test_a_redirect_to_a_presigned_address_is_followed(client_type: Any) -> None:
    def server(request: httpx.Request) -> httpx.Response:
        if request.url.host == "files.example.test":
            return httpx.Response(200, json={"arrived": str(request.url.query)})
        return httpx.Response(302, headers={"Location": "https://files.example.test/a?X-Amz-Signature=signed"})

    client = client_type(_CONFIGURED, transport=httpx.MockTransport(server), follow_redirects=True)

    response = await _finish(client._request("GET", "/items", params={"api_key": "secret"}))

    assert "X-Amz-Signature=signed" in response.json()["arrived"]


@pytest.mark.parametrize("client_type", _CLIENTS)
@pytest.mark.parametrize(
    "send",
    [
        lambda client: client.portal(token="secret").search("roads"),
        lambda client: client.portal().generate_token("user", "password"),
        lambda client: client.geocoder().batch_geocode(["1 Main St"]),
    ],
    ids=["portal search", "portal sign-in", "batch geocoding"],
)
async def test_the_parts_of_a_client_follow_a_redirect_at_its_origin(client_type: Any, send: Any) -> None:
    arrived: list[str] = []

    def server(request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith("/moved"):
            arrived.append(request.method)
            return httpx.Response(200, json={"token": "t", "expires": 1, "results": [], "locations": []})
        return httpx.Response(307, headers={"Location": f"/moved{request.url.raw_path.decode()}"})

    client = client_type(_CONFIGURED, transport=httpx.MockTransport(server), follow_redirects=True)

    await _finish(send(client))

    assert len(arrived) == 1


@pytest.mark.parametrize("client_type", _CLIENTS)
async def test_an_anonymous_read_still_follows_a_redirect(client_type: Any) -> None:
    server = _Redirect()
    client = client_type(_CONFIGURED, client=_supplied(client_type, server))

    await _finish(client._request("GET", "/items"))

    assert len(server.arrived) == 1


def test_a_client_secret_is_not_sent_on_to_another_address() -> None:
    server = _Redirect()
    config = ClientCredentialsConfig(token_endpoint=f"{_CONFIGURED}/token", client_id="app", client_secret="secret")
    provider = ClientCredentialsAuthProvider(config, client=_supplied(HonuaClient, server))

    with pytest.raises(HonuaError):
        provider.auth_headers()

    assert server.arrived == []


_PLAIN_CALLS: dict[str, tuple[Any, Any, Callable[[Any], Any]]] = {
    "read": (HonuaClient, AsyncHonuaClient, lambda client: client.list_services(extra_headers=_KEY)),
    "token parameter": (
        HonuaClient,
        AsyncHonuaClient,
        lambda client: client._request("GET", "/rest/services", params={"token": "secret"}),
    ),
    "token in a long query": (
        HonuaClient,
        AsyncHonuaClient,
        lambda client: client.query_features("parcels", 0, where="1=1 " * 1000, extra_params={"token": "secret"}),
    ),
    "key in the path": (HonuaClient, AsyncHonuaClient, lambda client: client._request("GET", "/items?api_key=secret")),
    "admin": (HonuaAdminClient, AsyncHonuaAdminClient, lambda client: client.get_version(extra_headers=_KEY)),
    "password of a data connection": (
        HonuaAdminClient,
        AsyncHonuaAdminClient,
        lambda client: client.create_connection(CreateSecureConnectionRequest(name="gis", password="secret")),
    ),
    "password in a JSON body": (
        HonuaClient,
        AsyncHonuaClient,
        lambda client: client._request("POST", "/items", json_body={"steps": [{"login": {"password": "secret"}}]}),
    ),
    "secret in JSON text": (
        HonuaClient,
        AsyncHonuaClient,
        lambda client: client._request("POST", "/items", content=b' {"clientSecrets": ["secret"]}'),
    ),
    "geocoding": (
        HonuaGeocodingClient,
        AsyncHonuaGeocodingClient,
        lambda client: client.forward_geocode("1 Main St", extra_headers=_KEY),
    ),
}


@pytest.mark.parametrize("call", _PLAIN_CALLS)
@pytest.mark.parametrize("twin", [0, 1], ids=["sync", "async"])
@pytest.mark.parametrize("opted_in", [True, False])
async def test_a_credential_of_the_call_needs_https(call: str, twin: int, *, opted_in: bool) -> None:
    *client_types, send = _PLAIN_CALLS[call]
    requests: list[httpx.Request] = []

    def server(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(500)

    client = client_types[twin](
        _PLAIN, transport=httpx.MockTransport(server), max_retries=0, allow_insecure_http=opted_in
    )

    with pytest.raises(HonuaError if opted_in else ValueError):
        await _finish(send(client))

    assert len(requests) == int(opted_in)


@pytest.mark.parametrize(
    "body",
    [
        {"json_body": {"secretReference": "env:GIS_PASSWORD", "credentialMode": "stored", "password": None}},
        {"json_body": {"type": "Feature", "properties": {"password": "rosebud"}, "geometry": None}},
        {"json_body": {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {"token": "bus"}}]}},
        {"json_body": {"collections": ["roads"], "token": "the next page"}},
        {"content": b"password: not JSON"},
        {"content": b"{password"},
        {"content": b"[" * 200_000},
    ],
    ids=["reference to a secret", "feature", "features", "position in a list", "text", "broken JSON", "deep JSON"],
)
def test_a_body_without_a_credential_goes_over_plain_http(body: dict[str, Any]) -> None:
    client = HonuaClient(_PLAIN, transport=httpx.MockTransport(lambda _: httpx.Response(200, json={})))

    assert client._request("POST", "/items", **body).status_code == 200


def test_a_password_in_a_body_goes_to_a_loopback_address() -> None:
    client = HonuaClient("http://127.0.0.1:8080", transport=httpx.MockTransport(lambda _: httpx.Response(200, json={})))

    assert client._request("POST", "/items", json_body={"password": "secret"}).status_code == 200


@pytest.mark.parametrize("name", ["token", "$skiptoken"])
def test_a_position_in_a_list_is_no_credential(name: str) -> None:
    client = HonuaClient(_PLAIN, transport=httpx.MockTransport(lambda _: httpx.Response(200, json={})))

    assert client._request("GET", "/stac/search", params={name: "page-2"}).status_code == 200


@pytest.mark.parametrize("client_type", [*_CLIENTS, HonuaAdminClient, AsyncHonuaAdminClient, HonuaGeocodingClient])
def test_a_password_in_the_url_needs_https(client_type: Any) -> None:
    with pytest.raises(ValueError, match="plain HTTP"):
        client_type("http://user:password@data.example.test")


@pytest.mark.parametrize("config_type", [FeatureStreamConfig, McpClientConfig])
def test_a_credential_among_the_extra_headers_needs_https(config_type: Any) -> None:
    with pytest.raises(ValueError, match="Refusing to send credentials"):
        config_type(_PLAIN, extra_headers=_KEY)
    if config_type is McpClientConfig:
        with pytest.raises(ValueError, match="Refusing to send credentials"):
            config_type(f"{_PLAIN}/mcp?api_key=secret")

    config_type(_PLAIN, extra_headers=_KEY, allow_insecure_http=True)
    config_type(_PLAIN, extra_headers={"X-Trace": "1"})


@pytest.mark.parametrize("client_type", [HonuaMcpClient, AsyncHonuaMcpClient])
def test_a_supplied_client_of_an_mcp_client_needs_https_for_its_credential(client_type: Any) -> None:
    supplied = _supplied(client_type, _Redirect(), headers=_KEY)

    with pytest.raises(ValueError, match="plain HTTP"):
        client_type(McpClientConfig(_PLAIN), http_client=supplied)

    client_type(McpClientConfig(_PLAIN, allow_insecure_http=True), http_client=supplied)
    client_type(McpClientConfig(_PLAIN), http_client=_supplied(client_type, _Redirect()))


def test_a_supplied_client_of_a_stream_needs_https_for_its_credential() -> None:
    supplied = _supplied(AsyncHonuaClient, _Redirect(), headers=_KEY)

    with pytest.raises(ValueError, match="Refusing to send credentials"):
        FeatureStreamConfig(_PLAIN, http_client=supplied)

    FeatureStreamConfig(_PLAIN, http_client=supplied, allow_insecure_http=True)


@pytest.mark.parametrize("kind", ["GrpcWebChannel", "AsyncGrpcWebChannel"])
async def test_a_grpc_web_call_follows_no_redirect(kind: str) -> None:
    grpc = pytest.importorskip("grpc")
    channel_type: Any = getattr(importlib.import_module("honua_sdk.grpc"), kind)
    server = _Redirect()
    channel = channel_type(_CONFIGURED, http_client=_supplied(channel_type, server))
    call = channel.unary_unary("/honua.Test/Read", lambda _: b"", lambda reply: reply)

    with pytest.raises(grpc.RpcError):
        await _finish(call(None, metadata=[("x-api-key", "key")]))

    assert server.arrived == []


@pytest.mark.parametrize("kind", ["GrpcWebChannel", "AsyncGrpcWebChannel"])
async def test_a_credential_of_a_grpc_web_call_needs_https(kind: str) -> None:
    pytest.importorskip("grpc")
    arrived: list[httpx.Request] = []

    def server(request: httpx.Request) -> httpx.Response:
        arrived.append(request)
        return httpx.Response(500)

    channel_type: Any = getattr(importlib.import_module("honua_sdk.grpc"), kind)
    for opted_in in (False, True):
        channel = channel_type(_PLAIN, http_client=_supplied(channel_type, server))
        channel.allow_insecure_http = opted_in
        call = channel.unary_unary("/honua.Test/Read", lambda _: b"", lambda reply: reply)
        with pytest.raises(Exception, match=None if opted_in else "plain HTTP"):
            await _finish(call(None, metadata=[("x-api-key", "key")]))
        assert len(arrived) == int(opted_in)


@pytest.mark.parametrize("client_type", _CLIENTS)
@pytest.mark.parametrize("name", ["X-API-Key", "Ocp-Apim-Subscription-Key", "X-Session-Id"])
def test_a_credential_in_the_metadata_of_a_grpc_client_needs_https(client_type: Any, name: str) -> None:
    pytest.importorskip("grpc")
    client = client_type(_PLAIN, transport=httpx.MockTransport(_Redirect()))

    with pytest.raises(ValueError, match="plaintext|plain|insecure"):
        client.grpc(extra_metadata={name: "secret"}, transport="grpc-web")


@pytest.mark.parametrize("by_environment", [True, False])
def test_a_plain_http_origin_can_be_approved_with_the_opt_in(
    monkeypatch: pytest.MonkeyPatch, *, by_environment: bool
) -> None:
    monkeypatch.setenv("HONUA_ALLOW_INSECURE_HTTP", str(int(by_environment)))
    asset, origins = {**_ASSET, "href": "http://cdn.example.test/image.tif"}, ("HTTP://cdn.example.test",)
    options = CogSessionOptions(headers=_KEY, approved_origins=origins, allow_insecure_http=not by_environment)

    CogSession.from_stac_asset(asset, options=options)


_ASSET = {"href": "https://cdn.example.test/image.tif", "type": "image/tiff; application=geotiff"}


@pytest.mark.parametrize(("session_type", "client_type"), [(CogSession, HonuaClient), (AsyncCogSession, AsyncHonuaClient)])
@pytest.mark.parametrize("held_by", ["headers", "cookies", "params"])
def test_a_raster_asset_gets_a_credential_only_at_an_approved_origin(
    session_type: Any, client_type: Any, held_by: str
) -> None:
    supplied = {"client": _supplied(client_type, _Redirect(), **{held_by: _KEY})}
    held: dict[str, Any] = {"headers": _KEY} if held_by == "headers" else supplied

    for approved in ((), ("https://cdn.example.test:8443",), ("https://other.example.test",)):
        with pytest.raises(HonuaCogError) as refused:
            session_type.from_stac_asset(_ASSET, options=CogSessionOptions(**held, approved_origins=approved))
        assert refused.value.code == "unapproved-origin"

    session_type.from_stac_asset(_ASSET, options=CogSessionOptions(**held, approved_origins=("https://cdn.example.test",)))
    session_type.from_stac_asset(_ASSET, options=CogSessionOptions(headers={"X-Trace": "1"}))
    session_type.from_stac_asset(_ASSET)


@pytest.mark.parametrize("name", ["Cookie", "X-Honua-Token", "Ocp-Apim-Subscription-Key", "X-Session-Id"])
def test_any_credential_header_of_a_raster_needs_https(name: str) -> None:
    with pytest.raises(ValueError, match="plain HTTP"):
        CogSession.open(f"{_PLAIN}/image.tif", options=CogSessionOptions(headers={name: "secret"}))

    CogSession.open(
        f"{_PLAIN}/image.tif", options=CogSessionOptions(headers={name: "secret"}, allow_insecure_http=True)
    )


@pytest.mark.parametrize("client_type", [HonuaPortalClient, AsyncHonuaPortalClient])
async def test_a_service_of_a_portal_keeps_the_opt_in(client_type: Any) -> None:
    def server(request: httpx.Request) -> httpx.Response:
        if "/content/items/" in request.url.path:
            address = f"{_PLAIN}/rest/services/parcels/FeatureServer/0"
            return httpx.Response(200, json={"id": "parcels", "type": "Feature Service", "url": address})
        return httpx.Response(200, json={"features": []})

    supplied = _supplied(client_type, server, headers=_KEY)
    supplied.base_url = _PLAIN
    portal = client_type(_PLAIN, config=PortalClientConfig(client=supplied, allow_insecure_http=True))

    service = await _finish(portal.open_feature_service("parcels"))

    await _finish(service.feature_server.query(0))


@pytest.mark.parametrize("session_type", [CogSession, AsyncCogSession])
@pytest.mark.parametrize("name", ["token", "X-Amz-Signature"])
def test_a_credential_in_the_address_of_a_raster_needs_https(session_type: Any, name: str) -> None:
    address = f"{_PLAIN}/image.tif?{name}=secret"

    with pytest.raises(ValueError, match="plain HTTP"):
        session_type.open(address)

    session_type.open(address, options=CogSessionOptions(allow_insecure_http=True))
