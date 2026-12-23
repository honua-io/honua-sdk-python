"""How the live suites open one layer over each protocol, with both clients, and what the server itself says about it."""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator, Callable, Iterator, Mapping
from dataclasses import dataclass
from typing import Any

import httpx

from honua_sdk import AsyncHonuaClient, HonuaClient, SourceDescriptor
from honua_sdk.models import SourceLocator
from scripts._conformance import ConformanceTarget

GEOSERVICES = "geoservices-rest"
OGC = "ogc-features"
ODATA = "odata"
GRPC = "grpc"
PROTOCOLS = (GEOSERVICES, OGC, ODATA, GRPC)


@dataclass(frozen=True, slots=True)
class LiveLayer:
    """A published layer: its place in a service and the number that OGC API Features and OData know it by."""

    service_id: str
    index: int
    number: int


LARGE_LAYER = LiveLayer("large_layer", 0, 12_000)
SCRATCH_LAYER = LiveLayer("test_service", 0, 0)
ATTACHMENT_LAYER = LiveLayer("cert_relations", 20, 20)


def client_options(target: ConformanceTarget) -> dict[str, Any]:
    return {"api_key": target.api_key, "grpc_target": target.grpc_target}


def open_layer(client: Any, protocol: str, layer: LiveLayer = LARGE_LAYER) -> Any:
    if protocol == OGC:
        return client.collection(str(layer.number))
    if protocol == ODATA:
        locator = SourceLocator(layer_id=layer.number)
        return client.source(SourceDescriptor(id=str(layer.number), protocol=ODATA, locator=locator))
    if protocol == GRPC:
        return client.layer(layer.service_id, layer.index, protocol=GRPC)
    return client.layer(layer.service_id, layer.index)


def with_both_clients(
    target: ConformanceTarget, call: Callable[[Any], Any], **extra_options: Any
) -> tuple[Any, Any]:
    """Return what *call* gets from the synchronous client and from the asynchronous one."""
    options = {**client_options(target), **extra_options}

    async def call_async() -> Any:
        async with AsyncHonuaClient(target.base_url, **options) as client:
            answer = call(client)
            return [row async for row in answer] if isinstance(answer, AsyncIterator) else await answer

    with HonuaClient(target.base_url, **options) as client:
        answer = call(client)
        answer = list(answer) if isinstance(answer, Iterator) else answer
    return answer, asyncio.run(call_async())


def ask_server(target: ConformanceTarget, layer: LiveLayer, params: Mapping[str, Any]) -> dict[str, Any]:
    """Query the layer without the SDK."""
    response = httpx.get(
        f"{target.base_url.rstrip('/')}/rest/services/{layer.service_id}/FeatureServer/{layer.index}/query",
        params={"f": "json", "where": "1=1", **params},
        headers={"X-API-Key": target.api_key or ""},
        timeout=60.0,
    )
    response.raise_for_status()
    payload: dict[str, Any] = response.json()
    assert "error" not in payload, payload
    return payload


def server_count(target: ConformanceTarget, layer: LiveLayer = LARGE_LAYER, where: str = "1=1") -> int:
    return int(ask_server(target, layer, {"returnCountOnly": "true", "where": where})["count"])
