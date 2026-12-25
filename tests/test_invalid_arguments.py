"""A value that the SDK cannot use raises an SDK error that names its argument, before any request."""

from __future__ import annotations

import importlib
import inspect
import threading
import traceback
from collections.abc import Callable, Iterator
from decimal import Decimal
from fractions import Fraction
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import httpx
import pytest

from honua_admin import AsyncHonuaAdminClient, HonuaAdminClient
from honua_admin.cli import main as admin_main
from honua_sdk import AsyncHonuaClient, HonuaClient, Query
from honua_sdk._portal_models import PortalClientConfig
from honua_sdk.agent_tools.mcp_client import McpClientConfig
from honua_sdk.async_geocoding import AsyncHonuaGeocodingClient
from honua_sdk.async_portal import AsyncHonuaPortalClient
from honua_sdk.auth import OAuth2PkceAuthProvider, OAuth2PkceConfig, OAuthError, StaticAuthProvider
from honua_sdk.cli import main
from honua_sdk.errors import HonuaError, HonuaHttpError, HonuaInvalidArgumentError
from honua_sdk.geocoding import HonuaGeocodingClient
from honua_sdk.portal import HonuaPortalClient
from honua_sdk.realtime import FeatureStreamConfig

pytestmark = pytest.mark.anyio

_URL = "https://data.example.test"
_CLIENTS = [HonuaClient, AsyncHonuaClient]
_GEOCODERS = [HonuaGeocodingClient, AsyncHonuaGeocodingClient]
_CONSTRUCTORS = [*_CLIENTS, *_GEOCODERS, HonuaAdminClient, AsyncHonuaAdminClient]


async def _finish(outcome: Any) -> Any:
    return await outcome if inspect.isawaitable(outcome) else outcome


def _unexpected(request: httpx.Request) -> httpx.Response:
    raise AssertionError(f"{request.method} {request.url} was sent")


@pytest.mark.parametrize("client_type", _CONSTRUCTORS)
@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("api_key", 5),
        ("api_key", "from-a-file\n"),
        ("api_key", "k\u00e9y"),
        ("bearer_token", "t\u20ac"),
        ("max_retries", "3"),
        ("base_url", None),
        ("base_url", ""),
        ("base_url", "data.example.test"),
        ("timeout", "5"),
        ("base_url", "http://[::1"),
    ],
)
def test_an_unusable_setting_of_a_client_is_named(client_type: Any, name: str, value: Any) -> None:
    settings = {"base_url": _URL, name: value}

    with pytest.raises(HonuaInvalidArgumentError, match=name) as refused:
        client_type(settings.pop("base_url"), **settings)

    if name in ("api_key", "bearer_token"):
        assert str(value) not in str(refused.value)


@pytest.mark.parametrize("client_type", _CONSTRUCTORS)
def test_an_unreadable_address_does_not_show_its_password(client_type: Any) -> None:
    with pytest.raises(HonuaInvalidArgumentError, match="base_url") as refused:
        client_type("https://user:s3cret/x@data.example.test")

    assert "s3cret" not in "".join(traceback.format_exception(refused.value, limit=0))


@pytest.mark.parametrize("client_type", _CONSTRUCTORS)
@pytest.mark.parametrize(
    "settings",
    [
        {"timeout": (5, 30)},
        {"timeout": (5, 30, 5)},
        {"timeout": (5, 30, None, 5)},
        {"timeout": Decimal(5)},
        {"timeout": httpx.Timeout(5)},
        {"timeout": None},
        {"max_retries": 0},
    ],
    ids=str,
)
def test_every_form_of_a_usable_setting_is_accepted(client_type: Any, settings: dict[str, Any]) -> None:
    client_type(httpx.URL(_URL), **settings)


@pytest.fixture
def loopback() -> Iterator[str]:
    """A server whose connections are real sockets, which take fewer types of number than a client does."""

    class Services(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            body = b'{"services": []}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_arguments: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Services)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    thread.join()
    server.server_close()


@pytest.mark.parametrize("client_type", _CLIENTS)
@pytest.mark.parametrize("timeout", [5, (Decimal(5), 5), Decimal(5), Fraction(5)], ids=repr)
async def test_a_request_is_sent_with_every_kind_of_number_as_its_timeout(
    client_type: Any, timeout: Any, loopback: str
) -> None:
    client = client_type(loopback, timeout=timeout)

    assert await _finish(client.list_services()) == {"services": []}
    assert await _finish(client.list_services(timeout=timeout)) == {"services": []}
    assert await _finish(client.with_options(timeout=timeout).list_services()) == {"services": []}
    await _finish(client.close())


def numpy_mask() -> Any:
    return pytest.importorskip("numpy").array([False, True, True])


def test_numbers_of_an_array_library_are_accepted() -> None:
    numpy = pytest.importorskip("numpy")

    client = HonuaClient(_URL, timeout=numpy.float32(5), max_retries=numpy.int64(2))
    assert McpClientConfig(_URL, timeout=numpy.float32(5)).timeout == 5
    assert Query(ids=numpy.array([7, 8])).ids == (7, 8)
    assert Query(ids=numpy.array(7)).ids == (7,)
    client.close()


@pytest.mark.parametrize("client_type", _CLIENTS)
async def test_a_row_mask_is_not_a_list_of_ids(client_type: Any) -> None:
    numpy = pytest.importorskip("numpy")
    mask = numpy.array([False, True, True])
    client = client_type(_URL, transport=httpx.MockTransport(_unexpected))

    with pytest.raises(HonuaInvalidArgumentError, match="deletes"):
        await _finish(client.apply_edits("parcels", 0, deletes=mask))
    with pytest.raises(HonuaInvalidArgumentError, match="ids"):
        Query(ids=mask)


@pytest.mark.parametrize("deletes", [numpy_mask, [1.9], b"12"], ids=["row mask", "fraction", "bytes"])
@pytest.mark.parametrize("client_type", _CLIENTS)
async def test_ids_to_delete_over_grpc_are_whole_numbers(
    client_type: Any, deletes: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    grpc_client = importlib.import_module("tests.test_grpc_edit_features")
    double = grpc_client._SyncGrpc(4326) if client_type is HonuaClient else grpc_client._AsyncGrpc(4326)
    monkeypatch.setattr(client_type, "grpc", lambda _self, **_options: double)
    source = client_type(_URL).layer("parcels", 0, protocol="grpc")

    with pytest.raises(HonuaInvalidArgumentError, match="deletes"):
        await _finish(source.apply_edits(deletes=deletes() if callable(deletes) else deletes))


@pytest.mark.parametrize("config_type", [McpClientConfig, FeatureStreamConfig, HonuaPortalClient])
@pytest.mark.parametrize("address", [None, "", "https://user:s3cret/x@data.example.test"], ids=["none", "empty", "port"])
def test_an_unreadable_address_of_a_configuration_is_refused(config_type: Any, address: Any) -> None:
    with pytest.raises(ValueError, match="(?i)url") as refused:
        config_type(address)

    assert "s3cret" not in "".join(traceback.format_exception(refused.value, limit=0))


_CALLS: dict[str, Callable[[Any], Any]] = {
    "fields": lambda client: client.layer("parcels", 0).query(Query(fields=5)),  # type: ignore[arg-type]
    "order_by": lambda client: client.layer("parcels", 0).query(Query(order_by=[5])),  # type: ignore[list-item]
    "ids": lambda client: client.layer("parcels", 0).query(Query(ids=[1.5])),  # type: ignore[list-item]
    "bbox": lambda client: client.layer("parcels", 0).query(Query(bbox=(1, 2, 3))),
    "bbox of one number": lambda client: client.layer("parcels", 0).query(Query(bbox=5)),  # type: ignore[arg-type]
    "timeout": lambda client: client.list_services(timeout="5"),
    "X-Trace": lambda client: client.list_services(extra_headers={"X-Trace": 5}),
    "idempotency_key": lambda client: client.apply_edits("parcels", 0, deletes=[1], idempotency_key="k\u20ac"),
    "Path segment": lambda client: client.query_features(5, 0),
    "deletes": lambda client: client.apply_edits("parcels", 0, deletes=b"12"),
}


@pytest.mark.parametrize("client_type", _CLIENTS)
@pytest.mark.parametrize("name", _CALLS)
async def test_an_unusable_argument_of_a_call_is_named(client_type: Any, name: str) -> None:
    client = client_type(_URL, transport=httpx.MockTransport(_unexpected))

    with pytest.raises(HonuaInvalidArgumentError, match=name.partition(" of ")[0]):
        await _finish(_CALLS[name](client))


@pytest.mark.parametrize("client_type", _CLIENTS)
@pytest.mark.parametrize("options", [{"timeout": "5"}, {"max_retries": 1.5}], ids=["timeout", "max_retries"])
def test_an_unusable_option_of_a_clone_is_named(client_type: Any, options: dict[str, Any]) -> None:
    with pytest.raises(HonuaInvalidArgumentError, match=next(iter(options))):
        client_type(_URL).with_options(**options)


@pytest.mark.parametrize("client_type", _GEOCODERS)
@pytest.mark.parametrize("value", [None, "north", float("nan")])
async def test_an_unusable_coordinate_of_a_geocoder_is_named(client_type: Any, value: Any) -> None:
    client = client_type(_URL, transport=httpx.MockTransport(_unexpected))

    with pytest.raises(HonuaInvalidArgumentError, match="latitude"):
        await _finish(client.reverse_geocode(value, 1.0))


_PROVIDER = StaticAuthProvider({"Authorization": "Bearer other"})
_TWO_SIGN_INS = [
    {"api_key": "key", "bearer_token": "token"},
    {"api_key": "key", "auth_provider": _PROVIDER},
    {"bearer_token": "token", "auth_provider": _PROVIDER},
]


@pytest.mark.parametrize("client_type", _CONSTRUCTORS)
@pytest.mark.parametrize("sign_ins", _TWO_SIGN_INS, ids=lambda pair: "+".join(pair))
def test_two_ways_to_sign_in_are_refused(client_type: Any, sign_ins: dict[str, Any]) -> None:
    with pytest.raises(HonuaInvalidArgumentError, match=" and ".join(f"`{name}`" for name in sign_ins)):
        client_type(_URL, **sign_ins)


@pytest.mark.parametrize("sign_ins", _TWO_SIGN_INS, ids=lambda pair: "+".join(pair))
def test_two_ways_to_sign_in_are_refused_by_a_grpc_client(sign_ins: dict[str, Any]) -> None:
    pytest.importorskip("grpc")
    from honua_sdk.grpc import HonuaGrpcClient, build_grpc_metadata

    for construct in (lambda **options: HonuaGrpcClient("data.example.test:443", **options), build_grpc_metadata):
        with pytest.raises(HonuaInvalidArgumentError, match="only one way to sign in"):
            construct(**sign_ins)


@pytest.mark.parametrize(
    "construct",
    [
        lambda pair: McpClientConfig(_URL, **pair),
        lambda pair: FeatureStreamConfig(_URL, **pair),
        lambda pair: HonuaPortalClient(_URL, config=PortalClientConfig(**pair)),
    ],
    ids=["agent tools", "feature stream", "portal"],
)
def test_two_ways_to_sign_in_are_refused_by_a_configuration(construct: Any) -> None:
    with pytest.raises(HonuaInvalidArgumentError, match="`api_key` and `auth_provider`"):
        construct({"api_key": "key", "auth_provider": _PROVIDER})


@pytest.mark.parametrize("client_type", [HonuaPortalClient, AsyncHonuaPortalClient])
@pytest.mark.parametrize("other", [{"api_key": "key"}, {"auth_provider": _PROVIDER}], ids=lambda other: next(iter(other)))
def test_a_portal_token_and_another_way_to_sign_in_are_refused(client_type: Any, other: dict[str, Any]) -> None:
    with pytest.raises(HonuaInvalidArgumentError, match="only one way to sign in"):
        client_type(_URL, token="token", config=PortalClientConfig(**other))


def test_an_unusable_timeout_of_another_client_is_named() -> None:
    with pytest.raises(HonuaInvalidArgumentError, match="timeout"):
        HonuaPortalClient(_URL, config=PortalClientConfig(timeout="5"))  # type: ignore[arg-type]
    with pytest.raises(HonuaInvalidArgumentError, match="timeout"):
        McpClientConfig(_URL, timeout="5")  # type: ignore[arg-type]
    pytest.importorskip("grpc")
    with HonuaClient(_URL) as client, pytest.raises(HonuaInvalidArgumentError, match="timeout"):
        client.grpc(timeout="5")


async def test_a_stream_sends_both_credentials_of_a_supplied_client() -> None:
    supplied = httpx.AsyncClient(base_url=_URL, headers={"X-API-Key": "key", "Authorization": "Bearer token"})

    config = AsyncHonuaClient(_URL, client=supplied).feature_stream()._config

    assert config.api_key is None and config.auth_provider is not None
    assert config.auth_provider.auth_headers() == {"X-API-Key": "key", "Authorization": "Bearer token"}


def test_a_wait_beyond_every_calendar_leaves_the_error_of_the_server() -> None:
    headers = {"Retry-After": "Fri, 31 Dec 99999999999999999999 23:59:59 GMT"}
    transport = httpx.MockTransport(lambda _request: httpx.Response(503, headers=headers))

    with HonuaClient(_URL, transport=transport, max_retries=0) as client, pytest.raises(HonuaHttpError) as failed:
        client.list_services()

    assert failed.value.status_code == 503


def test_a_returned_state_outside_ascii_is_a_failed_sign_in() -> None:
    config = OAuth2PkceConfig(
        authorization_endpoint=f"{_URL}/authorize",
        token_endpoint=f"{_URL}/token",
        client_id="app",
        redirect_uri="https://app.example.test/callback",
    )
    pending = config.build_authorization_request()

    with pytest.raises(OAuthError, match="state"):
        OAuth2PkceAuthProvider(config).exchange_code("code", pending, received_state="\u00e9tat")


@pytest.mark.parametrize("arguments", [["layers", ""], ["layers", ".."]], ids=["empty", "parent"])
def test_the_command_line_reports_an_unusable_name(arguments: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    assert main([*arguments, "--base-url", _URL]) == 2

    assert capsys.readouterr().err.startswith("error: ")


def test_the_admin_command_line_reports_an_unusable_address(capsys: pytest.CaptureFixture[str]) -> None:
    assert admin_main(["datasource", "list", "--base-url", "data.example.test"]) == 2

    assert "base_url" in capsys.readouterr().err


def test_an_invalid_argument_is_caught_as_an_sdk_error_and_as_a_value_error() -> None:
    assert issubclass(HonuaInvalidArgumentError, HonuaError) and issubclass(HonuaInvalidArgumentError, ValueError)
