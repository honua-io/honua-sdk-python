"""Feature reads return every row of a layer that needs more than one hundred pages."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from typing import Any

import httpx
import pytest

from _large_layer import ALL_IDS, LargeLayer

from honua_sdk import AsyncHonuaClient, HonuaClient, HonuaIncompleteResultError

PAGE_SIZE = 80
PAGE_COUNT = 150
pytestmark = pytest.mark.anyio


@pytest.fixture
def layer() -> LargeLayer:
    return LargeLayer()


@pytest.fixture
def client(layer: LargeLayer) -> Iterator[HonuaClient]:
    with HonuaClient("https://example.test", transport=httpx.MockTransport(layer.handle)) as client:
        yield client


@pytest.fixture
async def async_client(layer: LargeLayer) -> AsyncIterator[AsyncHonuaClient]:
    transport = httpx.MockTransport(layer.handle_async)
    async with AsyncHonuaClient("https://example.test", transport=transport) as client:
        yield client


def test_sync_reads_return_every_row(client: HonuaClient, layer: LargeLayer) -> None:
    source = client.layer("parcels", 0)
    reads: dict[str, Any] = {
        "query": lambda: source.query(page_size=PAGE_SIZE).features,
        "query_all": lambda: source.query_all(page_size=PAGE_SIZE),
        "stream": lambda: source.stream(page_size=PAGE_SIZE),
        "iter_features": lambda: source.iter_features(page_size=PAGE_SIZE),
        "client.query": lambda: client.query("parcels", page_size=PAGE_SIZE).features,
        "client.iter_query": lambda: client.iter_query("parcels", page_size=PAGE_SIZE),
    }
    for name, read in reads.items():
        layer.page_requests = 0
        assert [feature.id for feature in read()] == ALL_IDS, name
        assert layer.page_requests == PAGE_COUNT, name
    layer.page_requests = 0
    features = client.query_features_all("parcels", 0, page_size=PAGE_SIZE)
    assert [feature.object_id for feature in features] == ALL_IDS
    assert layer.page_requests == PAGE_COUNT


async def test_async_reads_return_every_row(async_client: AsyncHonuaClient, layer: LargeLayer) -> None:
    source = async_client.layer("parcels", 0)

    async def collect(rows: AsyncIterator[Any]) -> list[Any]:
        return [row async for row in rows]

    reads: dict[str, Any] = {
        "query": (await source.query(page_size=PAGE_SIZE)).features,
        "query_all": await source.query_all(page_size=PAGE_SIZE),
        "stream": await collect(source.stream(page_size=PAGE_SIZE)),
        "iter_features": await collect(source.iter_features(page_size=PAGE_SIZE)),
        "client.query": (await async_client.query("parcels", page_size=PAGE_SIZE)).features,
        "client.iter_query": await collect(async_client.iter_query("parcels", page_size=PAGE_SIZE)),
    }
    for name, features in reads.items():
        assert [feature.id for feature in features] == ALL_IDS, name
    assert layer.page_requests == PAGE_COUNT * len(reads)
    features = await async_client.query_features_all("parcels", 0, page_size=PAGE_SIZE)
    assert [feature.object_id for feature in features] == ALL_IDS


def test_update_cursor_visits_every_row(client: HonuaClient) -> None:
    with client.layer("parcels", 0).update_cursor(page_size=PAGE_SIZE) as cursor:
        assert [row.object_id for row in cursor] == ALL_IDS


async def test_async_update_cursor_visits_every_row(async_client: AsyncHonuaClient) -> None:
    async with async_client.layer("parcels", 0).update_cursor(page_size=PAGE_SIZE) as cursor:
        assert [row.object_id async for row in cursor] == ALL_IDS


def _rows(*object_ids: int, more: bool) -> dict[str, Any]:
    return LargeLayer._page(list(object_ids), more=more)


@pytest.mark.parametrize(
    ("pages", "rows_read", "resume_offset"),
    [
        pytest.param([_rows(1, 2, more=True)], 2, 7, id="server-ignores-the-offset"),
        pytest.param([_rows(1, 2, more=True), _rows(more=True)], 2, 7, id="empty-page-with-more-rows"),
    ],
)
async def test_stalled_walk_raises_with_the_resume_offset(
    pages: list[dict[str, Any]], rows_read: int, resume_offset: int
) -> None:
    def stalled(served: list[int]) -> httpx.Response:
        page = pages[min(len(served), len(pages) - 1)]
        served.append(1)
        return httpx.Response(200, json=page)

    sync_served: list[int] = []
    with (
        HonuaClient("https://example.test", transport=httpx.MockTransport(lambda _: stalled(sync_served))) as client,
        pytest.raises(HonuaIncompleteResultError) as sync_error,
    ):
        client.layer("parcels", 0).query_all(page_size=2, offset=5)

    async_served: list[int] = []

    async def handle(_: httpx.Request) -> httpx.Response:
        return stalled(async_served)

    async with AsyncHonuaClient("https://example.test", transport=httpx.MockTransport(handle)) as client:
        with pytest.raises(HonuaIncompleteResultError) as async_error:
            await client.layer("parcels", 0).query_all(page_size=2, offset=5)
    for error in (sync_error.value, async_error.value):
        assert (error.rows_read, error.resume_offset) == (rows_read, resume_offset)
        assert str(resume_offset) in str(error)
    assert len(sync_served) == len(async_served) == 2


def test_rows_already_streamed_are_kept_when_the_walk_stalls() -> None:
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json=_rows(1, 2, more=True)))
    received: list[Any] = []
    with (
        HonuaClient("https://example.test", transport=transport) as client,
        pytest.raises(HonuaIncompleteResultError),
    ):
        for feature in client.layer("parcels", 0).stream(page_size=2):
            received.append(feature.id)
    assert received == [1, 2]


def test_a_limit_needs_no_page_past_it(client: HonuaClient, layer: LargeLayer) -> None:
    source = client.layer("parcels", 0)
    assert [feature.id for feature in source.query_all(limit=250, offset=10, page_size=100)] == ALL_IDS[10:260]
    assert layer.page_requests == 3
    assert source.query_all(limit=0) == ()
    assert layer.page_requests == 3


@pytest.mark.parametrize("read", ["query", "query_all", "to_arrow"])
def test_reads_have_no_page_cap(client: HonuaClient, read: str) -> None:
    with pytest.raises(TypeError, match="max_pages"):
        getattr(client.layer("parcels", 0), read)(max_pages=1)
