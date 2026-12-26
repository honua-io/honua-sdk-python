"""End-to-end discovery, analytics, capability gating, and response-sizing tests for agent tools."""

from __future__ import annotations

from typing import Any

import httpx

from honua_sdk import HonuaClient
from honua_sdk.agent_tools import HonuaAgentToolkit
from honua_sdk.models import DataPlaneCapabilities

BASE_URL = "https://gis.example.com"


def _make_parcels(count: int) -> list[dict[str, Any]]:
    return [
        {
            "attributes": {
                "OBJECTID": idx,
                "zone": "R1" if idx % 2 == 0 else "C1",
                "acres": float(idx),
                "note": "parcel description " * 4,
            },
            "geometry": {"rings": [[[idx, 0], [idx, 1], [idx + 1, 1], [idx, 0]]]},
        }
        for idx in range(1, count + 1)
    ]


def _make_processes(count: int) -> dict[str, Any]:
    return {
        "processes": [
            {
                "id": f"analytics.tool-{idx}",
                "title": f"Tool {idx}",
                "description": f"First line purpose for tool {idx}.\n" + ("Detailed docs. " * 40),
                "inputs": {"layer": {"schema": {"type": "string", "description": "x" * 200}}},
                "outputs": {"result": {"schema": {"type": "object", "description": "y" * 200}}},
            }
            for idx in range(count)
        ]
    }


def _parcel_server(requests: list[httpx.Request]) -> httpx.MockTransport:
    parcels = _make_parcels(120)
    processes = _make_processes(60)

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        path = request.url.path
        params = request.url.params
        if path == "/rest/services/parcels/FeatureServer":
            return httpx.Response(
                200,
                json={
                    "layers": [{"id": 0, "name": "Parcels", "geometryType": "esriGeometryPolygon"}],
                    "tables": [{"id": 1, "name": "Owners"}],
                },
            )
        if path == "/rest/services/parcels/FeatureServer/0":
            return httpx.Response(
                200,
                json={
                    "id": 0,
                    "name": "Parcels",
                    "geometryType": "esriGeometryPolygon",
                    "objectIdField": "OBJECTID",
                    "extent": {"xmin": -122.5, "ymin": 37.7, "xmax": -122.3, "ymax": 37.8},
                    "spatialReference": {"wkid": 4326},
                    "fields": [{"name": "OBJECTID", "type": "esriFieldTypeOID"}],
                },
            )
        if path == "/rest/services/parcels/FeatureServer/0/query":
            if params.get("returnCountOnly") == "true":
                return httpx.Response(200, json={"count": 42})
            if params.get("outStatistics"):
                return httpx.Response(
                    200,
                    json={
                        "features": [
                            {"attributes": {"zone": "R1", "total_acres": 180.0}},
                            {"attributes": {"zone": "C1", "total_acres": 95.5}},
                        ]
                    },
                )
            offset = int(params.get("resultOffset", "0"))
            count = int(params.get("resultRecordCount", "100"))
            page = parcels[offset : offset + count]
            if params.get("returnGeometry") == "false":
                page = [{"attributes": item["attributes"]} for item in page]
            return httpx.Response(200, json={"features": page})
        if path == "/ogc/processes/processes":
            return httpx.Response(200, json=processes)
        if path == "/ogc/processes/processes/analytics.tool-0":
            return httpx.Response(200, json=processes["processes"][0])
        return httpx.Response(404)

    return httpx.MockTransport(handler)


def test_agent_finishes_discovery_count_stats_and_describe_workflow() -> None:
    requests: list[httpx.Request] = []
    with HonuaClient(BASE_URL, transport=_parcel_server(requests)) as client:
        toolkit = HonuaAgentToolkit(client)

        layers = toolkit.invoke("honua_list_layers", {"service_id": "parcels"})
        assert layers.ok is True
        assert layers.data["layers"] == [
            {"id": 0, "name": "Parcels", "geometry_type": "esriGeometryPolygon"}
        ]
        assert layers.data["tables"] == [{"id": 1, "name": "Owners"}]

        count = toolkit.invoke(
            "honua_layer_count",
            {"service_id": "parcels", "layer_id": 0, "bbox": [-122.5, 37.7, -122.3, 37.8]},
        )
        assert count.ok is True
        assert count.data["count"] == 42
        count_req = next(req for req in requests if req.url.params.get("returnCountOnly") == "true")
        assert (
            count_req.url.params["geometry"]
            == '{"xmin":-122.5,"ymin":37.7,"xmax":-122.3,"ymax":37.8,"spatialReference":{"wkid":4326}}'
        )

        extent = toolkit.invoke("honua_layer_extent", {"service_id": "parcels", "layer_id": 0})
        assert extent.ok is True
        assert extent.data["srid"] == 4326
        assert extent.data["extent"]["xmin"] == -122.5

        stats = toolkit.invoke(
            "honua_layer_statistics",
            {
                "service_id": "parcels",
                "layer_id": 0,
                "stats": [{"field": "acres", "statistic_type": "sum", "out_field": "total_acres"}],
                "group_by": ["zone"],
            },
        )
        assert stats.ok is True
        assert stats.data["rows"] == [
            {"zone": "R1", "total_acres": 180.0},
            {"zone": "C1", "total_acres": 95.5},
        ]

        described = toolkit.invoke("honua_gp_describe_process", {"process_id": "analytics.tool-0"})
        assert described.ok is True
        assert described.data["id"] == "analytics.tool-0"
        assert "inputs" in described.data


def test_default_query_and_process_list_fit_under_20kb_and_page_cleanly() -> None:
    requests: list[httpx.Request] = []
    with HonuaClient(BASE_URL, transport=_parcel_server(requests)) as client:
        toolkit = HonuaAgentToolkit(client)

        proc_list = toolkit.invoke("honua_gp_list_processes")
        assert proc_list.ok is True
        assert len(proc_list.to_json().encode("utf-8")) < 20_480
        assert proc_list.data["count"] == 60
        assert "inputs" not in proc_list.data["processes"][0]
        assert proc_list.data["processes"][0]["summary"] == "First line purpose for tool 0."

        seen_ids: list[int] = []
        offset = 0
        first_page_bytes = 0
        for page_num in range(5):
            page = toolkit.invoke(
                "honua_query_features",
                {"service_id": "parcels", "layer_id": 0, "offset": offset, "order_by": ["OBJECTID ASC"]},
            )
            assert page.ok is True
            if page_num == 0:
                first_page_bytes = len(page.to_json().encode("utf-8"))
                assert "geometry" not in page.data["features"][0]
                assert page.data["returned_count"] == 50
            seen_ids.extend(feat["attributes"]["OBJECTID"] for feat in page.data["features"])
            next_offset = page.data["next_offset"]
            if next_offset is None:
                break
            offset = next_offset

        assert first_page_bytes < 20_480
        assert seen_ids == list(range(1, 121))


def test_new_tools_hidden_when_server_disables_capability() -> None:
    with HonuaClient(BASE_URL, transport=httpx.MockTransport(lambda _req: httpx.Response(404))) as client:
        client._discovered_capabilities = DataPlaneCapabilities(
            features={"query.features": False, "process.ogc-api-processes": False}
        )
        names = {spec.name for spec in HonuaAgentToolkit(client).list_tools()}
        for hidden in (
            "honua_list_layers",
            "honua_layer_count",
            "honua_layer_extent",
            "honua_layer_statistics",
            "honua_gp_describe_process",
        ):
            assert hidden not in names
