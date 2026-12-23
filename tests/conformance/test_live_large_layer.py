"""Check that the installed wheel reads every row of a layer that spans many server pages."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from typing import Any

import pytest

import honua_sdk
from honua_sdk import AsyncHonuaClient, HonuaClient
from scripts._conformance import ConformanceTarget

pytestmark = [
    pytest.mark.integration,
    pytest.mark.conformance,
    pytest.mark.skipif(
        not hasattr(honua_sdk, "HonuaIncompleteResultError"),
        reason="the installed release reads only the first page of a columnar query",
    ),
]

ROW_COUNT = 12_000
SERVICE_ID = "large_layer"


def _frame_ids(frame: Any) -> list[int]:
    return [int(value) for value in frame["objectid"]]


READERS: dict[str, tuple[str, dict[str, str], Callable[[Any], list[int]]]] = {
    "features": ("query_all", {}, lambda features: [int(feature.id) for feature in features]),
    "arrow": ("to_arrow", {}, lambda table: table["objectid"].to_pylist()),
    "polars": ("to_polars", {}, lambda frame: frame["objectid"].to_list()),
    "duckdb": ("to_duckdb", {}, lambda relation: [row[0] for row in relation.project("objectid").fetchall()]),
    "geodataframe-auto": ("to_geodataframe", {"format": "auto"}, _frame_ids),
    "geodataframe-arrow": ("to_geodataframe", {"format": "arrow"}, _frame_ids),
    "geodataframe-parquet": ("to_geodataframe", {"format": "parquet"}, _frame_ids),
}
REQUIRED_MODULES = {"arrow": "pyarrow", "polars": "polars", "duckdb": "duckdb", "features": "httpx"}


@pytest.mark.parametrize("reader", READERS)
def test_reader_returns_every_row(
    reader: str, conformance_client: HonuaClient, conformance_target: ConformanceTarget
) -> None:
    pytest.importorskip(REQUIRED_MODULES.get(reader, "geopandas"))
    method, options, ids_of = READERS[reader]

    async def read_async() -> list[int]:
        target = conformance_target
        async with AsyncHonuaClient(target.base_url, api_key=target.api_key) as client:
            return ids_of(await getattr(client.layer(SERVICE_ID, 0), method)(**options))

    ids = ids_of(getattr(conformance_client.layer(SERVICE_ID, 0), method)(**options))
    async_ids = asyncio.run(read_async())
    assert (len(set(ids)), len(set(async_ids))) == (ROW_COUNT, ROW_COUNT)
    assert len(ids) == len(async_ids) == ROW_COUNT


def test_statistics_over_arrow_return_every_group(
    conformance_client: HonuaClient, conformance_target: ConformanceTarget
) -> None:
    pytest.importorskip("pyarrow")
    count = {"statisticType": "count", "onStatisticField": "objectid", "outStatisticFieldName": "rows"}
    options = {"extra_params": {"outStatistics": json.dumps([count]), "groupByFieldsForStatistics": "objectid"}}

    async def read_async() -> Any:
        target = conformance_target
        async with AsyncHonuaClient(target.base_url, api_key=target.api_key) as client:
            return await client.layer(SERVICE_ID, 0).to_arrow(**options)

    for table in (conformance_client.layer(SERVICE_ID, 0).to_arrow(**options), asyncio.run(read_async())):
        assert (table.num_rows, len(set(table["objectid"].to_pylist()))) == (ROW_COUNT, ROW_COUNT)
        assert set(table["rows"].to_pylist()) == {1}


@pytest.mark.parametrize("limit", [None, 5000])
def test_native_query_returns_every_row(
    limit: int | None, conformance_client: HonuaClient, conformance_target: ConformanceTarget
) -> None:
    target = conformance_target
    if not target.grpc_target:
        pytest.skip("Set HONUA_GRPC_TARGET to exercise the native listener")
    options: dict[str, Any] = {"protocol": "grpc", "grpc_target": target.grpc_target}

    async def read_async() -> Any:
        async with AsyncHonuaClient(target.base_url, api_key=target.api_key) as client:
            return await client.layer(SERVICE_ID, 0, **options).query(limit=limit)

    for result in (conformance_client.layer(SERVICE_ID, 0, **options).query(limit=limit), asyncio.run(read_async())):
        assert len({feature.id for feature in result.features}) == len(result.features) == (limit or ROW_COUNT)
        assert result.exceeded_transfer_limit is (limit is not None)
