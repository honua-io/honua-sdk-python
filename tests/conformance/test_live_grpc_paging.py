"""Check the installed wheel's native paging against the same server's REST layer."""

from __future__ import annotations

import asyncio

import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient
from scripts._conformance import ConformanceTarget

pytestmark = [pytest.mark.integration, pytest.mark.conformance]

# The public 0.6.0 producer predates the distinction between a page size and a
# total limit. Keep bounded reads mandatory even on that exact published wheel.
_LEGACY_PRODUCER = "07281439fe15883700d6906658bb6215d206d43d"


@pytest.mark.parametrize("window", [(0, None), (1, 5), (0, 0), (3, 2), (-2, 5)])
def test_grpc_query_and_stream_windows(
    conformance_client: HonuaClient, conformance_target: ConformanceTarget, window: tuple[int, int | None]
) -> None:
    target = conformance_target
    if not target.grpc_target:
        pytest.skip("Set HONUA_GRPC_TARGET to exercise the native listener")
    offset, limit = window
    if target.sdk_wheel_source == "pypi" and target.sdk_source_sha == _LEGACY_PRODUCER and limit in (None, 0):
        pytest.skip("honua-sdk 0.6.0 lacks unbounded and zero-limit native paging (#527)")
    rest = conformance_client.layer(target.service_id, target.layer_id)
    expected = [feature.id for feature in rest.query_all(order_by="objectid ASC")]
    assert len(expected) >= 6, "The paging fixture must cover a five-row window after the first row"
    if offset < 0:
        offset += len(expected)
    rows = expected[offset:][:limit]
    source = conformance_client.layer(
        target.service_id, target.layer_id, protocol="grpc", grpc_target=target.grpc_target
    )
    result = source.query_all(offset=offset, limit=limit, page_size=2, order_by="objectid ASC")
    stream = source.stream(offset=offset, limit=limit, page_size=2, order_by="objectid ASC")
    assert [feature.id for feature in result] == rows
    assert [feature.id for feature in stream] == rows

    async def check_async() -> None:
        async with AsyncHonuaClient(target.base_url, api_key=target.api_key) as client:
            source = client.layer(target.service_id, target.layer_id, protocol="grpc", grpc_target=target.grpc_target)
            result = await source.query_all(offset=offset, limit=limit, page_size=2, order_by="objectid ASC")
            stream = source.stream(offset=offset, limit=limit, page_size=2, order_by="objectid ASC")
            assert [feature.id for feature in result] == rows
            assert [feature.id async for feature in stream] == rows

    asyncio.run(check_async())
