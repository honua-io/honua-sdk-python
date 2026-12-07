"""Count envelopes in the cookbook retain the server's count."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from examples.spatial_query_cookbook import CookbookConfig, run_spatial_query_cookbook
from honua_sdk import AsyncHonuaClient


@pytest.mark.parametrize("count", [0, 137])
def test_count_recipe_reports_total_without_features(count: int) -> None:
    count_requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("returnCountOnly") == "true":
            count_requests.append(request)
            return httpx.Response(200, json={"count": count})
        if request.url.path.endswith("/query"):
            return httpx.Response(200, json={"features": []})
        if request.url.path.endswith("/items"):
            return httpx.Response(200, json={"type": "FeatureCollection", "features": []})
        if request.url.path.startswith("/odata/"):
            return httpx.Response(200, json={"value": []})
        return httpx.Response(200, content=b"artifact")

    async def run() -> None:
        async with AsyncHonuaClient("https://honua.example", transport=httpx.MockTransport(respond)) as client:
            results = await run_spatial_query_cookbook(client, CookbookConfig(where="inspection_note IS NULL"))
        summary = next(result for result in results if result.name == "feature-server-filter-summary")
        assert summary.response_shape == "count"
        assert summary.row_count == count

    asyncio.run(run())
    assert len(count_requests) == 1
    assert count_requests[0].url.params["where"] == "inspection_note IS NULL"
