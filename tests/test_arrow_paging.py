"""GeoArrow batches cover the whole layer whatever page size the server applies."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

import httpx
import pytest

from _arrow_tables import arrow_table
from _large_layer import LargeLayer

from honua_sdk import AsyncHonuaClient, HonuaClient, HonuaHttpError, HonuaIncompleteResultError

pytestmark = pytest.mark.anyio


class ArrowLayer(LargeLayer):
    """Serve Arrow pages, and rows only up to ``readable_rows``."""

    def __init__(self, *, row_count: int, max_record_count: int, readable_rows: int | None = None) -> None:
        super().__init__(row_count=row_count, max_record_count=max_record_count)
        self.readable_rows = row_count if readable_rows is None else readable_rows
        self.offsets: list[int] = []
        self.count_params: list[dict[str, str]] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        assert request.url.params.get("returnCountOnly") == "true"
        self.count_params.append(dict(request.url.params))
        return super().handle(request)

    def page(self, extra_params: dict[str, Any]) -> Any:
        start = int(extra_params["resultOffset"])
        self.offsets.append(start)
        stop = min(start + min(int(extra_params["resultRecordCount"]), self.max_record_count), self.readable_rows)
        return arrow_table([{"id": object_id} for object_id in range(start + 1, stop + 1)])


def _ids(batches: Iterable[Any]) -> list[int]:
    return [row["id"] for batch in batches for row in batch.to_pylist()]


async def _read_sync(monkeypatch: pytest.MonkeyPatch, layer: ArrowLayer, **options: Any) -> list[int]:
    pytest.importorskip("pyarrow")
    monkeypatch.setattr(HonuaClient, "query_arrow", lambda *_args, **page: layer.page(page["extra_params"]))
    with HonuaClient("https://example.test", transport=httpx.MockTransport(layer.handle)) as client:
        return _ids(client.iter_arrow("parcels", 0, **options))


async def _read_async(monkeypatch: pytest.MonkeyPatch, layer: ArrowLayer, **options: Any) -> list[int]:
    async def query_arrow(*_args: Any, **page_options: Any) -> Any:
        return layer.page(page_options["extra_params"])

    pytest.importorskip("pyarrow")
    monkeypatch.setattr(AsyncHonuaClient, "query_arrow", query_arrow)
    transport = httpx.MockTransport(layer.handle_async)
    async with AsyncHonuaClient("https://example.test", transport=transport) as client:
        return _ids([batch async for batch in client.iter_arrow("parcels", 0, **options)])


async def _read_both(
    monkeypatch: pytest.MonkeyPatch, layer: ArrowLayer, **options: Any
) -> tuple[list[int], list[int]]:
    return await _read_sync(monkeypatch, layer, **options), await _read_async(monkeypatch, layer, **options)


async def test_pages_shorter_than_requested_do_not_end_the_read(monkeypatch: pytest.MonkeyPatch) -> None:
    layer = ArrowLayer(row_count=2752, max_record_count=700)
    expected = list(range(1, 2753))
    reads = await _read_both(monkeypatch, layer, page_size=1000)
    assert [len(ids) for ids in reads] == [2752, 2752]
    assert reads == (expected, expected)
    assert layer.offsets == [0, 700, 1400, 2100] * 2


async def test_read_continues_past_one_hundred_pages(monkeypatch: pytest.MonkeyPatch) -> None:
    layer = ArrowLayer(row_count=300, max_record_count=2)
    expected = list(range(1, 301))
    reads = await _read_both(monkeypatch, layer, page_size=2)
    assert [len(ids) for ids in reads] == [300, 300]
    assert reads == (expected, expected)
    assert len(layer.offsets) == 300


async def test_one_count_request_carries_the_filters(monkeypatch: pytest.MonkeyPatch) -> None:
    layer = ArrowLayer(row_count=30, max_record_count=10)
    await _read_both(monkeypatch, layer, where="zone = 'R1'", extra_params={"geometry": "1,2,3,4"})
    assert len(layer.count_params) == 2
    for params in layer.count_params:
        assert (params["where"], params["geometry"]) == ("zone = 'R1'", "1,2,3,4")
        assert "resultOffset" not in params and "resultRecordCount" not in params


async def test_limit_and_offset_span_short_pages(monkeypatch: pytest.MonkeyPatch) -> None:
    layer = ArrowLayer(row_count=2752, max_record_count=700)
    expected = list(range(101, 1601))
    assert await _read_both(monkeypatch, layer, offset=100, limit=1500) == (expected, expected)


async def test_limit_met_by_the_first_page_needs_no_count(monkeypatch: pytest.MonkeyPatch) -> None:
    layer = ArrowLayer(row_count=2752, max_record_count=700)
    assert await _read_both(monkeypatch, layer, limit=5) == ([1, 2, 3, 4, 5], [1, 2, 3, 4, 5])
    assert layer.count_params == []


@pytest.mark.parametrize("read", [_read_sync, _read_async])
async def test_rows_missing_from_the_server_count_raise(monkeypatch: pytest.MonkeyPatch, read: Any) -> None:
    layer = ArrowLayer(row_count=2752, max_record_count=700, readable_rows=1400)
    with pytest.raises(HonuaIncompleteResultError) as error:
        await read(monkeypatch, layer)
    assert (error.value.rows_read, error.value.resume_offset) == (1400, 1400)


async def test_distinct_rows_are_read_until_an_empty_page(monkeypatch: pytest.MonkeyPatch) -> None:
    layer = ArrowLayer(row_count=30, max_record_count=10)
    expected = list(range(1, 31))
    options = {"extra_params": {"returnDistinctValues": "true"}}
    assert await _read_both(monkeypatch, layer, **options) == (expected, expected)
    assert (layer.offsets, layer.count_params) == ([0, 10, 20, 30] * 2, [])


@pytest.mark.parametrize("read", [_read_sync, _read_async])
async def test_a_server_that_ignores_the_offset_is_reported(monkeypatch: pytest.MonkeyPatch, read: Any) -> None:
    layer = ArrowLayer(row_count=30, max_record_count=10)
    monkeypatch.setattr(layer, "page", lambda _params: arrow_table([{"id": 1}]))
    with pytest.raises(HonuaIncompleteResultError, match="previous page again"):
        await read(monkeypatch, layer, extra_params={"returnDistinctValues": "true"})


class ZoneLayer(ArrowLayer):
    """Rows without an object id, of which the first 25 are equal."""

    def __init__(self, *, row_count: int, max_record_count: int, honours_offset: bool) -> None:
        super().__init__(row_count=row_count, max_record_count=max_record_count)
        self.honours_offset = honours_offset

    def page(self, extra_params: dict[str, Any]) -> Any:
        rows = super().page(extra_params if self.honours_offset else {**extra_params, "resultOffset": 0}).to_pylist()
        return arrow_table([{"id": 1 if row["id"] <= 25 else row["id"]} for row in rows])


@pytest.mark.parametrize("read", [_read_sync, _read_async])
@pytest.mark.parametrize("window", [{"page_size": 10}, {"page_size": 10, "limit": 15}])
async def test_repeated_pages_without_object_ids_are_reported_despite_a_count(
    monkeypatch: pytest.MonkeyPatch, read: Any, window: dict[str, int]
) -> None:
    layer = ZoneLayer(row_count=30, max_record_count=10, honours_offset=False)
    with pytest.raises(HonuaIncompleteResultError, match="previous page again") as error:
        await read(monkeypatch, layer, **window)
    assert error.value.rows_read == 10


async def test_equal_pages_from_a_server_that_honours_the_offset_are_all_read(monkeypatch: pytest.MonkeyPatch) -> None:
    layer = ZoneLayer(row_count=30, max_record_count=10, honours_offset=True)
    expected = [1] * 25 + [26, 27, 28, 29, 30]
    assert await _read_both(monkeypatch, layer, page_size=10) == (expected, expected)
    assert layer.offsets == [0, 10, 30, 20] * 2


class LayerWithHighestOffset(ZoneLayer):
    def page(self, extra_params: dict[str, Any]) -> Any:
        if int(extra_params["resultOffset"]) > 15:
            raise HonuaHttpError(400, "The offset is too high.")
        return super().page(extra_params)


@pytest.mark.parametrize("read", [_read_sync, _read_async])
async def test_a_server_with_a_highest_offset_still_answers_a_limited_read(
    monkeypatch: pytest.MonkeyPatch, read: Any
) -> None:
    layer = LayerWithHighestOffset(row_count=30, max_record_count=5, honours_offset=True)

    assert await read(monkeypatch, layer, page_size=5, limit=15) == [1] * 15


@pytest.mark.parametrize("read", [_read_sync, _read_async])
async def test_statistics_groups_are_read_past_a_page_cap(monkeypatch: pytest.MonkeyPatch, read: Any) -> None:
    layer = ArrowLayer(row_count=30, max_record_count=20)
    grouped = {"outStatistics": "[]", "groupByFieldsForStatistics": "id"}
    ids = await read(monkeypatch, layer, page_size=1000, extra_params=grouped)
    assert ids == list(range(1, 31))
    assert layer.count_params == []


async def test_ungrouped_statistics_take_one_request(monkeypatch: pytest.MonkeyPatch) -> None:
    layer = ArrowLayer(row_count=1, max_record_count=20)
    assert await _read_both(monkeypatch, layer, extra_params={"outStatistics": "[]"}) == ([1], [1])
    assert layer.offsets == [0, 0]


def test_page_cap_is_not_an_option(monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("pyarrow")
    with HonuaClient("https://example.test") as client, pytest.raises(TypeError, match="max_pages"):
        list(client.iter_arrow("parcels", 0, max_pages=1))


@pytest.mark.parametrize("read", [_read_sync, _read_async])
async def test_repeated_statistics_rows_are_reported(monkeypatch: pytest.MonkeyPatch, read: Any) -> None:
    layer = ArrowLayer(row_count=2, max_record_count=2)
    answers = iter([arrow_table([{"id": 1}, {"id": 2}])] * 3)
    monkeypatch.setattr(layer, "page", lambda _params: next(answers))
    with pytest.raises(HonuaIncompleteResultError, match="previous page again"):
        await read(monkeypatch, layer, page_size=2, extra_params={"outStatistics": "[]"})
