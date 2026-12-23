"""A server answers a columnar statistics query in JSON; the clients still return a typed table."""

from __future__ import annotations

import datetime
import itertools
from typing import Any

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient, HonuaError, Query
from honua_sdk.arrow import decode_parquet

pa = pytest.importorskip("pyarrow")
pytestmark = pytest.mark.anyio

STATISTICS = {"outStatistics": "[]", "groupByFieldsForStatistics": "zone"}
FIELDS = [
    {"name": "zone", "type": "esriFieldTypeString"},
    {"name": "parcels", "type": "esriFieldTypeInteger"},
    {"name": "area", "type": "esriFieldTypeDouble"},
    {"name": "latest", "type": "esriFieldTypeDate"},
    {"name": "active", "type": "esriFieldTypeSmallInteger"},
]
GROUPS = [
    {"zone": "A", "parcels": 2**53 + 1, "area": 12, "latest": 1_767_225_600_000, "active": "true"},
    {"zone": "B", "parcels": 3, "area": None, "latest": None, "active": "false"},
    {"zone": None, "parcels": 1, "area": 0.5, "latest": 1_767_225_600_001, "active": "true"},
]


def _answer(groups: list[dict[str, Any]], *, fields: list[dict[str, str]] | None = None) -> httpx.MockTransport:
    def handle(request: httpx.Request) -> httpx.Response:
        start = int(request.url.params.get("resultOffset", 0))
        page = groups[start : start + 2]
        payload: dict[str, Any] = {"features": [{"attributes": group} for group in page]}
        return httpx.Response(200, json=payload if fields is None else {**payload, "fields": fields})

    return httpx.MockTransport(handle)


async def _read_both(transport: httpx.MockTransport, method: str) -> list[Any]:
    arguments: dict[str, Any] = {"extra_params": STATISTICS}
    with HonuaClient("https://example.test", transport=transport) as client:
        table = getattr(client, method)("parcels", 0, **arguments)
    async with AsyncHonuaClient("https://example.test", transport=transport) as client:
        return [table, await getattr(client, method)("parcels", 0, **arguments)]


@pytest.mark.parametrize("method", ["query_arrow", "query_parquet"])
async def test_statistics_answer_becomes_a_typed_table(method: str) -> None:
    for table in await _read_both(_answer(GROUPS, fields=FIELDS), method):
        assert table.schema.types == [
            pa.string(), pa.int64(), pa.float64(), pa.timestamp("us", tz="UTC"), pa.string()
        ]
        new_year = datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC)
        assert table.to_pylist() == [
            {"zone": "A", "parcels": 2**53 + 1, "area": 12.0, "latest": new_year, "active": "true"},
            {"zone": "B", "parcels": 3, "area": None, "latest": None, "active": "false"},
        ]


async def test_statistics_answer_without_rows_keeps_its_columns() -> None:
    for table in await _read_both(_answer([], fields=FIELDS[:2]), "query_arrow"):
        assert (table.num_rows, table.schema.names) == (0, ["zone", "parcels"])
        assert table.schema.types == [pa.string(), pa.int64()]


async def test_statistics_answer_without_field_types_is_inferred() -> None:
    for table in await _read_both(_answer([{"parcels": 3}, {"parcels": 1, "zone": "B"}]), "query_arrow"):
        assert table.to_pylist() == [{"parcels": 3, "zone": None}, {"parcels": 1, "zone": "B"}]


@pytest.mark.parametrize("method", ["query_arrow", "query_parquet"])
async def test_statistics_answer_with_a_null_field_list_is_inferred(method: str) -> None:
    transport = httpx.MockTransport(
        lambda _: httpx.Response(200, json={"fields": None, "features": [{"attributes": {"parcels": 3}}]})
    )
    for table in await _read_both(transport, method):
        assert table.to_pylist() == [{"parcels": 3}]


async def test_statistics_answer_as_parquet_bytes_holds_the_same_table() -> None:
    transport = _answer(GROUPS, fields=FIELDS)
    options: dict[str, Any] = {"extra_params": STATISTICS, "as_table": False}
    with HonuaClient("https://example.test", transport=transport) as client:
        content = client.query_parquet("parcels", 0, **options)
        table = client.query_parquet("parcels", 0, extra_params=STATISTICS)
    async with AsyncHonuaClient("https://example.test", transport=transport) as client:
        async_content = await client.query_parquet("parcels", 0, **options)
    for data in (content, async_content):
        assert data[:4] == b"PAR1"
        assert decode_parquet(data).equals(table)


class _UnorderedGroups:
    """Answers each request with the groups in another sequence unless the request orders them."""

    groups = tuple({"zone": zone, "parcels": 1} for zone in "ABCDE")

    def __init__(self) -> None:
        self._rotation = itertools.count()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        first = 0 if request.url.params.get("orderByFields") else next(self._rotation) % len(self.groups)
        start, count = (int(request.url.params[name]) for name in ("resultOffset", "resultRecordCount"))
        rows = (*self.groups[first:], *self.groups[:first])
        page = [{"attributes": group} for group in rows[start : start + count]]
        return httpx.Response(200, json={"features": page, "exceededTransferLimit": start + count < len(rows)})


async def test_json_pages_hold_every_unordered_statistics_group_once() -> None:
    aggregation = {
        "statistics": [{"statistic_type": "count", "on_statistic_field": "zone", "as": "parcels"}],
        "group_by": ["zone"],
    }
    with HonuaClient("https://example.test", transport=httpx.MockTransport(_UnorderedGroups())) as client:
        source = client.layer("parcels", 0)
        rows = source.query_all(Query(aggregation=aggregation), page_size=2)
    async with AsyncHonuaClient("https://example.test", transport=httpx.MockTransport(_UnorderedGroups())) as client:
        source = client.layer("parcels", 0)
        async_rows = await source.query_all(Query(aggregation=aggregation), page_size=2)
    for features in (rows, async_rows):
        assert [feature.properties["zone"] for feature in features] == list("ABCDE")


async def test_statistics_answer_keeps_a_column_that_its_fields_leave_out() -> None:
    for table in await _read_both(_answer([{"zone": "A", "parcels": 3}], fields=FIELDS[:1]), "query_arrow"):
        assert table.to_pylist() == [{"zone": "A", "parcels": 3}]


@pytest.mark.parametrize("body", ["not json", "[]", "{}"])
async def test_statistics_answer_without_features_raises(body: str) -> None:
    headers = {"content-type": "application/json"}
    transport = httpx.MockTransport(lambda _: httpx.Response(200, text=body, headers=headers))
    with pytest.raises(HonuaError):
        await _read_both(transport, "query_arrow")


def test_a_fraction_on_one_page_widens_the_column_of_every_page() -> None:
    fields = [{"name": "mean", "type": "esriFieldTypeInteger"}]
    groups = [{"mean": 1}, {"mean": 2}, {"mean": 2.5}]
    with HonuaClient("https://example.test", transport=_answer(groups, fields=fields)) as client:
        table = client.layer("parcels", 0).to_arrow(extra_params=STATISTICS)
    assert (table.schema.types, table.to_pylist()) == ([pa.float64()], groups)


@pytest.mark.parametrize("field", [FIELDS[1], FIELDS[3], FIELDS[4]], ids=["integer", "date", "boolean"])
def test_a_page_whose_only_group_is_null_joins_the_other_pages(field: dict[str, str]) -> None:
    name = field["name"]
    groups = [{name: GROUPS[0][name]}, {name: GROUPS[2][name]}, {name: None}]
    with HonuaClient("https://example.test", transport=_answer(groups, fields=[field])) as client:
        table = client.layer("parcels", 0).to_arrow(extra_params=STATISTICS)
    assert (table.num_rows, table[name].null_count) == (3, 1)


@pytest.mark.parametrize("field_type", ["esriFieldTypeInteger", "esriFieldTypeDate"])
async def test_a_fraction_survives_a_field_declared_without_one(field_type: str) -> None:
    fields = [{"name": "mean", "type": field_type}]
    for table in await _read_both(_answer([{"mean": 1.5}, {"mean": 2}], fields=fields), "query_arrow"):
        assert table["mean"].to_pylist() == [1.5, 2.0]


@pytest.mark.parametrize(
    ("groups", "requested", "sent"),
    [
        ("zone, owner", None, "zone,owner"),
        ("zone,owner", "parcels DESC", "parcels DESC,zone,owner"),
        ("zone,owner", "ZONE DESC", "ZONE DESC,owner"),
    ],
)
def test_groups_are_paged_in_an_order_that_leaves_no_ties(groups: str, requested: str | None, sent: str) -> None:
    orders: list[str | None] = []

    def handle(request: httpx.Request) -> httpx.Response:
        orders.append(request.url.params.get("orderByFields"))
        return httpx.Response(200, json={"features": []})

    extra_params = {"outStatistics": "[]", "groupByFieldsForStatistics": groups}
    if requested is not None:
        extra_params["orderByFields"] = requested
    with HonuaClient("https://example.test", transport=httpx.MockTransport(handle)) as client:
        client.layer("parcels", 0).to_arrow(extra_params=extra_params)
    assert orders == [sent]


async def test_source_reads_every_statistics_group_into_one_table() -> None:
    transport = _answer(GROUPS, fields=FIELDS)
    with HonuaClient("https://example.test", transport=transport) as client:
        table = client.layer("parcels", 0).to_arrow(extra_params=STATISTICS)
    async with AsyncHonuaClient("https://example.test", transport=transport) as client:
        async_table = await client.layer("parcels", 0).to_arrow(extra_params=STATISTICS)
    assert table["zone"].to_pylist() == async_table["zone"].to_pylist() == ["A", "B", None]
