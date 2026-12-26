"""Coverage uplift tests for ``honua_sdk.ogc``.

Targets sync paging edge cases (next-link traversal, row limit, short final
page break), the sync helper methods that are not exercised
elsewhere (conformance/queryables/get_collection/iter_items/items_pages),
the full asynchronous surface (landing/conformance/collections/get_collection/
queryables/items/items_pages/items_all/iter_items/item/create/replace/patch/
delete), and the small private helpers.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from honua_sdk import HonuaClient
from honua_sdk import HonuaResponseError
from honua_sdk.async_client import AsyncHonuaClient
from honua_sdk._json_pages import json_page_window, next_link, resolve_continuation_href
from honua_sdk._page_walk import PageWindow
from honua_sdk.errors import HonuaIncompleteResultError
from honua_sdk._ogc_features_helpers import _ITEM_PAGES
from honua_sdk.protocols._base import _features_from_page as _features_from_collection


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


class TestPrivateHelpers:
    def test_features_from_collection_handles_missing_or_malformed(self) -> None:
        for payload in ({}, {"features": None}, {"features": "not-a-list"}):
            with pytest.raises(HonuaResponseError, match="no `features` list"):
                _features_from_collection(payload)
        assert _features_from_collection(
            {"features": [{"type": "Feature"}, "junk", 3]}
        ) == [{"type": "Feature"}]

    def test_next_link_returns_none_when_links_missing_or_bad(self) -> None:
        assert next_link({}) is None
        assert next_link({"links": None}) is None
        assert next_link({"links": "string-is-sequence-but-rejected"}) is None
        # links contains non-mapping entries and self-link only
        assert (
            next_link({"links": ["bad", {"rel": "self", "href": "/x"}]}) is None
        )
        # next link with non-string href
        assert next_link({"links": [{"rel": "next", "href": 42}]}) is None

    def test_next_link_returns_href(self) -> None:
        assert (
            next_link({"links": [{"rel": "next", "href": "/items?page=2"}]})
            == {"rel": "next", "href": "/items?page=2"}
        )

    def test_resolve_continuation_href(self) -> None:
        page_url = "https://example.test/root/items?limit=2"
        assert resolve_continuation_href("/items?a=1&b=2&a=3", page_url) == (
            "https://example.test/items",
            {"a": ["1", "3"], "b": "2"},
        )
        assert resolve_continuation_href("next", page_url) == ("https://example.test/root/next", {})

    @pytest.mark.parametrize(
        ("requested", "window"),
        [
            ((None, None, None), PageWindow(100)),
            ((50, None, None), PageWindow(50)),
            ((None, 25, None), PageWindow(25, 25)),
            ((0, None, None), PageWindow(100)),
            ((-5, None, -3), PageWindow(100)),
            ((None, None, 12), PageWindow(100, None, 12)),
            ((None, None, "7"), PageWindow(100, None, 7)),
        ],
    )
    def test_page_window(self, requested: tuple[Any, Any, Any], window: PageWindow) -> None:
        assert json_page_window(*requested) == window

    def test_a_negative_limit_is_refused(self) -> None:
        with pytest.raises(ValueError, match="limit must be non-negative"):
            json_page_window(None, -1, None)


# Sync HonuaOgcFeatures coverage


def _ogc_routes() -> dict[str, Any]:
    """Reusable per-route response map for the sync coverage tests."""

    return {
        "/ogc/features": {"title": "Honua"},
        "/ogc/features/conformance": {"conformsTo": ["x"]},
        "/ogc/features/collections": {"collections": []},
        "/ogc/features/collections/parcels": {"id": "parcels"},
        "/ogc/features/collections/parcels/queryables": {"properties": {}},
    }


def test_sync_landing_conformance_collections_get_collection_queryables() -> None:
    seen: list[str] = []
    routes = _ogc_routes()

    def handler(request: httpx.Request) -> httpx.Response:
        raw_path = request.url.raw_path.decode("ascii").split("?")[0]
        seen.append(raw_path)
        return httpx.Response(200, json=routes[raw_path])

    with HonuaClient(
        "http://example.test", transport=httpx.MockTransport(handler)
    ) as client:
        ogc = client.ogc_features()
        assert ogc.landing()["title"] == "Honua"
        assert ogc.conformance()["conformsTo"] == ["x"]
        assert ogc.collections() == {"collections": []}
        assert ogc.get_collection("parcels") == {"id": "parcels"}
        assert ogc.queryables("parcels")["properties"] == {}

    assert seen == [
        "/ogc/features",
        "/ogc/features/conformance",
        "/ogc/features/collections",
        "/ogc/features/collections/parcels",
        "/ogc/features/collections/parcels/queryables",
    ]


def test_sync_items_pages_follows_next_link() -> None:
    seen_paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.raw_path.decode("ascii")
        seen_paths.append(path)
        if "page=2" in path:
            # Final page; no next link, short page count terminates loop
            return httpx.Response(
                200,
                json={
                    "type": "FeatureCollection",
                    "features": [{"id": 3}],
                    "links": [],
                },
            )
        # First page advertises a next link
        return httpx.Response(
            200,
            json={
                "type": "FeatureCollection",
                "features": [{"id": 1}, {"id": 2}],
                "links": [
                    {
                        "rel": "next",
                        "href": "/ogc/features/collections/parcels/items?page=2",
                    }
                ],
            },
        )

    with HonuaClient(
        "http://example.test", transport=httpx.MockTransport(handler)
    ) as client:
        pages = list(
            client.ogc_features().collection("parcels").items_pages(page_size=2)
        )

    assert [page["features"][0]["id"] for page in pages] == [1, 3]
    # First call sends limit=2; second call comes from the next-link href
    assert "limit=2" in seen_paths[0]
    assert "page=2" in seen_paths[1]
    assert len(seen_paths) == 2


def test_sdkpy_002_items_pages_preserves_reverse_proxy_base_path() -> None:
    seen_paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_paths.append(request.url.path)
        if len(seen_paths) == 1:
            return httpx.Response(
                200,
                json={
                    "features": [{"id": 1}],
                    "links": [{"rel": "next", "href": "items?offset=1&limit=1"}],
                },
            )
        return httpx.Response(200, json={"features": [], "links": []})

    with HonuaClient("http://example.test/honua/", transport=httpx.MockTransport(handler)) as client:
        list(client.ogc_features().collection("parcels").items_pages(page_size=1))

    assert seen_paths == [
        "/honua/ogc/features/collections/parcels/items",
        "/honua/ogc/features/collections/parcels/items",
    ]


def test_sdkpy_002_items_pages_resolves_relative_next_against_redirect() -> None:
    """A relative rel=next follows the URL the server answered from."""
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.raw_path.decode())
        # A full final page with no rel=next falls back to offset paging.
        # Keep the terminal page short so a wrong continuation cannot loop.
        if len(seen) > 6:
            return httpx.Response(200, json={"features": [], "links": []})
        if request.url.path.startswith("/honua/"):
            moved = request.url.copy_with(raw_path=request.url.raw_path.replace(b"/honua/", b"/moved/", 1))
            return httpx.Response(307, headers={"Location": str(moved)})
        if len(seen) == 2:
            return httpx.Response(
                200,
                json={
                    "features": [{"id": 1}],
                    "links": [{"rel": "next", "href": "items?offset=1&limit=1"}],
                },
            )
        return httpx.Response(200, json={"features": [{"id": 2}], "links": []})

    with HonuaClient(
        "https://example.test/honua/", transport=httpx.MockTransport(handler), follow_redirects=True
    ) as client:
        # page_size=2 makes the one-feature terminal page short, so the walk
        # stops instead of issuing another offset request.
        pages = list(client.ogc_features().collection("parcels").items_pages(page_size=2))

    assert [page["features"][0]["id"] for page in pages] == [1, 2]
    assert len(seen) == 3
    assert seen[0].startswith("/honua/ogc/features/collections/parcels/items")
    assert seen[1].startswith("/moved/ogc/features/collections/parcels/items")
    assert seen[2].startswith("/moved/ogc/features/collections/parcels/items")
    assert "offset=1" in seen[2]


def test_sync_items_pages_breaks_on_short_final_page_without_next_link() -> None:
    """When a page returns fewer features than requested and has no next
    link, iteration should stop without issuing further requests."""

    request_count = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        request_count["n"] += 1
        return httpx.Response(
            200,
            json={
                "type": "FeatureCollection",
                "features": [{"id": 1}],  # short page
                "links": [],
            },
        )

    with HonuaClient(
        "http://example.test", transport=httpx.MockTransport(handler)
    ) as client:
        features = (
            client.ogc_features().collection("parcels").items_all(page_size=5)
        )

    assert features == [{"id": 1}]
    assert request_count["n"] == 1


def test_sync_iter_items_stops_at_user_limit() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "type": "FeatureCollection",
                "features": [{"id": i} for i in range(10)],
                "links": [],
            },
        )

    with HonuaClient(
        "http://example.test", transport=httpx.MockTransport(handler)
    ) as client:
        emitted = list(
            client.ogc_features().collection("parcels").iter_items(
                page_size=10, limit=3
            )
        )

    assert [item["id"] for item in emitted] == [0, 1, 2]


def test_sync_items_pages_facade_delegates_through_features_class() -> None:
    """``HonuaOgcFeatures.items_pages`` and ``iter_items`` are thin
    facades. Exercising them ensures their bodies are hit."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "type": "FeatureCollection",
                "features": [{"id": 1}],
                "links": [],
            },
        )

    with HonuaClient(
        "http://example.test", transport=httpx.MockTransport(handler)
    ) as client:
        pages = list(client.ogc_features().items_pages("parcels", page_size=5))
        items = list(client.ogc_features().iter_items("parcels", page_size=5))
        items_all = client.ogc_features().items_all("parcels", page_size=5)

    assert pages and items == [{"id": 1}] and items_all == [{"id": 1}]


def test_sync_items_pages_stops_at_the_limit() -> None:
    """``limit`` bounds the number of pages even when next links keep arriving."""

    counter = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        counter["n"] += 1
        return httpx.Response(
            200,
            json={
                "type": "FeatureCollection",
                "features": [{"id": counter["n"]}, {"id": counter["n"] + 100}],
                "links": [{"rel": "next", "href": "/ogc/features/collections/parcels/items?cont"}],
            },
        )

    with HonuaClient(
        "http://example.test", transport=httpx.MockTransport(handler)
    ) as client:
        pages = list(
            client.ogc_features()
            .collection("parcels")
            .items_pages(page_size=2, limit=4)
        )

    assert len(pages) == 2
    assert counter["n"] == 2


def test_sync_items_pages_follows_more_than_one_hundred_links() -> None:
    """A read follows every advertised page, however many there are."""
    total = 150
    counter = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        counter["n"] += 1
        if counter["n"] < total:
            features = [{"id": counter["n"]}, {"id": counter["n"] + 1000}]
            links = [
                {
                    "rel": "next",
                    "href": f"/ogc/features/collections/parcels/items?cont={counter['n']}",
                }
            ]
        else:
            features = [{"id": counter["n"]}]  # short final page terminates the walk
            links = []
        return httpx.Response(
            200,
            json={"type": "FeatureCollection", "features": features, "links": links},
        )

    with HonuaClient(
        "http://example.test", transport=httpx.MockTransport(handler)
    ) as client:
        pages = list(
            client.ogc_features()
            .collection("parcels")
            .items_pages(page_size=2)
        )

    assert len(pages) == total
    assert counter["n"] == total


def test_sync_items_pages_raises_on_non_advancing_next_link() -> None:
    """A server that repeats one ``rel=next`` never reaches its last row."""

    counter = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        counter["n"] += 1
        return httpx.Response(
            200,
            json={
                "type": "FeatureCollection",
                # Full page (== page_size) so the short-page break never fires.
                "features": [{"id": counter["n"]}, {"id": counter["n"] + 100}],
                # Constant, non-null next link -> the cursor never advances.
                "links": [{"rel": "next", "href": "/ogc/features/collections/parcels/items?cont"}],
            },
        )

    with HonuaClient(
        "http://example.test", transport=httpx.MockTransport(handler)
    ) as client, pytest.raises(HonuaIncompleteResultError, match="repeated a link"):
        list(client.ogc_features().collection("parcels").items_pages(page_size=2))

    assert counter["n"] == 2


def test_sync_item_get_uses_crs_parameter() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["raw_path"] = request.url.raw_path.decode("ascii").split("?")[0]
        seen["query"] = dict(request.url.params.multi_items())
        return httpx.Response(200, json={"type": "Feature", "id": "p/1"})

    with HonuaClient(
        "http://example.test", transport=httpx.MockTransport(handler)
    ) as client:
        client.ogc_features().collection("parcels").item("p/1", crs="EPSG:4326")

    assert seen["raw_path"] == "/ogc/features/collections/parcels/items/p%2F1"
    assert seen["query"]["crs"] == "EPSG:4326"


# Async coverage


pytestmark = pytest.mark.anyio


async def test_async_landing_conformance_collections_get_collection_queryables() -> None:
    routes = _ogc_routes()
    seen: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        raw_path = request.url.raw_path.decode("ascii").split("?")[0]
        seen.append(raw_path)
        return httpx.Response(200, json=routes[raw_path])

    async with AsyncHonuaClient(
        "http://example.test", transport=httpx.MockTransport(handler)
    ) as client:
        ogc = client.ogc_features()
        assert (await ogc.landing())["title"] == "Honua"
        assert (await ogc.conformance())["conformsTo"] == ["x"]
        assert await ogc.collections() == {"collections": []}
        assert await ogc.get_collection("parcels") == {"id": "parcels"}
        assert (await ogc.queryables("parcels"))["properties"] == {}

    assert seen == list(routes)


async def test_sdkpy_002_async_items_pages_resolves_relative_next_against_redirect() -> None:
    seen: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.raw_path.decode())
        if len(seen) > 6:
            return httpx.Response(200, json={"features": [], "links": []})
        if request.url.path.startswith("/honua/"):
            moved = request.url.copy_with(raw_path=request.url.raw_path.replace(b"/honua/", b"/moved/", 1))
            return httpx.Response(307, headers={"Location": str(moved)})
        if len(seen) == 2:
            return httpx.Response(
                200,
                json={
                    "features": [{"id": 1}],
                    "links": [{"rel": "next", "href": "items?offset=1&limit=1"}],
                },
            )
        return httpx.Response(200, json={"features": [{"id": 2}], "links": []})

    async with AsyncHonuaClient(
        "https://example.test/honua/", transport=httpx.MockTransport(handler), follow_redirects=True
    ) as client:
        pages = [
            page
            async for page in client.ogc_features().collection("parcels").items_pages(page_size=2)
        ]

    assert [page["features"][0]["id"] for page in pages] == [1, 2]
    assert len(seen) == 3
    assert seen[0].startswith("/honua/ogc/features/collections/parcels/items")
    assert seen[1].startswith("/moved/ogc/features/collections/parcels/items")
    assert seen[2].startswith("/moved/ogc/features/collections/parcels/items")
    assert "offset=1" in seen[2]


async def test_async_items_pages_follows_next_link() -> None:
    seen_paths: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.raw_path.decode("ascii")
        seen_paths.append(path)
        if "page=2" in path:
            return httpx.Response(
                200,
                json={
                    "type": "FeatureCollection",
                    "features": [{"id": 3}],
                    "links": [],
                },
            )
        return httpx.Response(
            200,
            json={
                "type": "FeatureCollection",
                "features": [{"id": 1}, {"id": 2}],
                "links": [
                    {
                        "rel": "next",
                        "href": "/ogc/features/collections/parcels/items?page=2",
                    }
                ],
            },
        )

    async with AsyncHonuaClient(
        "http://example.test", transport=httpx.MockTransport(handler)
    ) as client:
        pages = [
            page
            async for page in client.ogc_features()
            .collection("parcels")
            .items_pages(page_size=2)
        ]

    assert [page["features"][0]["id"] for page in pages] == [1, 3]
    assert "limit=2" in seen_paths[0]
    assert "page=2" in seen_paths[1]
    assert len(seen_paths) == 2


async def test_async_items_pages_raises_on_non_advancing_next_link() -> None:
    """Async form of the repeated ``rel=next`` check."""

    counter = {"n": 0}

    async def handler(request: httpx.Request) -> httpx.Response:
        counter["n"] += 1
        return httpx.Response(
            200,
            json={
                "type": "FeatureCollection",
                "features": [{"id": counter["n"]}, {"id": counter["n"] + 100}],
                "links": [{"rel": "next", "href": "/ogc/features/collections/parcels/items?cont"}],
            },
        )

    async with AsyncHonuaClient(
        "http://example.test", transport=httpx.MockTransport(handler)
    ) as client:
        with pytest.raises(HonuaIncompleteResultError, match="repeated a link"):
            async for _ in client.ogc_features().collection("parcels").items_pages(page_size=2):
                pass

    assert counter["n"] == 2


async def test_async_iter_items_stops_at_user_limit() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "type": "FeatureCollection",
                "features": [{"id": i} for i in range(10)],
                "links": [],
            },
        )

    async with AsyncHonuaClient(
        "http://example.test", transport=httpx.MockTransport(handler)
    ) as client:
        emitted = [
            item
            async for item in client.ogc_features()
            .collection("parcels")
            .iter_items(page_size=10, limit=3)
        ]

    assert [item["id"] for item in emitted] == [0, 1, 2]


async def test_async_items_pages_facade_delegates() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "type": "FeatureCollection",
                "features": [{"id": 1}],
                "links": [],
            },
        )

    async with AsyncHonuaClient(
        "http://example.test", transport=httpx.MockTransport(handler)
    ) as client:
        pages = [
            page
            async for page in client.ogc_features().items_pages(
                "parcels", page_size=5
            )
        ]
        items = [
            item
            async for item in client.ogc_features().iter_items(
                "parcels", page_size=5
            )
        ]
        all_items = await client.ogc_features().items_all("parcels", page_size=5)

    assert pages and items == [{"id": 1}] and all_items == [{"id": 1}]


async def test_async_item_crud_full_surface() -> None:
    seen: list[dict[str, Any]] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8")) if request.content else None
        seen.append(
            {
                "method": request.method,
                "path": request.url.raw_path.decode("ascii").split("?")[0],
                "content_type": request.headers.get("content-type", ""),
                "body": body,
                "query": dict(request.url.params.multi_items()),
            }
        )
        if request.method == "DELETE":
            return httpx.Response(204)
        return httpx.Response(200, json={"type": "Feature", "id": "p/1"})

    feature = {"type": "Feature", "geometry": None, "properties": {"a": 1}}
    async with AsyncHonuaClient(
        "http://example.test", transport=httpx.MockTransport(handler)
    ) as client:
        ogc = client.ogc_features()
        parcels = ogc.collection("parcels")
        assert (await parcels.item("p/1", crs="EPSG:4326"))["id"] == "p/1"
        assert (await parcels.create_item(feature))["id"] == "p/1"
        assert (await parcels.replace_item("p/1", feature, crs="EPSG:4326"))[
            "id"
        ] == "p/1"
        assert (
            await parcels.patch_item(
                "p/1", {"properties": {"a": 2}}, crs="EPSG:4326"
            )
        )["id"] == "p/1"
        await parcels.delete_item("p/1", crs="EPSG:4326")

    assert [(entry["method"], entry["path"]) for entry in seen] == [
        ("GET", "/ogc/features/collections/parcels/items/p%2F1"),
        ("POST", "/ogc/features/collections/parcels/items"),
        ("PUT", "/ogc/features/collections/parcels/items/p%2F1"),
        ("PATCH", "/ogc/features/collections/parcels/items/p%2F1"),
        ("DELETE", "/ogc/features/collections/parcels/items/p%2F1"),
    ]
    assert seen[1]["content_type"].startswith("application/geo+json")
    assert seen[3]["content_type"].startswith("application/merge-patch+json")
    assert seen[4]["query"]["crs"] == "EPSG:4326"


async def test_async_items_all_zero_limit_skips_requests() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("limit=0 should not issue any requests")

    async with AsyncHonuaClient(
        "http://example.test", transport=httpx.MockTransport(handler)
    ) as client:
        assert (
            await client.ogc_features().collection("parcels").items_all(limit=0)
        ) == []
