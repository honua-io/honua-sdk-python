"""Contract tests verifying GP analytics helpers match server BuiltInProcessCatalog specs (#698)."""

from __future__ import annotations

import pytest

from honua_sdk._geoprocessing_vector_analytics import (
    CLUSTER_PROCESS_ID,
    DENSITY_PROCESS_ID,
    HOTSPOT_PROCESS_ID,
    ClusterOptions,
    DensityOptions,
    HotspotOptions,
    build_cluster_inputs,
    build_density_inputs,
    build_hotspot_inputs,
)
from honua_sdk.geoprocessing import LayerReference

_FC = {
    "type": "FeatureCollection",
    "features": [
        {
            "type": "Feature",
            "properties": {"val": 10},
            "geometry": {"type": "Point", "coordinates": [0.0, 0.0]},
        },
        {
            "type": "Feature",
            "properties": {"val": 20},
            "geometry": {"type": "Point", "coordinates": [1.0, 1.0]},
        },
    ],
}


def test_cluster_managed_inputs_match_server_contract() -> None:
    assert CLUSTER_PROCESS_ID == "analytics.cluster-managed"
    dbscan = build_cluster_inputs(
        LayerReference.from_geojson(_FC),
        ClusterOptions(algorithm="dbscan", eps=100.0, min_points=3),
    )
    assert dbscan["algorithm"] == "dbscan"
    assert dbscan["eps"] == "100"
    assert dbscan["minPoints"] == "3"
    assert dbscan["input"].startswith("data:application/geo+json;base64,")

    kmeans = build_cluster_inputs(
        LayerReference.from_geojson(_FC),
        ClusterOptions(algorithm="kmeans", k=4),
    )
    assert kmeans["algorithm"] == "kmeans"
    assert kmeans["k"] == "4"

    with pytest.raises(ValueError, match="eps.*min_points"):
        build_cluster_inputs(LayerReference.from_geojson(_FC), ClusterOptions(algorithm="dbscan"))
    with pytest.raises(ValueError, match="requires k"):
        build_cluster_inputs(LayerReference.from_geojson(_FC), ClusterOptions(algorithm="kmeans"))


def test_density_managed_inputs_match_server_contract() -> None:
    assert DENSITY_PROCESS_ID == "analytics.density-managed"
    payload = build_density_inputs(
        LayerReference.from_geojson(_FC),
        DensityOptions(mode="hex", cell_size=50.0, weight_field="val"),
    )
    assert payload["mode"] == "hex"
    assert payload["cellSize"] == "50"
    assert payload["weightField"] == "val"
    assert payload["input"].startswith("data:application/geo+json;base64,")


def test_hotspot_managed_inputs_match_server_contract() -> None:
    assert HOTSPOT_PROCESS_ID == "analytics.hotspot-managed"
    payload = build_hotspot_inputs(
        LayerReference.from_geojson(_FC),
        HotspotOptions(field="val", distance_band=250.0),
    )
    assert payload["field"] == "val"
    assert payload["distanceBand"] == "250"
    assert payload["input"].startswith("data:application/geo+json;base64,")
