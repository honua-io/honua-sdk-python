"""Contract tests for Stage 3 Batch 1 (PY-136, PY-137)."""

from __future__ import annotations

import json
import sys
import types
from datetime import datetime, timezone
from urllib.parse import parse_qs

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk.filters import (
    between,
    eq,
    gt,
    intersects_bbox,
    intersects_wkt,
    is_in,
    is_null,
    like,
    ne,
    not_null,
    to_cql2_text,
    to_geoservices_sql,
    to_grpc_filter,
    to_odata_filter,
)
from honua_sdk.protocols.routing import (
    DemandPoint,
    HonuaRoutingError,
    LocationAllocationOptions,
    RouteStop,
)
from honua_sdk.protocols.stac import to_pystac_item, to_pystac_items


def test_location_allocation_sync_wire_contract_and_validation() -> None:
    captured: list[dict[str, list[str]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/NAServer/LocationAllocation/solveLocationAllocation")
        captured.append(parse_qs(request.content.decode("utf-8")))
        return httpx.Response(
            200,
            json={
                "facilities": {
                    "features": [{"attributes": {"FacilityID": 2, "FacilityType": 3, "DemandWeight": 15.0}}]
                },
                "demandPoints": {
                    "features": [
                        {"attributes": {"DemandOID": 1, "FacilityID": 2, "Weight": 10.0, "AllocatedTime": 4.2}},
                        {"attributes": {"DemandOID": 2, "FacilityID": 2, "Weight": 5.0, "AllocatedTime": 7.5}},
                    ]
                },
            },
        )

    facilities = [RouteStop(-156.5, 20.8, "A"), RouteStop(-156.4, 20.9, "B")]
    demand = [DemandPoint(-156.42, 20.88, weight=10.0), DemandPoint(-156.41, 20.89, weight=5.0)]
    opts = LocationAllocationOptions(problem_type="maximize_coverage", facilities_to_find=1, cutoff=15.0)

    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(handler)) as client:
        routing = client.routing("Maui")
        result = routing.location_allocation(facilities, demand, opts)
        assert len(result.facilities) == 1
        assert result.facilities[0].facility_id == 2
        assert result.facilities[0].demand_weight == 15.0
        assert [d.allocated_time for d in result.demand_points] == [4.2, 7.5]

        form = captured[0]
        assert form["problemType"] == ["esriMFPMaximizeCoverage"]
        assert form["numberFacilitiesToFind"] == ["1"]
        assert form["impedanceCutoff"] == ["15.0"]
        parsed_demand = json.loads(form["demandPoints"][0])
        assert parsed_demand["features"][0]["attributes"]["Weight"] == 10.0

        with pytest.raises(HonuaRoutingError, match="requires a positive finite cutoff"):
            routing.location_allocation(
                facilities,
                demand,
                LocationAllocationOptions(problem_type="minimize_facilities"),
            )
        with pytest.raises(HonuaRoutingError, match="weight must be a positive finite number"):
            routing.location_allocation(facilities, [DemandPoint(0.0, 0.0, weight=-1.0)])


@pytest.mark.anyio
async def test_location_allocation_async() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"facilities": {"features": []}, "demandPoints": {"features": []}},
        )

    async with AsyncHonuaClient("https://demo.honua.io", transport=httpx.MockTransport(handler)) as client:
        res = await client.routing("Maui").location_allocation([(0.0, 0.0)], [(1.0, 1.0)])
        assert res.facilities == ()
        assert res.demand_points == ()


def test_stac_to_pystac_item_conversion_and_missing_extra(monkeypatch: pytest.MonkeyPatch) -> None:
    item_dict: dict[str, object] = {
        "id": "item-1",
        "type": "Feature",
        "geometry": None,
        "properties": {},
        "assets": {},
        "links": [],
    }
    fake_item_cls = types.SimpleNamespace(from_dict=lambda d: ("pystac-item", d["id"]))
    fake_pystac = types.SimpleNamespace(Item=fake_item_cls)
    monkeypatch.setitem(sys.modules, "pystac", fake_pystac)

    assert to_pystac_item(item_dict) == ("pystac-item", "item-1")
    assert to_pystac_items({"features": [item_dict]}) == [("pystac-item", "item-1")]

    monkeypatch.setitem(sys.modules, "pystac", None)
    with pytest.raises(ImportError, match="pip install pystac"):
        to_pystac_item(item_dict)


def test_cross_protocol_filter_expressions() -> None:
    dt = datetime(2026, 1, 15, 12, 30, tzinfo=timezone.utc)
    expr = (
        eq("name", "O'ahu")
        & gt("updated", dt)
        & is_in("zone", ("R1", "R2"))
        & ne("status", "closed")
        & not_null("owner")
        & ~is_null("parcel_id")
        & between("acres", 1, 10)
        & like("code", "TMK%")
    )
    sql = to_geoservices_sql(expr)
    cql = to_cql2_text(expr)
    odata = to_odata_filter(expr)
    assert "name = 'O''ahu'" in sql and "TIMESTAMP '2026-01-15T12:30:00Z'" in sql
    assert "name = 'O''ahu'" in cql and "TIMESTAMP('2026-01-15T12:30:00Z')" in cql
    assert "name eq 'O''ahu'" in odata and "2026-01-15T12:30:00Z" in odata
    assert "startswith(code, 'TMK')" in odata

    spatial = eq("name", "Maui") & intersects_bbox((-156.7, 20.5, -155.9, 21.1))
    assert "S_INTERSECTS(geom, POLYGON(" in to_cql2_text(spatial)
    assert "geo.intersects(geom, geography'SRID=4326;POLYGON(" in to_odata_filter(spatial)
    where_sql, wkt = to_grpc_filter(spatial)
    assert where_sql == "name = 'Maui'"
    assert wkt is not None and wkt.startswith("POLYGON(")

    with pytest.raises(ValueError, match="cannot express spatial predicates"):
        to_geoservices_sql(spatial)
    with pytest.raises(ValueError, match="Invalid filter field identifier"):
        eq("bad;drop table", "x")
    with pytest.raises(ValueError, match="arbitrary LIKE pattern"):
        to_odata_filter(like("code", "A_B%C"))
    with pytest.raises(ValueError, match="Invalid or unsafe WKT"):
        to_cql2_text(intersects_wkt("POINT(0 0)) OR 1=1 --"))
    with pytest.raises(ValueError, match="Invalid or unsafe WKT"):
        to_odata_filter(intersects_wkt("POINT(0 0)' or 1 eq 1 or ''='"))
    with pytest.raises(ValueError, match="Invalid or unsafe WKT"):
        intersects_wkt("POINT(0 0))")
    assert to_cql2_text(eq("d", dt.date())) == "d = DATE('2026-01-15')"
