"""Contract tests for Stage 2 Batch 6 (PY-058 and EDR/SensorThings client factories)."""

from __future__ import annotations

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk.protocols._typed_responses import FeatureServerMetadata
from honua_sdk.protocols.edr import AsyncEdrClient, EdrClient
from honua_sdk.protocols.sensorthings import AsyncSensorThingsClient, SensorThingsClient


def test_sync_client_edr_sensorthings_and_services() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/rest/services":
            return httpx.Response(200, json={"services": [{"name": "parcels", "type": "FeatureServer"}]})
        if request.url.path == "/edr/collections":
            return httpx.Response(200, json={"collections": []})
        if request.url.path == "/sta/v1.1/Things":
            return httpx.Response(200, json={"value": []})
        return httpx.Response(404)

    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(handler)) as client:
        assert isinstance(client.edr(), EdrClient)
        assert isinstance(client.sensorthings(), SensorThingsClient)
        assert client.edr().collections() == {"collections": []}
        assert client.sensorthings().things() == {"value": []}
        services = client.services()
        assert len(services) == 1
        assert services[0].name == "parcels"
        assert services[0].type == "FeatureServer"


@pytest.mark.anyio
async def test_async_client_edr_sensorthings_and_services() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/rest/services":
            return httpx.Response(200, json={"services": [{"name": "roads", "type": "FeatureServer"}]})
        return httpx.Response(200, json={"value": []})

    async with AsyncHonuaClient("https://demo.honua.io", transport=httpx.MockTransport(handler)) as client:
        assert isinstance(client.edr(), AsyncEdrClient)
        assert isinstance(client.sensorthings(), AsyncSensorThingsClient)
        services = await client.services()
        assert [svc.name for svc in services] == ["roads"]


def test_feature_server_metadata_require_layer() -> None:
    single = FeatureServerMetadata.from_dict({"layers": [{"id": 0, "name": "Parcels"}]})
    assert single.require_layer().name == "Parcels"

    empty = FeatureServerMetadata.from_dict({"layers": []})
    with pytest.raises(ValueError, match="no layers"):
        empty.require_layer()

    multi = FeatureServerMetadata.from_dict(
        {
            "layers": [
                {"id": 0, "name": "Parcels", "geometryType": "esriGeometryPolygon"},
                {"id": 1, "name": "Roads", "geometryType": "esriGeometryPolyline"},
            ]
        }
    )
    assert multi.require_layer(1).name == "Roads"
    assert multi.require_layer("parcels").id == 0
    with pytest.raises(ValueError, match="0: Parcels, 1: Roads"):
        multi.require_layer()
    with pytest.raises(ValueError, match="Unknown layer 'nope'.*0: Parcels, 1: Roads"):
        multi.require_layer("nope")
