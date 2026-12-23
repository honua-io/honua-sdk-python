"""Scenario R16: many reads at once on one shared client, half of them cancelled."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Any

import httpx

from honua_sdk import AsyncHonuaClient

from .environment import ScenarioRun, id_hash
from .sources import GRPC, id_field, open_layer, row_ids

async def _connections_in_use(run: ScenarioRun, transport: httpx.AsyncHTTPTransport) -> int:
    """Busy connections of the HTTP pool. gRPC calls share one channel, so there each call still open counts."""
    await asyncio.sleep(1)
    if run.transport == GRPC:
        return len(asyncio.all_tasks()) - 1
    return sum(not (connection.is_idle() or connection.is_closed()) for connection in transport._pool.connections)


async def _read_windows(client: AsyncHonuaClient, run: ScenarioRun, windows: Mapping[str, Any]) -> list[Any]:
    source = open_layer(client, run, run.environment.layer_id("points_50k"))
    size = windows["windowSize"]
    reads = [
        asyncio.create_task(source.query(offset=size * number, limit=size, order_by=id_field(run.transport)))
        for number in range(windows["windowCount"])
    ]
    await asyncio.sleep(0)
    for cancelled in reads[1::2]:
        cancelled.cancel()
    return await asyncio.gather(*reads, return_exceptions=True)


async def _share_one_client(run: ScenarioRun) -> None:
    transport = httpx.AsyncHTTPTransport()
    async with AsyncHonuaClient(run.environment.values["proxyUrl"], transport=transport) as client:
        results = await _read_windows(client, run, run.answer("queries.windows64"))
        run.observations["connectionsInUse"] = await _connections_in_use(run, transport)
    if not all(isinstance(result, asyncio.CancelledError) for result in results[1::2]):
        raise RuntimeError("a cancelled read did not end as cancelled")
    for failure in (result for result in results[::2] if isinstance(result, BaseException)):
        raise failure
    run.observations["evenWindowsIdsSha256"] = [id_hash(row_ids(result.features)) for result in results[::2]]


def shared_client_under_load(run: ScenarioRun) -> None:
    asyncio.run(_share_one_client(run))
