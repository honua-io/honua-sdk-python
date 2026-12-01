"""Tests for the top-12 typed fluent geoprocessing wrappers and chain steps."""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk.geoprocessing import (
    ChainOptions,
    ClusterOptions,
    ContourOptions,
    DensityOptions,
    HotspotOptions,
    LayerReference,
    MapAlgebraOptions,
    NearOptions,
    RasterReference,
    SlopeOptions,
    SpatialJoinOptions,
    SpectralIndexOptions,
    SummarizeOptions,
    ViewshedOptions,
    WaitOptions,
    ZonalStatisticsOptions,
)
from honua_sdk._geoprocessing_raster_analytics import (
    CONTOUR_PROCESS_ID,
    MAP_ALGEBRA_PROCESS_ID,
    SLOPE_PROCESS_ID,
    SPECTRAL_INDEX_PROCESS_ID,
    VIEWSHED_PROCESS_ID,
    ZONAL_STATISTICS_PROCESS_ID,
    build_contour_inputs,
    build_map_algebra_inputs,
    build_slope_inputs,
    build_spectral_index_inputs,
    build_viewshed_inputs,
    build_zonal_statistics_inputs,
    coerce_raster_band_base64,
    coerce_raster_input,
)
from honua_sdk._geoprocessing_vector_analytics import (
    CLUSTER_PROCESS_ID,
    DENSITY_PROCESS_ID,
    HOTSPOT_PROCESS_ID,
    MANAGED_SPATIAL_JOIN_PROCESS_ID,
    NEAR_PROCESS_ID,
    SPATIAL_JOIN_PROCESS_ID,
    SUMMARIZE_PROCESS_ID,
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
FAKE_TIF = b"II*\x00fake-geotiff"
FAKE_TIF_B64 = base64.b64encode(FAKE_TIF).decode("ascii")


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@dataclass
class _MockGpServer:
    submissions: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    counter: int = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "POST" and path.endswith("/execution"):
            process_id = path.removeprefix("/ogc/processes/processes/").removesuffix("/execution")
            body = json.loads(request.content)
            self.counter += 1
            job_id = f"job-{self.counter}"
            self.submissions.append((process_id, body["inputs"]))
            return httpx.Response(201, json={"jobID": job_id, "processID": process_id, "status": "successful"})
        if request.method == "GET" and path.startswith("/ogc/processes/jobs/") and not path.endswith("/results"):
            job_id = path.rsplit("/", 1)[-1]
            return httpx.Response(200, json={"jobID": job_id, "status": "successful"})
        if request.method == "GET" and path.endswith("/results"):
            job_id = path.split("/")[-2]
            return httpx.Response(
                200,
                json={"output": {"href": f"honua://artifacts/{job_id}.geojson", "mediaType": "application/geo+json"}},
            )
        raise AssertionError(f"Unexpected request {request.method} {path}")


def test_vector_analytics_input_builders_and_validation() -> None:
    pid, inputs = resolve_spatial_join_call(
        1,
        2,
        SpatialJoinOptions(
            predicate="dwithin",
            distance=50.0,
            join_where="active = 1",
            carry_fields=("name", "code"),
            out_statistics=[{"statisticType": "sum", "onStatisticField": "pop", "outStatisticFieldName": "sum_pop"}],
        ),
    )
    assert pid == SPATIAL_JOIN_PROCESS_ID
    assert inputs["layerId"] == "1"
    assert inputs["joinLayerId"] == "2"
    assert inputs["predicate"] == "dwithin"
    assert inputs["distance"] == "50"
    assert inputs["joinWhere"] == "active = 1"
    assert inputs["carryFields"] == "name,code"
    assert json.loads(inputs["outStatistics"])[0]["statisticType"] == "sum"

    pid_m, inputs_m = resolve_spatial_join_call(
        FC_A,
        FC_B,
        SpatialJoinOptions(predicate="within", statistics=("pop:sum", "count")),
    )
    assert pid_m == MANAGED_SPATIAL_JOIN_PROCESS_ID
    assert inputs_m["input"].startswith("data:application/geo+json;base64,")
    assert inputs_m["join"].startswith("data:application/geo+json;base64,")
    assert inputs_m["statistics"] == "pop:sum;count"

    sum_in = build_summarize_inputs(FC_A, SummarizeOptions(case_fields=("zone",), statistics="pop:sum;pop:stddev"))
    assert sum_in["caseFields"] == "zone"
    assert sum_in["statistics"] == "pop:sum;pop:stddev"

    near_in = build_near_inputs(FC_A, FC_B, NearOptions(near_id_field="uid", search_radius=250.5))
    assert near_in["nearIdField"] == "uid"
    assert near_in["searchRadius"] == "250.5"

    c_db = build_cluster_inputs(FC_A, ClusterOptions(algorithm="dbscan", eps=100, min_points=3))
    assert (c_db["algorithm"], c_db["eps"], c_db["minPoints"]) == ("dbscan", "100", "3")
    c_km = build_cluster_inputs(FC_A, ClusterOptions(algorithm="kmeans", k=4))
    assert (c_km["algorithm"], c_km["k"]) == ("kmeans", "4")

    d_in = build_density_inputs(FC_A, DensityOptions(cell_size=0.05, mode="square", weight_field="pop"))
    assert (d_in["mode"], d_in["cellSize"], d_in["weightField"]) == ("square", "0.05", "pop")

    h_in = build_hotspot_inputs(FC_A, HotspotOptions(field="pop", distance_band=500))
    assert (h_in["field"], h_in["distanceBand"]) == ("pop", "500")


def test_vector_analytics_validation_errors() -> None:
    with pytest.raises(ValueError, match="predicate"):
        SpatialJoinOptions(predicate="touches")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="distance is required"):
        SpatialJoinOptions(predicate="dwithin")
    with pytest.raises(ValueError, match="must be > 0"):
        SpatialJoinOptions(predicate="dwithin", distance=0)
    with pytest.raises(ValueError, match="out_statistics"):
        resolve_spatial_join_call(1, 2, SpatialJoinOptions(statistics="pop:sum"))
    with pytest.raises(ValueError, match="self-join"):
        resolve_spatial_join_call(1, LayerReference.from_catalog_layer(1))
    with pytest.raises(ValueError, match="catalog layer"):
        resolve_spatial_join_call(1, FC_B)
    with pytest.raises(ValueError, match="only supports predicates"):
        resolve_spatial_join_call(FC_A, FC_B, SpatialJoinOptions(predicate="dwithin", distance=10))
    with pytest.raises(ValueError, match="apply only to catalog"):
        resolve_spatial_join_call(FC_A, FC_B, SpatialJoinOptions(join_where="x = 1"))
    with pytest.raises(ValueError, match="FeatureCollection"):
        resolve_spatial_join_call(FC_A, 2)
    with pytest.raises(ValueError, match="spatial_join"):
        resolve_spatial_join_call(LayerReference.from_query_result("qr-1"), FC_B)
    with pytest.raises(ValueError, match="unsupported"):
        build_summarize_inputs(FC_A, SummarizeOptions(statistics="pop:median"))
    with pytest.raises(ValueError, match="field:stat"):
        build_summarize_inputs(FC_A, SummarizeOptions(statistics="sum"))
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
    assert build_summarize_inputs(FC_A, SummarizeOptions(statistics="  ; ")) == {
        "input": LayerReference.from_geojson(FC_A).to_input_uri()
    }
    assert resolve_spatial_join_call(1, 2, SpatialJoinOptions(out_statistics="  "))[1].get("outStatistics") is None
    assert resolve_spatial_join_call(1, 2, SpatialJoinOptions(out_statistics="[]"))[1]["outStatistics"] == "[]"
    # Defensive guards in cluster_params for bypassed __post_init__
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


def test_raster_analytics_input_builders_and_validation() -> None:
    z_in = build_zonal_statistics_inputs(
        RasterReference.from_layer_id("dem-1"),
        FC_B,
        ZonalStatisticsOptions(band=2, statistics=("mean", "max")),
    )
    assert z_in["layerId"] == "dem-1"
    assert z_in["band"] == "2"
    assert z_in["statistics"] == "mean,max"
    assert json.loads(base64.b64decode(z_in["zones"])) == FC_B

    z_bytes = build_zonal_statistics_inputs(FAKE_TIF, LayerReference.from_geojson(FC_B))
    assert z_bytes["source"] == FAKE_TIF_B64

    ma_in = build_map_algebra_inputs(
        [FAKE_TIF, RasterReference.from_geotiff_bytes(FAKE_TIF), FAKE_TIF_B64],
        "(A-B)/(A+B)",
        MapAlgebraOptions(data_type="Float32", no_data=-9999.0),
    )
    assert ma_in["sources"] == f"{FAKE_TIF_B64}|{FAKE_TIF_B64}|{FAKE_TIF_B64}"
    assert ma_in["expression"] == "(A-B)/(A+B)"
    assert ma_in["dataType"] == "Float32"
    assert ma_in["noData"] == "-9999"

    savi = build_spectral_index_inputs(
        "SAVI",
        SpectralIndexOptions(red=FAKE_TIF, nir=FAKE_TIF, soil_factor=0.5, no_data=-9999),
    )
    assert (savi["index"], savi["L"], savi["noData"]) == ("SAVI", "0.5", "-9999")
    evi = build_spectral_index_inputs("EVI", SpectralIndexOptions(red=FAKE_TIF, nir=FAKE_TIF, blue=FAKE_TIF))
    assert set(evi) == {"index", "red", "nir", "blue"}

    vs = build_viewshed_inputs(
        RasterReference.from_raster_id("42"),
        ViewshedOptions(observer_x=-122.4, observer_y=37.7, observer_height=10, target_height=1.5, max_distance=5000),
    )
    assert vs == {
        "rasterId": "42",
        "observerX": "-122.4",
        "observerY": "37.7",
        "observerHeight": "10",
        "targetHeight": "1.5",
        "maxDistance": "5000",
    }

    sl = build_slope_inputs(FAKE_TIF, SlopeOptions(units="percent", z_factor=2.5))
    assert sl == {"source": FAKE_TIF_B64, "units": "percent", "zFactor": "2.5"}

    ct = build_contour_inputs(FAKE_TIF, ContourOptions(interval=10, base=5))
    assert ct == {"source": FAKE_TIF_B64, "interval": "10", "base": "5"}


def test_raster_analytics_validation_errors() -> None:
    with pytest.raises(TypeError, match="RasterReference"):
        coerce_raster_input("bad")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="empty"):
        coerce_raster_band_base64(b"", "red")
    with pytest.raises(ValueError, match="blank"):
        coerce_raster_band_base64("  ", "red")
    with pytest.raises(ValueError, match="inline GeoTIFF"):
        coerce_raster_band_base64(RasterReference.from_layer_id("dem"), "red")
    with pytest.raises(TypeError, match="GeoTIFF bytes"):
        coerce_raster_band_base64(123, "red")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="inline GeoJSON"):
        build_zonal_statistics_inputs(FAKE_TIF, LayerReference.from_catalog_layer(1))
    with pytest.raises(TypeError, match="FeatureCollection"):
        build_zonal_statistics_inputs(FAKE_TIF, {"type": "Point"})
    with pytest.raises(ValueError, match="band"):
        ZonalStatisticsOptions(band=0)
    with pytest.raises(ValueError, match="Unsupported zonal"):
        ZonalStatisticsOptions(statistics="median")
    assert build_zonal_statistics_inputs(FAKE_TIF, FC_B, ZonalStatisticsOptions(statistics=" , ")).get("statistics") is None
    with pytest.raises(ValueError, match="data_type"):
        MapAlgebraOptions(data_type="Complex")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="at least one"):
        build_map_algebra_inputs([], "A*2")
    with pytest.raises(ValueError, match="at most 26"):
        build_map_algebra_inputs([FAKE_TIF] * 27, "A")
    with pytest.raises(ValueError, match="expression"):
        build_map_algebra_inputs([FAKE_TIF], "  ")
    with pytest.raises(ValueError, match="soil_factor"):
        SpectralIndexOptions(soil_factor=1.5)
    with pytest.raises(ValueError, match="index must be"):
        build_spectral_index_inputs("FAKE", SpectralIndexOptions())  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="requires band"):
        build_spectral_index_inputs("NDVI", SpectralIndexOptions(red=FAKE_TIF))
    with pytest.raises(ValueError, match="observer_height"):
        ViewshedOptions(observer_x=0, observer_y=0, observer_height=-1)
    with pytest.raises(ValueError, match="max_distance"):
        ViewshedOptions(observer_x=0, observer_y=0, max_distance=0)
    with pytest.raises(ValueError, match="units"):
        SlopeOptions(units="radians")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="interval"):
        ContourOptions(interval=0)


def test_sync_all_twelve_fluent_wrappers_and_chain() -> None:
    server = _MockGpServer()
    with HonuaClient("http://example.test", transport=httpx.MockTransport(server.handler)) as client:
        gp = client.geoprocessing()
        gp.spatial_join(FC_A, FC_B)
        gp.summarize(FC_A, SummarizeOptions(case_fields="zone", statistics="pop:sum"))
        gp.near(FC_A, FC_B, NearOptions(search_radius=100))
        gp.cluster(FC_A, ClusterOptions(algorithm="dbscan", eps=50, min_points=2))
        gp.density(FC_A, DensityOptions(cell_size=0.1))
        gp.hotspot(FC_A, HotspotOptions(field="pop", distance_band=200))
        gp.zonal_statistics(FAKE_TIF, FC_B)
        gp.map_algebra([FAKE_TIF], "A*2")
        gp.spectral_index("NDVI", SpectralIndexOptions(red=FAKE_TIF, nir=FAKE_TIF))
        gp.viewshed(FAKE_TIF, ViewshedOptions(observer_x=0, observer_y=0))
        gp.slope(FAKE_TIF)
        gp.contour(FAKE_TIF, ContourOptions(interval=20))

        chain_res = (
            gp.chain(FC_A, ChainOptions(wait=WaitOptions(poll_interval=0.0)))
            .buffer(10.0)
            .spatial_join(FC_B)
            .near(FC_B)
            .cluster(ClusterOptions(algorithm="kmeans", k=3))
            .density(DensityOptions(cell_size=1.0))
            .hotspot(HotspotOptions(field="pop", distance_band=5.0))
            .summarize(SummarizeOptions(statistics="pop:mean"))
            .run()
        )

    expected_direct = [
        MANAGED_SPATIAL_JOIN_PROCESS_ID,
        SUMMARIZE_PROCESS_ID,
        NEAR_PROCESS_ID,
        CLUSTER_PROCESS_ID,
        DENSITY_PROCESS_ID,
        HOTSPOT_PROCESS_ID,
        ZONAL_STATISTICS_PROCESS_ID,
        MAP_ALGEBRA_PROCESS_ID,
        SPECTRAL_INDEX_PROCESS_ID,
        VIEWSHED_PROCESS_ID,
        SLOPE_PROCESS_ID,
        CONTOUR_PROCESS_ID,
    ]
    assert [pid for pid, _ in server.submissions[:12]] == expected_direct
    assert len(chain_res.steps) == 7
    assert [s.process_id for s in chain_res.steps] == [
        "analytics.buffer-aggregate-managed",
        MANAGED_SPATIAL_JOIN_PROCESS_ID,
        NEAR_PROCESS_ID,
        CLUSTER_PROCESS_ID,
        DENSITY_PROCESS_ID,
        HOTSPOT_PROCESS_ID,
        SUMMARIZE_PROCESS_ID,
    ]
    assert server.submissions[13][1]["input"] == "honua://artifacts/job-13.geojson"


@pytest.mark.anyio
async def test_async_all_twelve_fluent_wrappers_and_chain() -> None:
    server = _MockGpServer()
    async with AsyncHonuaClient("http://example.test", transport=httpx.MockTransport(server.handler)) as client:
        gp = client.geoprocessing()
        await gp.spatial_join(1, 2)
        await gp.summarize(FC_A)
        await gp.near(FC_A, FC_B)
        await gp.cluster(FC_A, ClusterOptions(algorithm="kmeans", k=2))
        await gp.density(FC_A, DensityOptions(cell_size=2.0, mode="hex"))
        await gp.hotspot(FC_A, HotspotOptions(field="pop", distance_band=50))
        await gp.zonal_statistics(RasterReference.from_layer_id("dem"), FC_B)
        await gp.map_algebra([FAKE_TIF, FAKE_TIF], "A+B")
        await gp.spectral_index("NDWI", SpectralIndexOptions(green=FAKE_TIF, nir=FAKE_TIF))
        await gp.viewshed(FAKE_TIF, ViewshedOptions(observer_x=1, observer_y=2))
        await gp.slope(FAKE_TIF, SlopeOptions(units="degrees"))
        await gp.contour(FAKE_TIF, ContourOptions(interval=5))

        chain_res = await gp.chain(FC_A).spatial_join(FC_B).summarize().run()

    assert server.submissions[0][0] == SPATIAL_JOIN_PROCESS_ID
    assert [pid for pid, _ in server.submissions[1:12]] == [
        SUMMARIZE_PROCESS_ID,
        NEAR_PROCESS_ID,
        CLUSTER_PROCESS_ID,
        DENSITY_PROCESS_ID,
        HOTSPOT_PROCESS_ID,
        ZONAL_STATISTICS_PROCESS_ID,
        MAP_ALGEBRA_PROCESS_ID,
        SPECTRAL_INDEX_PROCESS_ID,
        VIEWSHED_PROCESS_ID,
        SLOPE_PROCESS_ID,
        CONTOUR_PROCESS_ID,
    ]
    assert len(chain_res.steps) == 2
