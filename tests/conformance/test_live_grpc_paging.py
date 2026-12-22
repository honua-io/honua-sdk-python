"""Check the installed wheel's native paging against the same server's REST layer."""

from __future__ import annotations

import asyncio

import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient
from scripts._conformance import ConformanceTarget

pytestmark = [pytest.mark.integration, pytest.mark.conformance]


def test_grpc_query_and_stream_windows(conformance_client: HonuaClient, conformance_target: ConformanceTarget) -> None:
    target = conformance_target
    if not target.grpc_target:
        pytest.skip("Set HONUA_GRPC_TARGET to exercise the native listener")
    rest = conformance_client.layer(target.service_id, target.layer_id)
    expected = [feature.id for feature in rest.query_all(order_by="objectid ASC")]
    assert len(expected) >= 6, "The paging fixture must cover a five-row window after the first row"
    windows = [(0, None), (1, 5), (0, 0), (3, 2), (len(expected) - 2, 5)]
    source = conformance_client.layer(target.service_id, target.layer_id, protocol="grpc", grpc_target=target.grpc_target)
    for offset, limit in windows:
        rows = expected[offset:][:limit]
        result = source.query_all(offset=offset, limit=limit, page_size=2, order_by="objectid ASC")
        stream = source.stream(offset=offset, limit=limit, page_size=2, order_by="objectid ASC")
        assert [feature.id for feature in result] == rows
        assert [feature.id for feature in stream] == rows

    async def check_async() -> None:
        async with AsyncHonuaClient(target.base_url, api_key=target.api_key) as client:
            source = client.layer(target.service_id, target.layer_id, protocol="grpc", grpc_target=target.grpc_target)
            for offset, limit in windows:
                rows = expected[offset:][:limit]
                result = await source.query_all(offset=offset, limit=limit, page_size=2, order_by="objectid ASC")
                stream = source.stream(offset=offset, limit=limit, page_size=2, order_by="objectid ASC")
                assert [feature.id for feature in result] == rows
                assert [feature.id async for feature in stream] == rows

    asyncio.run(check_async())
