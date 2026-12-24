"""Which coordinate system features have on their way through the geoprocessing clients."""

from __future__ import annotations

from typing import Any

import pytest

from _gp_server import (
    AT_ONCE,
    FEATURES,
    STREAM,
    UTM_4N,
    WEB_MERCATOR,
    GpServer,
    Run,
    in_crs,
    layer_output,
    runner,
    srid_of,
)
from honua_sdk.errors import HonuaError
from honua_sdk.geoprocessing import (
    ChainOptions,
    ChainRunResult,
    CrsReference,
    LayerDestination,
    LayerReference,
    RasterReference,
    ZonalStatisticsOptions,
)


@pytest.fixture(params=["sync", "async"])
def run(request: pytest.FixtureRequest) -> Run:
    return runner(request.param)


# The coordinate system of a chain


def _chain(gp: Any, crs: CrsReference | None = WEB_MERCATOR) -> Any:
    options = ChainOptions(crs=crs, wait=AT_ONCE, idempotency_prefix="parcels")
    return gp.chain(1, options).buffer(100.0).clip(in_crs(3857)).run()


@pytest.mark.parametrize("first_result", [{"value": in_crs(32604)}, {"href": STREAM}], ids=["inline", "stored"])
def test_a_chain_reprojects_the_first_result_of_a_layer_in_another_crs(run: Run, first_result: Any) -> None:
    server = GpServer(
        answers={
            "analytics.buffer-aggregate": layer_output(first_result),
            "transform.reproject": layer_output({"value": in_crs(3857)}),
        }
    )
    outcome: ChainRunResult = run(server, _chain)
    assert [step.process_id for step in outcome.steps] == [
        "analytics.buffer-aggregate",
        "transform.reproject",
        "overlay.clip",
    ]
    reprojected, clipped = server.sent[1][1], server.sent[2][1]
    assert (reprojected["fromSrid"], reprojected["toSrid"]) == ("32604", "3857")
    assert srid_of(clipped["input"]) == srid_of(clipped["clip"]) == 3857


@pytest.mark.parametrize("crs", [WEB_MERCATOR, None])
def test_a_chain_keeps_a_result_that_needs_no_reprojection(run: Run, crs: CrsReference | None) -> None:
    server = GpServer(storage_srid=3857)
    run(server, lambda gp: _chain(gp, crs))
    assert [process for process, _inputs in server.sent] == ["analytics.buffer-aggregate", "overlay.clip"]
    assert srid_of(server.sent[1][1]["input"]) == 3857


def test_a_chain_knows_the_crs_that_its_first_step_asked_for(run: Run) -> None:
    server = GpServer(answers={"conversion.feature-project": layer_output({"href": STREAM})})
    options = ChainOptions(crs=WEB_MERCATOR, wait=AT_ONCE)
    projected = {"targetSrid": 2263}
    run(server, lambda gp: gp.chain(1, options).step("conversion.feature-project", projected).clip(in_crs(3857)).run())
    assert server.sent[1][0] == "transform.reproject"
    assert (server.sent[1][1]["fromSrid"], server.sent[1][1]["toSrid"]) == ("2263", "3857")


def test_a_chain_does_not_guess_the_crs_of_a_result(run: Run) -> None:
    server = GpServer(answers={"analytics.buffer-aggregate": layer_output({"value": FEATURES})})
    with pytest.raises(HonuaError, match="did not say which coordinate system"):
        run(server, _chain)


# The coordinate system of a handle


@pytest.mark.parametrize("operation", ["clip", "intersect", "union", "erase"])
def test_both_inputs_of_an_overlay_keep_their_crs(run: Run, operation: str) -> None:
    server = GpServer()
    first = LayerReference.from_geojson(FEATURES, crs=WEB_MERCATOR)
    second = LayerReference.from_result(layer_output({"value": FEATURES}), crs=UTM_4N)
    run(server, lambda gp: getattr(gp, operation)(first, second))
    srids = {srid_of(value) for value in server.sent[0][1].values()}
    assert srids == {3857, 32604}


@pytest.mark.parametrize("wrap", [lambda fc: fc, lambda fc: {"value": fc}, lambda fc: {"out": {"value": fc}}])
def test_a_crs_member_counts_wherever_the_collection_stands(run: Run, wrap: Any) -> None:
    server = GpServer()
    parcels = {**FEATURES, "crs": {"type": "name", "properties": {"name": "EPSG:3857"}}}
    run(server, lambda gp: gp.clip(wrap(parcels), wrap(parcels)))
    sent = server.sent[0][1]
    assert srid_of(sent["input"]) == srid_of(sent["clip"]) == 3857


def test_a_layer_given_as_a_parameter_keeps_its_crs(run: Run) -> None:
    server = GpServer()
    parcels = {**FEATURES, "crs": {"type": "name", "properties": {"name": "EPSG:3857"}}}
    layer = LayerReference.from_geojson(parcels)
    run(server, lambda gp: gp.execute("overlay.clip", layer, parameters={"clip": parcels}))
    run(server, lambda gp: gp.execute("overlay.clip", layer, parameters={"clip": layer}))
    run(server, lambda gp: gp.chain(parcels).step("overlay.clip", {"clip": parcels}).run())
    collection, handle, step = (inputs["clip"] for _process, inputs in server.sent)
    assert collection["honua:spatialReference"]["srid"] == step["honua:spatialReference"]["srid"] == 3857
    assert srid_of(handle) == 3857


def test_a_crs_given_as_a_parameter_is_sent_as_its_code(run: Run) -> None:
    server = GpServer()
    parameters = {"fromSrid": CrsReference.from_epsg(4326), "toSrid": WEB_MERCATOR}
    run(server, lambda gp: gp.execute("transform.reproject", LayerReference.from_geojson(FEATURES), parameters=parameters))
    assert (server.sent[0][1]["fromSrid"], server.sent[0][1]["toSrid"]) == ("4326", "3857")


def test_zones_keep_their_crs(run: Run) -> None:
    server = GpServer(answers={"honua-geoprocessing": {"outputTable": {"value": []}}})
    zones = LayerReference.from_geojson(FEATURES, crs=UTM_4N)
    elevation = RasterReference.from_layer_id("elevation")
    run(server, lambda gp: gp.zonal_statistics(elevation, zones, ZonalStatisticsOptions()))
    run(server, lambda gp: gp.execute_raster_process("raster.zonal-statistics", elevation, zones=zones))
    for _process, inputs in server.sent:
        step_inputs = inputs["plan"]["steps"][0]["inputs"] if "plan" in inputs else inputs
        assert srid_of("base64," + step_inputs["zones"]) == 32604


@pytest.mark.usefixtures("catalog_sink_offered")
def test_a_persisted_layer_keeps_its_crs(run: Run) -> None:
    receipt = {"processId": "sink.honua-layer", "committed": True, "featuresWritten": 1}
    server = GpServer(answers={"sink.honua-layer": {"receipt": {"value": receipt}}})
    layer = LayerReference.from_geojson(FEATURES, crs=UTM_4N)
    stored = run(server, lambda gp: gp.persist_layer(layer, LayerDestination(layer="out", target_srid=4326)))
    assert stored.committed
    assert srid_of(server.sent[0][1]["input"]) == 32604
