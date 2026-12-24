"""A token is renewed once for all the requests that need it, and used while it is valid."""

from __future__ import annotations

import inspect
from datetime import UTC, datetime, timedelta
from threading import Barrier, Thread
from typing import Any

import anyio
import httpx
import pytest

from honua_sdk import AsyncHonuaClient, BearerToken, HonuaAuthError, HonuaClient
from honua_sdk.auth import (
    AsyncClientCredentialsAuthProvider,
    AsyncDeviceCodeAuthProvider,
    AsyncRefreshableBearerTokenProvider,
    ClientCredentialsAuthProvider,
    ClientCredentialsConfig,
    DeviceAuthorization,
    DeviceCodeAuthProvider,
    DeviceCodeConfig,
    InMemoryTokenStore,
    OAuthError,
    RefreshableBearerTokenProvider,
)

pytestmark = pytest.mark.anyio

_ISSUER = "https://login.example.test"
_REVOKED = "Bearer revoked"
_REQUESTS = 8


class _Issuer:
    """Answers token requests with ``answers`` in turn, then with a new token for each request."""

    def __init__(self, *answers: httpx.Response | Exception) -> None:
        self.answers = list(answers)
        self.requests: list[dict[str, str]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(dict(httpx.QueryParams(request.content.decode())))
        if self.answers:
            answer = self.answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer
        number = len(self.requests)
        return httpx.Response(
            200, json={"access_token": f"access-{number}", "refresh_token": f"refresh-{number}", "expires_in": 3600}
        )


def _providers(issuer: _Issuer, store: InMemoryTokenStore) -> dict[str, tuple[Any, Any]]:
    transport = httpx.MockTransport(issuer)
    sync_http, async_http = httpx.Client(transport=transport), httpx.AsyncClient(transport=transport)
    credentials = ClientCredentialsConfig(token_endpoint=f"{_ISSUER}/token", client_id="app")
    device = DeviceCodeConfig(
        token_endpoint=f"{_ISSUER}/token",
        device_authorization_endpoint=f"{_ISSUER}/device",
        client_id="app",
        initial_refresh_token="refresh-0",
    )

    def renewed() -> str:
        return str(sync_http.post(f"{_ISSUER}/token").raise_for_status().json()["access_token"])

    async def renewed_async() -> str:
        return renewed()

    return {
        "credentials": (
            ClientCredentialsAuthProvider(credentials, token_store=store, client=sync_http),
            AsyncClientCredentialsAuthProvider(credentials, token_store=store, client=async_http),
        ),
        "device": (
            DeviceCodeAuthProvider(device, token_store=store, client=sync_http),
            AsyncDeviceCodeAuthProvider(device, token_store=store, client=async_http),
        ),
        "callback": (
            RefreshableBearerTokenProvider(renewed, token_store=store),
            AsyncRefreshableBearerTokenProvider(renewed_async, token_store=store),
        ),
    }


_KINDS = ["credentials", "device", "callback"]


async def _finish(outcome: Any) -> Any:
    return await outcome if inspect.isawaitable(outcome) else outcome


@pytest.mark.parametrize("kind", _KINDS)
def test_concurrent_refusals_renew_the_token_once(kind: str) -> None:
    issuer, together = _Issuer(), Barrier(_REQUESTS)
    provider, _ = _providers(issuer, InMemoryTokenStore("revoked"))[kind]

    def server(request: httpx.Request) -> httpx.Response:
        if request.headers["Authorization"] == _REVOKED:
            together.wait(timeout=10)
            return httpx.Response(401)
        return httpx.Response(200, json={"services": []})

    with HonuaClient("https://gis.example.test", auth_provider=provider, transport=httpx.MockTransport(server)) as client:
        calls = [Thread(target=client.list_services) for _ in range(_REQUESTS)]
        for call in calls:
            call.start()
        for call in calls:
            call.join(timeout=20)

    assert len(issuer.requests) == 1


@pytest.mark.parametrize("kind", _KINDS)
async def test_concurrent_refusals_renew_the_token_once_in_the_async_client(kind: str) -> None:
    issuer, refused = _Issuer(), 0
    _, provider = _providers(issuer, InMemoryTokenStore("revoked"))[kind]
    all_refused = anyio.Event()

    async def server(request: httpx.Request) -> httpx.Response:
        nonlocal refused
        if request.headers["Authorization"] != _REVOKED:
            return httpx.Response(200, json={"services": []})
        refused += 1
        if refused == _REQUESTS:
            all_refused.set()
        await all_refused.wait()
        return httpx.Response(401)

    async with AsyncHonuaClient(
        "https://gis.example.test", auth_provider=provider, transport=httpx.MockTransport(server)
    ) as client, anyio.create_task_group() as tasks:
        for _ in range(_REQUESTS):
            tasks.start_soon(client.list_services)

    assert len(issuer.requests) == 1


def _expiring(seconds: float) -> InMemoryTokenStore:
    return InMemoryTokenStore(BearerToken("current", expires_at=datetime.now(UTC) + timedelta(seconds=seconds)))


@pytest.mark.parametrize("kind", _KINDS)
@pytest.mark.parametrize("form", [0, 1])
async def test_a_valid_token_stays_in_use_while_it_cannot_be_renewed(kind: str, form: int) -> None:
    issuer = _Issuer(*[httpx.Response(503) for _ in range(5)])
    provider = _providers(issuer, _expiring(30))[kind][form]

    tokens = [await _finish(provider.get_token()) for _ in range(3)]

    assert [token.access_token for token in tokens] == ["current"] * 3
    assert len(issuer.requests) == 1


@pytest.mark.parametrize("kind", _KINDS)
@pytest.mark.parametrize("form", [0, 1])
async def test_an_expired_token_is_not_used_when_it_cannot_be_renewed(kind: str, form: int) -> None:
    provider = _providers(_Issuer(httpx.Response(503)), _expiring(-1))[kind][form]

    with pytest.raises((OAuthError, httpx.HTTPStatusError)):
        await _finish(provider.get_token())


@pytest.mark.parametrize("client_type", [HonuaClient, AsyncHonuaClient])
async def test_the_answer_of_the_server_is_reported_when_the_renewal_fails(client_type: Any) -> None:
    device = DeviceCodeConfig(
        token_endpoint=f"{_ISSUER}/token", device_authorization_endpoint=f"{_ISSUER}/device", client_id="app"
    )
    provider_type = DeviceCodeAuthProvider if client_type is HonuaClient else AsyncDeviceCodeAuthProvider
    provider = provider_type(device, token_store=InMemoryTokenStore("revoked"))
    server = httpx.MockTransport(lambda _: httpx.Response(401, json={"title": "Token revoked"}))
    client = client_type("https://gis.example.test", auth_provider=provider, transport=server)

    with pytest.raises(HonuaAuthError, match="Token revoked"):
        await _finish(client.list_services())


@pytest.mark.parametrize("form", [0, 1])
async def test_a_rotated_refresh_token_reaches_the_store_and_the_next_provider(form: int) -> None:
    issuer, store = _Issuer(), InMemoryTokenStore()

    await _finish(_providers(issuer, store)["device"][form].refresh())
    saved = store.get()
    await _finish(_providers(issuer, store)["device"][form].refresh())

    assert saved is not None
    assert saved.refresh_token == "refresh-1"
    assert "refresh-1" not in repr(saved)
    assert [request["refresh_token"] for request in issuer.requests] == ["refresh-0", "refresh-1"]


@pytest.mark.parametrize("form", [0, 1])
async def test_a_new_sign_in_does_not_keep_the_refresh_token_of_the_one_before(form: int) -> None:
    store = InMemoryTokenStore()
    store.set(BearerToken("of-alice", refresh_token="refresh-of-alice"))
    provider = _providers(_Issuer(httpx.Response(200, json={"access_token": "of-bob"})), store)["device"][form]

    expires_at = datetime.now(UTC) + timedelta(minutes=1)
    pending = DeviceAuthorization("code", "ABCD", f"{_ISSUER}/verify", 60, interval=0, expires_at=expires_at)

    await _finish(provider.poll_for_token(pending))

    assert store.get() == BearerToken("of-bob")
    with pytest.raises(OAuthError, match="interaction_required"):
        await _finish(provider.refresh())


@pytest.mark.parametrize("base", [ClientCredentialsAuthProvider, AsyncClientCredentialsAuthProvider])
async def test_a_provider_with_its_own_refresh_renews_with_it(base: Any) -> None:
    renewed: list[str] = []

    def refresh(self: Any) -> BearerToken:
        renewed.append("own")
        self._store.set(BearerToken("fresh"))
        return BearerToken("fresh")

    async def refresh_async(self: Any) -> BearerToken:
        return refresh(self)

    is_async = base is AsyncClientCredentialsAuthProvider
    own = type("Own", (base,), {"refresh": refresh_async if is_async else refresh})
    store = InMemoryTokenStore()
    store.set(BearerToken("revoked"))
    provider = own(ClientCredentialsConfig(token_endpoint=f"{_ISSUER}/token", client_id="app"), token_store=store)
    client = (AsyncHonuaClient if is_async else HonuaClient)(
        "https://gis.example.test",
        auth_provider=provider,
        transport=httpx.MockTransport(
            lambda request: httpx.Response(401 if request.headers["Authorization"] == _REVOKED else 200, json={})
        ),
    )

    await _finish(client.feature_server("roads").metadata())

    assert renewed == ["own"]


@pytest.mark.parametrize("form", [0, 1])
async def test_a_refresh_token_that_is_not_rotated_stays_with_the_token(form: int) -> None:
    issuer, store = _Issuer(httpx.Response(200, json={"access_token": "new"})), InMemoryTokenStore()

    await _finish(_providers(issuer, store)["device"][form].refresh())

    assert store.get() == BearerToken("new", refresh_token="refresh-0")


@pytest.mark.parametrize("form", [0, 1])
@pytest.mark.parametrize("fault", [httpx.ReadTimeout("slow"), 503, 429])
async def test_a_fault_does_not_end_the_wait_for_a_device_sign_in(form: int, fault: Any) -> None:
    issuer = _Issuer(httpx.Response(400, json={"error": "authorization_pending"}), httpx.Response(fault) if isinstance(fault, int) else fault)
    provider = _providers(issuer, InMemoryTokenStore())["device"][form]
    waits: list[float] = []

    async def wait_async(seconds: float) -> None:
        waits.append(seconds)

    token = await _finish(
        provider.poll_for_token(
            DeviceAuthorization(
                device_code="device",
                user_code="USER",
                verification_uri=f"{_ISSUER}/activate",
                verification_uri_complete=None,
                expires_in=900,
                interval=5,
                expires_at=datetime.now(UTC) + timedelta(seconds=900),
            ),
            sleep=wait_async if form else waits.append,
        )
    )

    assert token.access_token == "access-3"
    assert waits == [5, 10]


@pytest.mark.parametrize("client_type", [HonuaClient, AsyncHonuaClient])
@pytest.mark.parametrize(
    ("header", "answered"),
    [("Authorization", [("call", None)]), ("X-API-Key", [("Bearer old", "call"), ("Bearer new", "call")])],
)
async def test_a_credential_of_the_call_is_not_replaced(
    client_type: Any, header: str, answered: list[tuple[str, str | None]]
) -> None:
    sent: list[tuple[str | None, str | None]] = []

    def server(request: httpx.Request) -> httpx.Response:
        sent.append((request.headers.get("Authorization"), request.headers.get("X-API-Key")))
        return httpx.Response(401)

    provider = RefreshableBearerTokenProvider(lambda: "new", initial_token="old")
    client = client_type("https://data.example.test", auth_provider=provider, transport=httpx.MockTransport(server))

    with pytest.raises(HonuaAuthError):
        await _finish(client.list_services(extra_headers={header: "call"}))

    assert sent == answered
