"""A gRPC read of more ids than one request may name returns every selected row once."""

from __future__ import annotations

import inspect
from collections.abc import AsyncIterator, Iterator
from typing import Any

import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient, Query, _source_grpc
from honua_sdk.errors import HonuaGrpcError
from honua_sdk.grpc import Feature, FeaturePage, QueryFeaturesResponse
from honua_sdk.models import Pagination

pytestmark = pytest.mark.anyio

SERVER_ID_LIMIT = 400
SELECTED = tuple(range(9_000, 0, -10))
IN_ORDER = sorted(SELECTED)
COUNT = Query(ids=SELECTED, aggregation={"return_count_only": True})


def _selection(**window: int | None) -> Query:
    return Query(ids=(*SELECTED, SELECTED[0]), pagination=Pagination(**window))


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


class _IdLimitedLayer:
    def __init__(self) -> None:
        self.id_counts: list[int] = []

    def __enter__(self) -> _IdLimitedLayer:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def _selected(self, request: Any) -> tuple[Feature, ...]:
        self.id_counts.append(len(request.ids))
        if len(request.ids) > SERVER_ID_LIMIT:
            raise HonuaGrpcError("INVALID_ARGUMENT", f"object_ids cannot exceed {SERVER_ID_LIMIT} values.")
        return tuple(Feature(id=object_id, attributes={}) for object_id in sorted(request.ids))

    def query_features(self, request: Any) -> QueryFeaturesResponse:
        rows = self._selected(request)
        if request.return_count_only:
            return QueryFeaturesResponse(count=len(rows))
        window = rows[request.offset :][: request.limit or None]
        return QueryFeaturesResponse(
            features=window, exceeded_transfer_limit=request.offset + len(window) < len(rows)
        )

    def query_features_stream(self, request: Any) -> Iterator[FeaturePage]:
        yield FeaturePage(features=self._selected(request), is_last_page=True)


class _AsyncIdLimitedLayer(_IdLimitedLayer):
    async def __aenter__(self) -> _AsyncIdLimitedLayer:
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    async def query_features(self, request: Any) -> QueryFeaturesResponse:  # type: ignore[override]
        return super().query_features(request)

    async def query_features_stream(self, request: Any) -> AsyncIterator[FeaturePage]:  # type: ignore[override]
        for page in super().query_features_stream(request):
            yield page


@pytest.fixture(params=[_IdLimitedLayer, _AsyncIdLimitedLayer])
def layer(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> _IdLimitedLayer:
    opened: _IdLimitedLayer = request.param()
    for client_type in (HonuaClient, AsyncHonuaClient):
        monkeypatch.setattr(client_type, "grpc", lambda *_, **__: opened)
    return opened


async def _read(layer: _IdLimitedLayer, method: str, query: Query) -> Any:
    client_type = AsyncHonuaClient if isinstance(layer, _AsyncIdLimitedLayer) else HonuaClient
    answer = getattr(client_type("http://example.test").layer("parcels", 0, protocol="grpc"), method)(query)
    if isinstance(answer, AsyncIterator):
        return [feature async for feature in answer]
    return await answer if inspect.isawaitable(answer) else answer


@pytest.mark.parametrize("method", ["query", "query_all", "stream"])
@pytest.mark.parametrize("limit", [None, 600])
async def test_every_selected_row_is_read_once(
    layer: _IdLimitedLayer, method: str, limit: int | None
) -> None:
    answer = await _read(layer, method, _selection(limit=limit))
    features = answer.features if method == "query" else answer
    assert [feature.id for feature in features] == IN_ORDER[:limit]
    if method == "query":
        assert answer.exceeded_transfer_limit is (limit is not None)


async def test_a_limit_at_the_end_of_a_request_still_says_that_rows_remain(
    layer: _IdLimitedLayer
) -> None:
    result = await _read(layer, "query", _selection(limit=250))
    assert (len(result.features), result.exceeded_transfer_limit, layer.id_counts) == (250, True, [250])


async def test_a_limit_of_no_rows_sends_no_request(layer: _IdLimitedLayer) -> None:
    result = await _read(layer, "query", _selection(limit=0))
    assert (result.features, result.exceeded_transfer_limit, layer.id_counts) == ((), False, [])


async def test_a_count_covers_the_whole_selection(
    layer: _IdLimitedLayer
) -> None:
    result = await _read(layer, "query", COUNT)
    assert (result.total_count, result.features) == (len(SELECTED), ())


async def test_a_stream_asks_for_no_more_ids_after_its_limit(
    layer: _IdLimitedLayer, monkeypatch: pytest.MonkeyPatch
) -> None:
    built: list[int] = []
    build = _source_grpc._build_grpc_request
    monkeypatch.setattr(
        _source_grpc, "_build_grpc_request", lambda *args, **options: built.append(1) or build(*args, **options)
    )
    assert len(list(await _read(layer, "stream", _selection(limit=10)))) == 10
    assert (len(built), layer.id_counts) == (1, [250])


@pytest.mark.parametrize("limit", [None, 600, 0])
async def test_arrow_tables_hold_every_selected_row_once(layer: _IdLimitedLayer, limit: int | None) -> None:
    pytest.importorskip("pyarrow")
    tables = await _read(layer, "iter_arrow", _selection(limit=limit))
    assert sum(table.num_rows for table in tables) == len(IN_ORDER[:limit])
    assert max(layer.id_counts, default=0) <= SERVER_ID_LIMIT


@pytest.mark.parametrize("whole", [Query(ids=SELECTED, order_by="name"), _selection(offset=5)], ids=["order", "offset"])
async def test_an_order_or_offset_is_never_applied_to_a_part(
    layer: _IdLimitedLayer, whole: Query
) -> None:
    with pytest.raises(HonuaGrpcError, match="cannot exceed"):
        await _read(layer, "query", whole)
    assert layer.id_counts == [len(whole.ids or ())]
