"""A filter that does not fit an address raises an error that says what to do instead."""

from __future__ import annotations

import inspect
from typing import Any

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient, Query, SourceDescriptor, SourceLocator
from honua_sdk.errors import HonuaError, HonuaHttpError, HonuaTransportError

pytestmark = pytest.mark.anyio
_ROADS = SourceDescriptor(id="roads", protocol="ogc-features", locator=SourceLocator(collection_id="roads"))


def _server(request: httpx.Request) -> httpx.Response:
    if len(request.url.query) > 8_000:
        return httpx.Response(414)
    return httpx.Response(200, json={"type": "FeatureCollection", "features": []})


@pytest.mark.parametrize("client_type", [HonuaClient, AsyncHonuaClient])
@pytest.mark.parametrize(("names", "error_type"), [(2_000, HonuaHttpError), (20_000, HonuaTransportError)])
async def test_a_filter_that_is_too_long_names_the_remedy(
    client_type: Any, names: int, error_type: type[HonuaError]
) -> None:
    condition = f"name IN ({', '.join(repr(str(name)) for name in range(names))})"
    client = client_type("https://data.example.test", transport=httpx.MockTransport(_server))

    with pytest.raises(error_type, match="shorter filter.*split it into several reads.*GeoServices REST, gRPC or OData"):
        outcome = client.source(_ROADS).query(Query(cql_filter=condition))
        if inspect.isawaitable(outcome):
            await outcome
