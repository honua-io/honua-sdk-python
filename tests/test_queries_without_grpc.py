"""A client without the ``grpc`` extra answers counts and statistics over the HTTP protocols."""

from __future__ import annotations

import inspect
import sys
from typing import Any

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient, Query, SourceDescriptor
from honua_sdk.models import SourceLocator

from _optional_libraries import hide_libraries

pytestmark = pytest.mark.anyio

SUM = {"statisticType": "sum", "onStatisticField": "acres", "outStatisticFieldName": "total"}
GROUPED = {"out_statistics": [SUM], "group_by": ["zone"]}


@pytest.fixture(autouse=True)
def without_grpc(monkeypatch: pytest.MonkeyPatch) -> None:
    hide_libraries(monkeypatch, "grpc")
    for name in [name for name in sys.modules if name.startswith("honua_sdk.grpc")]:
        monkeypatch.setitem(sys.modules, name, None)


def _answer(request: httpx.Request) -> httpx.Response:
    if "/FeatureServer/" in request.url.path:
        if request.url.params.get("returnCountOnly") == "true":
            return httpx.Response(200, json={"count": 5})
        return httpx.Response(200, json={"features": [{"attributes": {"zone": "R1", "total": 5}}]})
    rows = [{"zone": "R1", "acres": 2}, {"zone": "R1", "acres": 3}]
    if "odata" in request.url.path.lower():
        entities = [{"ObjectId": number, **row} for number, row in enumerate(rows, 1)]
        return httpx.Response(200, json={"value": entities[int(request.url.params.get("$skip", 0)) :]})
    features = [
        {"type": "Feature", "id": number, "geometry": None, "properties": row} for number, row in enumerate(rows, 1)
    ]
    return httpx.Response(200, json={"type": "FeatureCollection", "features": features})


async def _query(client_type: Any, protocol: str, aggregation: dict[str, Any]) -> Any:
    client = client_type("https://example.test", transport=httpx.MockTransport(_answer))
    locator = SourceLocator(service_id="parcels", layer_id=0, collection_id="0")
    source = client.source(SourceDescriptor(id="parcels", protocol=protocol, locator=locator))
    answer = source.query(Query(aggregation=aggregation))
    result = await answer if inspect.isawaitable(answer) else answer
    closed = client.close()
    await closed if inspect.isawaitable(closed) else closed
    return result


both_clients = pytest.mark.parametrize("client_type", [HonuaClient, AsyncHonuaClient])


@both_clients
@pytest.mark.parametrize("protocol", ["geoservices-feature-service", "ogc-features", "odata"])
async def test_grouped_statistics(client_type: Any, protocol: str) -> None:
    result = await _query(client_type, protocol, GROUPED)

    assert [feature.properties for feature in result.features] == [{"zone": "R1", "total": 5}]


@both_clients
async def test_a_count(client_type: Any) -> None:
    result = await _query(client_type, "geoservices-feature-service", {"return_count_only": True})

    assert result.total_count == 5
