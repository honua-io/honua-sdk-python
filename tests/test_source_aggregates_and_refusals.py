"""Aggregates are rows of the result, and a source that cannot be addressed is refused with an SDK error."""

from __future__ import annotations

import inspect
from typing import Any

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaCapabilityNotSupportedError, HonuaClient, Query, SourceDescriptor
from honua_sdk.models import SourceLocator

pytestmark = pytest.mark.anyio

SUM = {"statisticType": "sum", "onStatisticField": "acres", "outStatisticFieldName": "acres_sum"}
CLIENT_TYPES = [HonuaClient, AsyncHonuaClient]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


PLACED = {"attributes": {}, "geometry": {"x": 1, "y": 2, "spatialReference": {"wkid": 4326}}}


async def _query(source: Any, query: Query) -> Any:
    result = source.query(query)
    return await result if inspect.isawaitable(result) else result


@pytest.mark.parametrize("client_type", CLIENT_TYPES)
async def test_statistics_are_the_aggregate_rows(client_type: type[Any]) -> None:
    rows = [{"zone": "R1", "acres_sum": 12.5}, {"zone": "R2", "acres_sum": None}]
    reply = httpx.Response(200, json={"features": [{"attributes": row} for row in rows]})
    client = client_type("http://example.test", transport=httpx.MockTransport(lambda _: reply))
    result = await _query(client.layer("parcels", 0), Query(aggregation={"out_statistics": [SUM], "group_by": "zone"}))
    assert [dict(row) for row in result.aggregate_rows] == rows


@pytest.mark.parametrize("client_type", CLIENT_TYPES)
async def test_a_plain_read_has_no_aggregate_rows(client_type: type[Any]) -> None:
    reply = httpx.Response(200, json={"features": [{"attributes": {"OBJECTID": 1}}]})
    client = client_type("http://example.test", transport=httpx.MockTransport(lambda _: reply))
    assert (await _query(client.layer("parcels", 0), Query())).aggregate_rows == ()


@pytest.mark.parametrize("client_type", CLIENT_TYPES)
@pytest.mark.parametrize(
    ("method", "arguments"),
    [("query", {}), ("apply_edits", {"deletes": [1]}), ("apply_edits", {"adds": [PLACED]})],
)
async def test_a_grpc_layer_without_a_number_is_refused(
    client_type: type[Any], method: str, arguments: dict[str, Any]
) -> None:
    locator = SourceLocator(service_id="parcels", layer_id="roads")  # type: ignore[arg-type]
    source = client_type("http://example.test").source(SourceDescriptor(id="roads", protocol="grpc", locator=locator))
    with pytest.raises(HonuaCapabilityNotSupportedError, match="a layer is a number, not 'roads'"):
        call = getattr(source, method)(**arguments)
        if inspect.isawaitable(call):
            await call


@pytest.mark.parametrize("client_type", CLIENT_TYPES)
@pytest.mark.parametrize("layer_id", ["", False, True])
async def test_a_grpc_layer_is_never_guessed(client_type: type[Any], layer_id: Any) -> None:
    locator = SourceLocator(service_id="parcels", layer_id=layer_id)
    source = client_type("http://example.test").source(SourceDescriptor(id="roads", protocol="grpc", locator=locator))
    with pytest.raises(HonuaCapabilityNotSupportedError, match="a layer is a number"):
        await _query(source, Query())
