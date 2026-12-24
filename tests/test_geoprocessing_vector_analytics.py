"""Tests for vector analytics GP input builders and option validation."""

from __future__ import annotations

import json
from typing import Any

import pytest

from honua_sdk.geoprocessing import (
    ClusterOptions,
    DensityOptions,
    HotspotOptions,
    LayerReference,
    NearOptions,
    SpatialJoinOptions,
    SummarizeOptions,
    StorageLayerId,
)
from honua_sdk._geoprocessing_vector_analytics import (
    MANAGED_SPATIAL_JOIN_PROCESS_ID,
    SPATIAL_JOIN_PROCESS_ID,
    build_cluster_inputs,
    build_density_inputs,
    build_hotspot_inputs,
    build_near_inputs,
    build_summarize_inputs,
    cluster_params,
    resolve_spatial_join_call,
)

FC_A: dict[str, Any] = {
    "type": "FeatureCollection",
    "features": [{"type": "Feature", "properties": {"pop": 10}, "geometry": {"type": "Point", "coordinates": [0, 0]}}],
}
FC_B: dict[str, Any] = {
    "type": "FeatureCollection",
    "features": [
        {
            "type": "Feature",
            "properties": {"zone": "N"},
            "geometry": {"type": "Polygon", "coordinates": [[[-1, -1], [1, -1], [1, 1], [-1, 1], [-1, -1]]]},
        }
    ],
}


def test_vector_analytics_input_builders() -> None:
    pid, inputs = resolve_spatial_join_call(
        StorageLayerId(1),
        StorageLayerId(2),
        SpatialJoinOptions(
            predicate="dwithin",
            distance=50.0,
            join_where="active = 1",
            carry_fields=("name", "code"),
            out_statistics=[{"statisticType": "sum", "onStatisticField": "pop", "outStatisticFieldName": "sum_pop"}],
        ),
    )
    assert pid == SPATIAL_JOIN_PROCESS_ID
    assert (inputs["layerId"], inputs["joinLayerId"], inputs["predicate"], inputs["distance"]) == ("1", "2", "dwithin", "50")
    assert (inputs["joinWhere"], inputs["carryFields"]) == ("active = 1", "name,code")
    assert json.loads(inputs["outStatistics"])[0]["statisticType"] == "sum"

    pid_m, inputs_m = resolve_spatial_join_call(
        FC_A, FC_B, SpatialJoinOptions(predicate="within", statistics=("pop:sum", "count"))
    )
    assert pid_m == MANAGED_SPATIAL_JOIN_PROCESS_ID
    assert inputs_m["input"].startswith("data:application/geo+json;base64,")
    assert inputs_m["join"].startswith("data:application/geo+json;base64,")
    assert inputs_m["statistics"] == "pop:sum;count"

    sum_in = build_summarize_inputs(FC_A, SummarizeOptions(case_fields=("zone",), statistics="pop:sum;pop:stddev"))
    assert (sum_in["caseFields"], sum_in["statistics"]) == ("zone", "pop:sum;pop:stddev")
    near_in = build_near_inputs(FC_A, FC_B, NearOptions(near_id_field="uid", search_radius=250.5))
    assert (near_in["nearIdField"], near_in["searchRadius"]) == ("uid", "250.5")
    c_db = build_cluster_inputs(FC_A, ClusterOptions(algorithm="dbscan", eps=100, min_points=3))
    assert (c_db["algorithm"], c_db["eps"], c_db["minPoints"]) == ("dbscan", "100", "3")
    c_km = build_cluster_inputs(FC_A, ClusterOptions(algorithm="kmeans", k=4))
    assert (c_km["algorithm"], c_km["k"]) == ("kmeans", "4")
    d_in = build_density_inputs(FC_A, DensityOptions(cell_size=0.05, mode="square", weight_field="pop"))
    assert (d_in["mode"], d_in["cellSize"], d_in["weightField"]) == ("square", "0.05", "pop")
    h_in = build_hotspot_inputs(FC_A, HotspotOptions(field="pop", distance_band=500))
    assert (h_in["field"], h_in["distanceBand"]) == ("pop", "500")


def test_spatial_join_validation_errors() -> None:
    with pytest.raises(ValueError, match="predicate"):
        SpatialJoinOptions(predicate="touches")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="distance is required"):
        SpatialJoinOptions(predicate="dwithin")
    with pytest.raises(ValueError, match="must be > 0"):
        SpatialJoinOptions(predicate="dwithin", distance=0)
    with pytest.raises(ValueError, match="out_statistics"):
        resolve_spatial_join_call(StorageLayerId(1), StorageLayerId(2), SpatialJoinOptions(statistics="pop:sum"))
    with pytest.raises(ValueError, match="self-join"):
        resolve_spatial_join_call(StorageLayerId(1), LayerReference.from_catalog_layer(StorageLayerId(1)))
    with pytest.raises(ValueError, match="catalogLayer"):
        resolve_spatial_join_call(StorageLayerId(1), FC_B)
    with pytest.raises(ValueError, match="only supports predicates"):
        resolve_spatial_join_call(FC_A, FC_B, SpatialJoinOptions(predicate="dwithin", distance=10))
    with pytest.raises(ValueError, match="apply only to catalog"):
        resolve_spatial_join_call(FC_A, FC_B, SpatialJoinOptions(join_where="x = 1"))
    with pytest.raises(ValueError, match="FeatureCollection"):
        resolve_spatial_join_call(FC_A, StorageLayerId(2))
    for given, sent in (("  ", None), ("[]", "[]")):
        options = SpatialJoinOptions(out_statistics=given)
        inputs = resolve_spatial_join_call(StorageLayerId(1), StorageLayerId(2), options)[1]
        assert inputs.get("outStatistics") == sent


def test_summarize_cluster_density_hotspot_validation_errors() -> None:
    with pytest.raises(ValueError, match="unsupported"):
        build_summarize_inputs(FC_A, SummarizeOptions(statistics="pop:median"))
    with pytest.raises(ValueError, match="field:stat"):
        build_summarize_inputs(FC_A, SummarizeOptions(statistics="sum"))
    assert build_summarize_inputs(FC_A, SummarizeOptions(statistics="  ; ")) == {
        "input": LayerReference.from_geojson(FC_A).to_input_uri()
    }
    with pytest.raises(ValueError, match="algorithm"):
        ClusterOptions(algorithm="hdbscan")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="requires both eps"):
        ClusterOptions(algorithm="dbscan", eps=10)
    with pytest.raises(ValueError, match="requires k"):
        ClusterOptions(algorithm="kmeans")
    with pytest.raises(ValueError, match="integer >= 1"):
        ClusterOptions(algorithm="kmeans", k=0)
    with pytest.raises(ValueError, match="mode"):
        DensityOptions(cell_size=1.0, mode="triangle")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="field"):
        HotspotOptions(field="  ", distance_band=10)
    with pytest.raises(ValueError, match="distance_band"):
        HotspotOptions(field="pop", distance_band=-1)


def test_cluster_params_defensive_guards() -> None:
    broken_db = object.__new__(ClusterOptions)
    object.__setattr__(broken_db, "algorithm", "dbscan")
    object.__setattr__(broken_db, "eps", None)
    object.__setattr__(broken_db, "min_points", None)
    with pytest.raises(ValueError, match="dbscan"):
        cluster_params(broken_db)

    broken_km = object.__new__(ClusterOptions)
    object.__setattr__(broken_km, "algorithm", "kmeans")
    object.__setattr__(broken_km, "k", None)
    with pytest.raises(ValueError, match="kmeans"):
        cluster_params(broken_km)
