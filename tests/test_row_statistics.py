"""Statistics by group over a protocol that has none come from a complete read, and the result says so."""

from __future__ import annotations

import inspect
import statistics
from typing import Any

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaCapabilityNotSupportedError, HonuaClient, Query, SourceDescriptor
from honua_sdk.models import SourceLocator

pytestmark = pytest.mark.anyio

PAGE_SIZE = 4
BIG = 9_007_199_254_740_993
ROWS: list[dict[str, Any]] = [
    {"zone": "R2", "acres": 1.5, "count": 3, "seen": "2026-01-01T00:00:00.5Z"},
    {"zone": "R1", "acres": 10, "count": BIG, "seen": "2026-03-01T00:00:00Z"},
    {"zone": None, "acres": 4, "count": 1, "seen": None},
    {"zone": "R2", "acres": 2.5, "count": 4, "seen": "2026-01-01T00:00:00Z"},
    {"zone": "R1", "acres": None, "count": BIG, "seen": "2026-02-28T23:00:00-05:00"},
    {"zone": "R3", "acres": None, "count": None, "seen": None},
    {"zone": "R2", "acres": 5.0, "count": 5, "seen": "2026-01-02T00:00:00Z"},
]


def _statistic(kind: str, name: str) -> dict[str, str]:
    return {"statisticType": kind, "onStatisticField": name, "outStatisticFieldName": f"{name}_{kind}"}


SUM_OF_ACRES = _statistic("sum", "acres")


class RowServer:
    """Serves ``ROWS`` in pages, as an OGC API Features collection or an OData feature set."""

    def __init__(self, protocol: str, rows: list[dict[str, Any]] = ROWS) -> None:
        self.protocol, self.rows = protocol, rows
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        prefix = "$" if self.protocol == "odata" else ""
        skip = int(request.url.params.get("$skip" if prefix else "offset", 0))
        size = min(PAGE_SIZE, int(request.url.params.get("$top" if prefix else "limit", PAGE_SIZE)))
        page = list(enumerate(self.rows, 1))[skip : skip + size]
        more = skip + size < len(self.rows)
        following = str(request.url.copy_set_param("$skip" if prefix else "offset", skip + size))
        if self.protocol == "odata":
            body: dict[str, Any] = {"value": [{"ObjectId": number, **row} for number, row in page]}
            return httpx.Response(200, json={**body, **({"@odata.nextLink": following} if more else {})})
        features = [{"type": "Feature", "id": number, "geometry": None, "properties": row} for number, row in page]
        links = [{"rel": "next", "href": following}] if more else []
        body = {"type": "FeatureCollection", "features": features, "numberMatched": len(self.rows), "links": links}
        return httpx.Response(200, json=body)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(params=["ogc-features", "odata"])
def server(request: pytest.FixtureRequest) -> RowServer:
    return RowServer(request.param)


@pytest.fixture(params=[HonuaClient, AsyncHonuaClient])
def client_type(request: pytest.FixtureRequest) -> type[Any]:
    return request.param


def _source(server: RowServer, client_type: type[Any] = HonuaClient) -> Any:
    client = client_type("http://example.test", transport=httpx.MockTransport(server))
    locator = SourceLocator(collection_id="parcels", layer_id=7)
    return client.source(SourceDescriptor(id="parcels", protocol=server.protocol, locator=locator))


async def _query(source: Any, query: Query, **options: Any) -> Any:
    result = source.query(query, **options)
    return await result if inspect.isawaitable(result) else result


async def test_groups_are_computed_from_every_page(server: RowServer, client_type: type[Any]) -> None:
    definitions = [_statistic("count", "objectid"), SUM_OF_ACRES, _statistic("sum", "count")]
    query = Query(aggregation={"out_statistics": definitions, "group_by": ["zone"]})
    result = await _query(_source(server, client_type), query)

    assert list(result.aggregate_rows) == [
        {"zone": "R1", "objectid_count": 2, "acres_sum": 10, "count_sum": 2 * BIG},
        {"zone": "R2", "objectid_count": 3, "acres_sum": 9.0, "count_sum": 12},
        {"zone": "R3", "objectid_count": 1, "acres_sum": None, "count_sum": None},
        {"zone": None, "objectid_count": 1, "acres_sum": 4, "count_sum": 1},
    ]
    assert [feature.properties for feature in result.features] == list(result.aggregate_rows)
    assert not result.exceeded_transfer_limit
    assert len(server.requests) >= 2
    asked = server.requests[0].url.params["$select" if server.protocol == "odata" else "properties"]
    assert set(asked.split(",")) == {"zone", "objectid", "acres", "count"}


async def test_the_result_says_that_the_sdk_computed_the_statistics(server: RowServer, client_type: type[Any]) -> None:
    query = Query(aggregation={"out_statistics": [SUM_OF_ACRES]})
    result = await _query(_source(server, client_type), query)
    (degraded,) = result.degraded
    assert (degraded.capability, degraded.protocol, degraded.source_id) == ("queryAggregate", server.protocol, "parcels")
    assert "7 rows" in degraded.reason
    assert (await _query(_source(server, client_type), Query())).degraded == ()


def test_every_statistic_ignores_nulls(server: RowServer) -> None:
    kinds = ["count", "sum", "min", "max", "avg", "stddev", "var"]
    query = Query(aggregation={"out_statistics": [_statistic(kind, "acres") for kind in kinds]})
    (row,) = _source(server).query(query).aggregate_rows
    acres = [1.5, 10, 4, 2.5, 5.0]
    assert row == {
        "acres_count": 5,
        "acres_sum": 23.0,
        "acres_min": 1.5,
        "acres_max": 10,
        "acres_avg": pytest.approx(4.6),
        "acres_stddev": pytest.approx(statistics.stdev(acres)),
        "acres_var": pytest.approx(statistics.variance(acres)),
    }


def test_the_spread_of_one_value_is_null(server: RowServer) -> None:
    query = Query(aggregation={"out_statistics": [_statistic("stddev", "acres"), _statistic("var", "acres")]})
    server.rows = ROWS[:1]
    assert _source(server).query(query).aggregate_rows == ({"acres_stddev": None, "acres_var": None},)


def test_timestamps_compare_as_instants(server: RowServer) -> None:
    query = Query(aggregation={"out_statistics": [_statistic("min", "seen"), _statistic("max", "seen")]})
    (row,) = _source(server).query(query).aggregate_rows
    assert row == {"seen_min": "2026-01-01T00:00:00Z", "seen_max": "2026-02-28T23:00:00-05:00"}


@pytest.mark.parametrize("order", ["acres_sum desc", "-acres_sum"])
def test_order_offset_and_limit_apply_to_the_groups(server: RowServer, order: str) -> None:
    query = Query(aggregation={"out_statistics": [SUM_OF_ACRES], "group_by": "zone"})
    result = _source(server).query(query, order_by=order, offset=1, limit=2)
    assert [row["zone"] for row in result.aggregate_rows] == ["R1", "R2"]
    assert result.exceeded_transfer_limit
    assert _source(server).query(query, limit=0).aggregate_rows == ()


def test_no_matching_row(server: RowServer) -> None:
    server.rows = []
    definitions = [_statistic("count", "acres"), SUM_OF_ACRES]
    source = _source(server)
    whole = source.query(Query(aggregation={"out_statistics": definitions}))
    assert whole.aggregate_rows == ({"acres_count": 0, "acres_sum": None},)
    grouped = Query(aggregation={"out_statistics": definitions, "group_by": "zone"}, order_by="zone")
    assert source.query(grouped).aggregate_rows == ()


@pytest.mark.parametrize(
    ("query", "message"),
    [
        (Query(aggregation={"out_statistics": [_statistic("sum", "zone")]}), "needs numbers"),
        (Query(aggregation={"out_statistics": [_statistic("sum", "acers")]}), "acers"),
        (Query(aggregation={"out_statistics": [SUM_OF_ACRES], "group_by": "zone"}, order_by="owner"), "owner"),
        (Query(aggregation={"out_statistics": [SUM_OF_ACRES]}, extra_params={"limit": 3}), "leave out limit"),
    ],
)
def test_statistics_that_cannot_be_computed_are_refused(server: RowServer, query: Query, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        _source(server).query(query)


def test_a_stream_refuses_statistics(server: RowServer) -> None:
    query = Query(aggregation={"out_statistics": [SUM_OF_ACRES]})
    with pytest.raises(HonuaCapabilityNotSupportedError):
        list(_source(server).stream(query))
    assert server.requests == []


def test_an_interrupted_read_gives_no_statistics(server: RowServer) -> None:
    def fail_on_the_second_page(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400) if server.requests else server(request)

    client = HonuaClient("http://example.test", transport=httpx.MockTransport(fail_on_the_second_page))
    locator = SourceLocator(collection_id="parcels", layer_id=7)
    source = client.source(SourceDescriptor(id="parcels", protocol=server.protocol, locator=locator))
    with pytest.raises(Exception, match="400"):
        source.query(Query(aggregation={"out_statistics": [SUM_OF_ACRES]}))


def test_rows_are_not_grouped_by_an_object(server: RowServer) -> None:
    server.rows = [{"zone": {"code": "R1"}, "acres": 1}]
    with pytest.raises(ValueError, match="cannot be grouped by 'zone'"):
        _source(server).query(Query(aggregation={"out_statistics": [SUM_OF_ACRES], "group_by": "zone"}))
