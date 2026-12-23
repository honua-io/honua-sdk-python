"""Strict httpx mock tests for Portal discovery, paging, item lookup, and GeoServices repointing."""

from __future__ import annotations

import httpx
import pytest

from honua_sdk import (
    AsyncHonuaClient,
    HonuaClient,
    HonuaError,
    HonuaHttpError,
    HonuaIncompleteResultError,
    HonuaTimeoutError,
    HonuaTransportError,
    StaticAuthProvider,
)
from honua_sdk.compat import (
    AsyncHonuaPortalClient,
    HonuaPortalClient,
    PortalClientConfig,
    PortalItem,
    PortalRequestOptions,
    PortalSearchOptions,
)
from tests._portal_test_helpers import HandlerFn, json_response, record_transport, sample_portal_item


def test_sync_info_and_portal_self() -> None:
    routes: dict[str, HandlerFn] = {
        "/sharing/rest/info": lambda _: json_response(
            {
                "owningSystemUrl": "https://honua.example",
                "authInfo": {
                    "isTokenBasedSecurity": True,
                    "tokenServicesUrl": "https://honua.example/sharing/rest/generateToken",
                },
            }
        ),
        "/sharing/rest/portals/self": lambda _: json_response(
            {
                "id": "0123456789ABCDEF",
                "isPortal": True,
                "name": "Honua",
                "portalName": "Honua",
                "user": {"username": "alice", "fullName": "Alice", "role": "org_user"},
                "helperServices": {"route": {"url": "https://honua.example/rest/services/Routing/NAServer/Route"}},
            }
        ),
    }
    recorded, transport = record_transport(routes)
    with HonuaPortalClient("https://honua.example", token="tok-self", config=PortalClientConfig(transport=transport)) as portal:
        info = portal.info()
        assert info.owning_system_url == "https://honua.example"
        assert info.auth_info is not None and info.auth_info.is_token_based_security is True
        assert "authorization" not in recorded[0].headers

        self_doc = portal.portal_self()
        assert self_doc.is_portal is True and self_doc.name == "Honua"
        assert self_doc.user is not None and self_doc.user.username == "alice"
        assert self_doc.helper_services["route"]["url"].endswith("/Route")
        assert recorded[1].headers["authorization"] == "Bearer tok-self"


def test_sync_search_paging_and_item_lookup() -> None:
    pages = {
        "1": {
            "query": "type:Feature Service",
            "total": 3,
            "start": 1,
            "num": 2,
            "nextStart": 3,
            "results": [
                sample_portal_item({"id": "item-1", "title": "One"}),
                sample_portal_item({"id": "item-2", "spatialReference": {"wkid": 4326}}),
            ],
        },
        "3": {
            "query": "type:Feature Service",
            "total": 3,
            "start": 3,
            "num": 1,
            "nextStart": -1,
            "results": [sample_portal_item({"id": "item-3", "extent": "bad"})],
        },
    }
    routes: dict[str, HandlerFn] = {
        "/sharing/rest/search": lambda req: json_response(pages[req.url.params["start"]]),
        "/sharing/rest/content/items/item%2F1": lambda _: json_response(sample_portal_item({"id": "item/1"})),
        "/sharing/rest/content/items/item-1/data": lambda _: json_response({"operationalLayers": []}),
    }
    _, transport = record_transport(routes)
    with HonuaPortalClient("https://honua.example", token="tok-search", config=PortalClientConfig(transport=transport)) as portal:
        first = portal.search(PortalSearchOptions(q="type:Feature Service", start=1, num=2, sort_field="title", sort_order="asc"))
        assert (first.total, first.has_next, first.next_start) == (3, True, 3)
        assert first.results[0].extent == ((-122.45, 37.74), (-122.38, 37.80))
        assert first.results[1].spatial_reference == {"wkid": 4326}

        all_items = list(portal.search_all("type:Feature Service", page_size=2))
        assert [entry.id for entry in all_items] == ["item-1", "item-2", "item-3"]
        assert all_items[2].extent is None
        assert portal.item("item/1").id == "item/1"
        assert portal.item_data("item-1") == {"operationalLayers": []}


def test_search_paging_guards_non_advancing_cursor_and_validation() -> None:
    calls = 0

    def stuck_search(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return json_response({"total": 10, "start": 1, "num": 1, "nextStart": 1, "results": [sample_portal_item()]})

    _, transport = record_transport({"/sharing/rest/search": stuck_search})
    with HonuaPortalClient("https://honua.example", config=PortalClientConfig(transport=transport)) as portal:
        with pytest.raises(HonuaIncompleteResultError):
            list(portal.search_pages(page_size=1))
        assert calls == 1
        with pytest.raises(ValueError, match="start"):
            portal.search(start=0)
        with pytest.raises(ValueError, match="num"):
            portal.search(num=0)
        with pytest.raises(ValueError, match="page_size"):
            list(portal.search_pages(page_size=0))


def test_sync_open_feature_service_propagates_portal_token_and_supports_folders() -> None:
    routes: dict[str, HandlerFn] = {
        "/sharing/rest/generateToken": lambda _: json_response(
            {"token": "portal-tok-42", "expires": 1_800_000_000_000, "ssl": True}
        ),
        "/sharing/rest/content/items/svc-hosted-roads": lambda _: json_response(
            sample_portal_item(
                {"id": "svc-hosted-roads", "url": "https://honua.example/rest/services/Hosted/Roads/FeatureServer/0"}
            )
        ),
        "/rest/services/Hosted/Roads/FeatureServer": lambda _: json_response({"layers": [{"id": 0, "name": "Roads"}]}),
        "/rest/services/Hosted/Roads/FeatureServer/0/query": lambda _: json_response(
            {"features": [{"attributes": {"objectid": 1, "name": "Main St"}}]}
        ),
    }
    recorded, transport = record_transport(routes)
    with HonuaPortalClient("https://honua.example", config=PortalClientConfig(transport=transport)) as portal:
        portal.generate_token("alice", "pw")
        with portal.open_feature_service("svc-hosted-roads") as opened:
            assert (opened.service_id, opened.layer_id) == ("Hosted/Roads", 0)
            assert opened.feature_server.metadata()["layers"][0]["id"] == 0
            assert opened.feature_server.query(0, where="1=1")["features"][0]["attributes"]["name"] == "Main St"

    fs_requests = [req for req in recorded if "/rest/services/Hosted/Roads/FeatureServer" in req.url.path]
    assert len(fs_requests) == 2
    assert all(req.headers["authorization"] == "Bearer portal-tok-42" for req in fs_requests)


def test_open_feature_service_refuses_cross_origin_and_missing_url() -> None:
    with HonuaPortalClient("https://honua.example", token="secret-tok") as portal:
        foreign = PortalItem(id="evil-1", url="https://evil.example/rest/services/roads/FeatureServer")
        downgrade = PortalItem(id="downgrade-1", url="http://honua.example/rest/services/roads/FeatureServer")
        with pytest.raises(HonuaError, match="outside the client's configured origin"):
            portal.open_feature_service(foreign)
        with pytest.raises(HonuaError, match="outside the client's configured origin"):
            portal.open_feature_service(downgrade)
        with pytest.raises(ValueError, match="no service URL"):
            portal.open_feature_service(PortalItem(id="empty-1", url=None))


def test_client_portal_factory_sync_and_token_vs_parent_auth() -> None:
    routes: dict[str, HandlerFn] = {
        "/sharing/rest/search": lambda _: json_response(
            {"total": 1, "start": 1, "num": 1, "nextStart": -1, "results": [sample_portal_item()]}
        ),
        "/rest/services/portal_public/FeatureServer/0/query": lambda _: json_response({"features": []}),
    }
    recorded, transport = record_transport(routes)
    with HonuaClient("https://honua.example", api_key="parent-key", transport=transport) as client:
        portal = client.portal()
        page = portal.search()
        with portal.open_feature_service(page.results[0]) as opened:
            opened.feature_server.query(0)
        with portal.open_feature_service(page.results[0], request=PortalRequestOptions(token="override-tok")) as tok_opened:
            tok_opened.feature_server.query(0)
        portal.close()

    assert recorded[0].headers["x-api-key"] == "parent-key"
    assert recorded[1].headers["x-api-key"] == "parent-key"
    assert recorded[2].headers["authorization"] == "Bearer override-tok"
    assert "x-api-key" not in recorded[2].headers


def test_sync_constructor_validation_and_transport_errors() -> None:
    dummy_transport = httpx.MockTransport(lambda _: httpx.Response(200))
    dummy_client = httpx.Client(base_url="https://honua.example", transport=dummy_transport)
    try:
        with pytest.raises(ValueError, match="either `client` or `transport`"):
            HonuaPortalClient("https://honua.example", config=PortalClientConfig(client=dummy_client, transport=dummy_transport))
        with pytest.raises(TypeError, match="httpx.Client"):
            HonuaPortalClient("https://honua.example", config=PortalClientConfig(client=httpx.AsyncClient(base_url="https://honua.example")))
        with pytest.raises(TypeError, match="httpx.BaseTransport"):
            HonuaPortalClient("https://honua.example", config=PortalClientConfig(transport=httpx.AsyncHTTPTransport()))
    finally:
        dummy_client.close()

    with HonuaPortalClient(
        "https://honua.example",
        config=PortalClientConfig(transport=httpx.MockTransport(lambda r: (_ for _ in ()).throw(httpx.ReadTimeout("t", request=r))), max_retries=0),
    ) as timeout_portal:
        with pytest.raises(HonuaTimeoutError):
            timeout_portal.info(request=PortalRequestOptions(timeout=1.5))

    with HonuaPortalClient(
        "https://honua.example",
        config=PortalClientConfig(transport=httpx.MockTransport(lambda r: (_ for _ in ()).throw(httpx.ConnectError("c", request=r))), max_retries=0),
    ) as err_portal:
        with pytest.raises(HonuaTransportError):
            err_portal.info()


@pytest.mark.anyio
async def test_async_end_to_end_repoint_flow() -> None:
    routes: dict[str, HandlerFn] = {
        "/sharing/rest/info": lambda _: json_response({"authInfo": {"isTokenBasedSecurity": True}}),
        "/sharing/rest/generateToken": lambda _: json_response({"token": "async-tok-9", "expires": 1_800_000_000_500}),
        "/sharing/rest/portals/self": lambda _: json_response({"id": "p1", "isPortal": True, "user": {"username": "bob"}}),
        "/sharing/rest/search": lambda _: json_response(
            {"total": 1, "start": 1, "num": 1, "nextStart": -1, "results": [sample_portal_item({"id": "org-1", "access": "org"})]}
        ),
        "/sharing/rest/content/items/org-1": lambda _: json_response(sample_portal_item({"id": "org-1", "access": "org"})),
        "/sharing/rest/content/items/org-1/data": lambda _: json_response({"layers": []}),
        "/rest/services/portal_public/FeatureServer/0/query": lambda _: json_response({"features": [{"attributes": {"name": "org-alpha"}}]}),
    }
    recorded, transport = record_transport(routes)
    async with AsyncHonuaPortalClient("https://honua.example/sharing/rest/", config=PortalClientConfig(transport=transport)) as portal:
        assert (await portal.info()).auth_info is not None
        assert (await portal.generate_token("bob", "pw")).expires == 1_800_000_000_500
        assert (await portal.portal_self()).user is not None
        items = [entry async for entry in portal.search_all(page_size=10)]
        fetched = await portal.item(items[0].id)
        assert await portal.item_data(items[0].id) == {"layers": []}
        async with await portal.open_feature_service(fetched, layer_id=0) as opened:
            assert (await opened.feature_server.query(0))["features"][0]["attributes"]["name"] == "org-alpha"
    assert recorded[-1].headers["authorization"] == "Bearer async-tok-9"


@pytest.mark.anyio
async def test_async_client_portal_factory_and_subpath_base_url() -> None:
    routes: dict[str, HandlerFn] = {
        "/gis/sharing/rest/portals/self": lambda _: json_response({"id": "p1", "isPortal": True, "name": "Honua"}),
        "/gis/rest/services/roads/FeatureServer/0/query": lambda _: json_response({"features": []}),
    }
    recorded, transport = record_transport(routes)
    auth = StaticAuthProvider({"Authorization": "Bearer static-tok"})
    async with AsyncHonuaClient("https://honua.example/gis", auth_provider=auth, transport=transport) as client:
        portal = client.portal()
        assert (portal.root_url, portal.sharing_rest_url) == ("https://honua.example/gis", "https://honua.example/gis/sharing/rest")
        assert (await portal.portal_self()).id == "p1"
        item = PortalItem(id="sub-1", url="https://honua.example/gis/rest/services/roads/FeatureServer")
        async with await portal.open_feature_service(item) as opened:
            await opened.feature_server.query(0)
        await portal.close()
    assert all(req.headers["authorization"] == "Bearer static-tok" for req in recorded)


@pytest.mark.anyio
async def test_async_constructor_and_error_paths() -> None:
    dummy = httpx.AsyncClient(base_url="https://honua.example")
    try:
        with pytest.raises(ValueError, match="either `client` or `transport`"):
            AsyncHonuaPortalClient(
                "https://honua.example",
                config=PortalClientConfig(client=dummy, transport=httpx.MockTransport(lambda _: httpx.Response(200))),
            )
        with pytest.raises(TypeError, match="httpx.AsyncClient"):
            AsyncHonuaPortalClient("https://honua.example", config=PortalClientConfig(client=httpx.Client(base_url="https://honua.example")))
        with pytest.raises(TypeError, match="httpx.AsyncBaseTransport"):
            AsyncHonuaPortalClient("https://honua.example", config=PortalClientConfig(transport=httpx.HTTPTransport()))
    finally:
        await dummy.aclose()

    async with AsyncHonuaPortalClient(
        "https://honua.example",
        config=PortalClientConfig(transport=httpx.MockTransport(lambda r: (_ for _ in ()).throw(httpx.ConnectError("boom", request=r))), max_retries=0),
    ) as portal:
        assert (portal.token, portal.credential) == (None, None)
        with pytest.raises(ValueError, match="page_size"):
            _ = [p async for p in portal.search_pages(page_size=0)]
        with pytest.raises(ValueError, match="no service URL"):
            await portal.open_feature_service(PortalItem(id="x", url=None))
        with pytest.raises(HonuaTransportError):
            await portal.info(request=PortalRequestOptions(timeout=1.0))

    async with AsyncHonuaPortalClient(
        "https://honua.example",
        config=PortalClientConfig(transport=httpx.MockTransport(lambda _: httpx.Response(404)), max_retries=0),
    ) as not_found:
        with pytest.raises(HonuaHttpError):
            await not_found.info()


@pytest.mark.anyio
async def test_parent_client_subpath_service_url_cloning() -> None:
    recorded, transport = record_transport(
        {"/gis/rest/services/roads/FeatureServer/0/query": lambda _: json_response({"features": []})}
    )
    item = PortalItem(id="g1", url="https://honua.example/gis/rest/services/roads/FeatureServer")
    async with AsyncHonuaClient("https://honua.example", transport=transport) as parent:
        async with await parent.portal().open_feature_service(item) as opened:
            await opened.feature_server.query(0)
    with HonuaClient("https://honua.example", transport=transport) as sync_parent:
        with sync_parent.portal().open_feature_service(item) as opened:
            opened.feature_server.query(0)
    assert len(recorded) == 2


@pytest.mark.anyio
async def test_external_httpx_session_preserved_when_opening_feature_service() -> None:
    routes: dict[str, HandlerFn] = {
        "/sharing/rest/content/items/ext-1": lambda _: json_response(sample_portal_item({"id": "ext-1"})),
        "/rest/services/portal_public/FeatureServer/0/query": lambda _: json_response({"features": []}),
    }
    recorded, transport = record_transport(routes)
    headers = {"Authorization": "Bearer ext-session-tok"}
    with httpx.Client(base_url="https://honua.example", headers=headers, transport=transport) as ext_sync:
        with HonuaPortalClient("https://honua.example", config=PortalClientConfig(client=ext_sync)) as portal:
            with portal.open_feature_service("ext-1") as opened:
                opened.feature_server.query(0)
        assert not ext_sync.is_closed

    async with httpx.AsyncClient(base_url="https://honua.example", headers=headers, transport=transport) as ext_async:
        async with AsyncHonuaPortalClient("https://honua.example", config=PortalClientConfig(client=ext_async)) as portal:
            async with await portal.open_feature_service("ext-1") as opened:
                await opened.feature_server.query(0)
        assert not ext_async.is_closed

    assert len(recorded) == 4
    assert all(req.headers["authorization"] == "Bearer ext-session-tok" for req in recorded)
