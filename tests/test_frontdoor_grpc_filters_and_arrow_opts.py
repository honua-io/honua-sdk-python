"""Regression tests for gRPC spatial-filter/aggregation translation and iter_arrow transport options."""

from __future__ import annotations

import sys
import types
from typing import Any

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient, Query
from honua_sdk.grpc import (
    DistanceUnit,
    Feature as GrpcFeature,
    QueryFeaturesResponse,
    SpatialRelationship,
    StatisticType,
)


class _CapturingGrpcClient:
    def __init__(self, response: QueryFeaturesResponse | None = None) -> None:
        self.requests: list[Any] = []
        self._response = response or QueryFeaturesResponse(features=[], count=0)

    def __enter__(self) -> "_CapturingGrpcClient":
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def query_features(self, req: Any) -> QueryFeaturesResponse:
        self.requests.append(req)
        return self._response


def test_grpc_spatial_filter_preserves_relationship_sr_and_distance(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_grpc = _CapturingGrpcClient()
    monkeypatch.setattr(HonuaClient, "grpc", lambda self, **kw: fake_grpc)

    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"features": []}))) as client:
        src = client.layer("parcels", 0, protocol="grpc")
        src.query(
            spatial_filter={
                "geometry": {"type": "Point", "coordinates": [-156.5, 20.8]},
                "relationship": "within-distance",
                "in_sr": 3857,
                "distance": 250,
                "units": "meters",
                "nearest_count": 5,
                "return_distance": True,
            }
        )
        sf = fake_grpc.requests[0].spatial_filter
        assert sf.spatial_relationship == SpatialRelationship.WITHIN_DISTANCE
        assert sf.spatial_reference.wkid == 3857
        assert sf.distance == 250.0
        assert sf.distance_unit == DistanceUnit.METERS
        assert sf.nearest_count == 5
        assert sf.return_distance is True
        assert sf.geometry == {"x": -156.5, "y": 20.8}

        with pytest.raises(ValueError, match="Unsupported gRPC spatial_filter option"):
            src.query(spatial_filter={"geometry": {"x": 0, "y": 0}, "unknown_flag": 1})
        with pytest.raises(ValueError, match="Unsupported gRPC spatial relationship"):
            src.query(spatial_filter={"geometry": {"x": 0, "y": 0}, "relationship": "relation"})
        with pytest.raises(ValueError, match="requires a 'distance' value"):
            src.query(spatial_filter={"geometry": {"x": 0, "y": 0}, "relationship": "within-distance"})
        with pytest.raises(ValueError, match="Unsupported gRPC distance unit"):
            src.query(spatial_filter={"geometry": {"x": 0, "y": 0}, "distance": 10, "units": "furlongs"})


def test_grpc_aggregation_translates_stats_group_by_distinct_and_count(monkeypatch: pytest.MonkeyPatch) -> None:
    stats_resp = QueryFeaturesResponse(
        features=[GrpcFeature(id=0, attributes={"zone": "R1", "total_acres": 42.5})],
        count=1,
    )
    fake_grpc = _CapturingGrpcClient(response=stats_resp)
    monkeypatch.setattr(HonuaClient, "grpc", lambda self, **kw: fake_grpc)

    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"features": []}))) as client:
        src = client.layer("parcels", 0, protocol="grpc")
        res = src.query(
            Query(
                aggregation={
                    "out_statistics": [
                        {
                            "statistic_type": "sum",
                            "on_statistic_field": "acres",
                            "out_statistic_field_name": "total_acres",
                        }
                    ],
                    "group_by": ["zone"],
                    "return_distinct_values": True,
                }
            )
        )
        req = fake_grpc.requests[0]
        assert req.group_by == ["zone"]
        assert req.return_distinct is True
        assert req.out_statistics[0].statistic_type == StatisticType.SUM
        assert req.out_statistics[0].on_statistic_field == "acres"
        assert req.out_statistics[0].out_statistic_field_name == "total_acres"
        assert res.aggregate_rows == ({"zone": "R1", "total_acres": 42.5},)

        with pytest.raises(ValueError, match="Use Source.query\\(\\) rather than Source.stream\\(\\)"):
            list(src.stream(Query(aggregation={"return_count_only": True})))
        with pytest.raises(ValueError, match="Unsupported gRPC aggregation option"):
            src.query(Query(aggregation={"unsupported_opt": True}))


def test_grpc_count_only_preserves_zero_count(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_grpc = _CapturingGrpcClient(response=QueryFeaturesResponse(features=[], count=0))
    monkeypatch.setattr(HonuaClient, "grpc", lambda self, **kw: fake_grpc)

    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"features": []}))) as client:
        res = client.layer("parcels", 0, protocol="grpc").query(Query(aggregation={"return_count_only": True}))
        assert fake_grpc.requests[0].return_count_only is True
        assert res.total_count == 0


def test_source_iter_arrow_forwards_timeout_and_extra_headers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "pyarrow", types.SimpleNamespace())
    captured: list[dict[str, Any]] = []

    def fake_query_arrow(*_args: Any, **opts: Any) -> Any:
        captured.append(dict(opts))
        return types.SimpleNamespace(num_rows=0)

    monkeypatch.setattr(HonuaClient, "query_arrow", fake_query_arrow)

    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"features": []}))) as client:
        batches = list(client.layer("parcels", 0).iter_arrow(timeout=10, extra_headers={"X-Trace": "sync"}))
        assert batches == []
        assert captured[0]["timeout"] == 10
        assert captured[0]["extra_headers"] == {"X-Trace": "sync"}


@pytest.mark.anyio
async def test_async_source_iter_arrow_forwards_timeout_and_extra_headers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "pyarrow", types.SimpleNamespace())
    captured: list[dict[str, Any]] = []

    async def fake_query_arrow(*_args: Any, **opts: Any) -> Any:
        captured.append(dict(opts))
        return types.SimpleNamespace(num_rows=0)

    monkeypatch.setattr(AsyncHonuaClient, "query_arrow", fake_query_arrow)

    async with AsyncHonuaClient("https://demo.honua.io", transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"features": []}))) as client:
        batches = [b async for b in client.layer("parcels", 0).iter_arrow(timeout=15, extra_headers={"X-Trace": "async"})]
        assert batches == []
        assert captured[0]["timeout"] == 15
        assert captured[0]["extra_headers"] == {"X-Trace": "async"}
