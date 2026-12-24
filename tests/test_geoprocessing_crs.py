"""Which coordinate system features have on their way through the geoprocessing clients."""

from __future__ import annotations

import base64
import json
from typing import Any

import pytest

from _gp_server import (
    AT_ONCE,
    FEATURES,
    POINT,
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
from honua_sdk._feature_crs import collection_in_data_uri
from honua_sdk._wkb import geojson_to_base64_wkb
from honua_sdk.errors import HonuaError
from honua_sdk.geoprocessing import (
    ChainOptions,
    ChainRunResult,
    CrsReference,
    LayerDestination,
    LayerReference,
    LayerSelection,
    RasterReference,
    ZonalStatisticsOptions,
    StorageLayerId,
)


def uri_of(collection: dict[str, Any]) -> str:
    return f"data:application/geo+json;base64,{base64.b64encode(json.dumps(collection).encode()).decode()}"


@pytest.fixture(params=["sync", "async"])
def run(request: pytest.FixtureRequest) -> Run:
    return runner(request.param)


# The coordinate system of a chain


def _chain(gp: Any, crs: CrsReference | None = WEB_MERCATOR) -> Any:
    options = ChainOptions(crs=crs, wait=AT_ONCE, idempotency_prefix="parcels")
    return gp.chain(StorageLayerId(1), options).buffer(100.0).clip(in_crs(3857)).run()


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
    run(server, lambda gp: gp.chain(StorageLayerId(1), options).step("conversion.feature-project", projected).clip(in_crs(3857)).run())
    assert server.sent[1][0] == "transform.reproject"
    assert (server.sent[1][1]["fromSrid"], server.sent[1][1]["toSrid"]) == ("2263", "3857")


def test_a_chain_keeps_rows_without_a_geometry(run: Run) -> None:
    unlocated = {"type": "Feature", "properties": {"name": "a"}, "geometry": None}
    unknown = {"schemaVersion": "honua.feature-crs/v1", "state": "unknown"}
    rows = {"type": "FeatureCollection", "honua:spatialReference": unknown, "features": [unlocated]}
    server = GpServer(answers={"analytics.buffer-aggregate": layer_output({"value": rows})})
    run(server, lambda gp: _chain(gp, WEB_MERCATOR))
    assert [process for process, _inputs in server.sent] == ["analytics.buffer-aggregate", "overlay.clip"]
    assert srid_of(server.sent[1][1]["input"]) == 3857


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


def test_features_of_an_ogc_response_keep_their_crs_and_become_x_first(run: Run) -> None:
    uri = "http://www.opengis.net/def/crs/EPSG/0/"
    point = {"type": "Feature", "properties": {}, "geometry": {"type": "Point", "coordinates": [21.3, -157.8]}}
    server = GpServer()
    run(server, lambda gp: gp.clip({**FEATURES, "coordRefSys": uri + "3857"}, FEATURES))
    layer = LayerReference.from_geojson({"type": "FeatureCollection", "features": [point], "coordRefSys": uri + "4326"})
    run(server, lambda gp: gp.execute("overlay.clip", layer, parameters={"clip": FEATURES}))
    projected, latitude_first = (inputs["input"] for _process, inputs in server.sent)
    assert (srid_of(projected), srid_of(latitude_first)) == (3857, 4326)
    sent = collection_in_data_uri(latitude_first)
    assert sent is not None and "coordRefSys" not in sent
    assert sent["features"][0]["geometry"]["coordinates"] == [-157.8, 21.3]


def test_features_of_ogc_item_responses_keep_the_crs_they_agree_on(run: Run) -> None:
    def item(code: int) -> dict[str, Any]:
        point = {"type": "Point", "coordinates": [21.3, -157.8]}
        uri = f"http://www.opengis.net/def/crs/EPSG/0/{code}"
        return {"type": "Feature", "properties": {}, "geometry": point, "coordRefSys": uri}

    server = GpServer()
    run(server, lambda gp: gp.clip({"type": "FeatureCollection", "features": [item(4326), item(4326)]}, FEATURES))
    sent = collection_in_data_uri(server.sent[0][1]["input"])
    assert sent is not None and srid_of(server.sent[0][1]["input"]) == 4326
    assert [feature["geometry"]["coordinates"] for feature in sent["features"]] == [[-157.8, 21.3]] * 2
    with pytest.raises(ValueError, match="in different coordinate systems"):
        run(server, lambda gp: gp.clip({"type": "FeatureCollection", "features": [item(4326), item(3857)]}, FEATURES))


def _buffer_with_source_crs(source_crs: Any) -> Any:
    layer = LayerReference.from_geojson(FEATURES, crs=WEB_MERCATOR)
    parameters = {"distance": 1, "sourceCrs": source_crs}
    return lambda gp: gp.execute("analytics.buffer-aggregate-managed", layer, parameters=parameters)


def test_a_source_crs_other_than_the_one_of_the_features_is_refused(run: Run) -> None:
    server = GpServer()
    with pytest.raises(ValueError, match="EPSG:3857, but sourceCrs is EPSG:4326"):
        run(server, _buffer_with_source_crs("EPSG:4326"))
    assert server.sent == []


@pytest.mark.parametrize("source_crs", ["EPSG:3857", WEB_MERCATOR], ids=["name", "reference"])
def test_the_source_crs_of_the_features_is_sent(run: Run, source_crs: Any) -> None:
    server = GpServer()
    run(server, _buffer_with_source_crs(source_crs))
    assert server.sent[0][1]["sourceCrs"] in ("EPSG:3857", "3857")


def test_a_crs_name_is_sent_as_the_code_that_the_server_reads(run: Run) -> None:
    server = GpServer()
    layer = LayerReference.from_geojson(FEATURES, crs=WEB_MERCATOR)
    parameters = {"fromSrid": "EPSG:3857", "toSrid": "urn:ogc:def:crs:EPSG::4326"}
    run(server, lambda gp: gp.execute("transform.reproject", layer, parameters=parameters))
    assert (server.sent[0][1]["fromSrid"], server.sent[0][1]["toSrid"]) == ("3857", "4326")


def test_a_chain_refuses_a_crs_without_a_code_before_it_runs_anything(run: Run) -> None:
    server = GpServer()
    options = ChainOptions(crs=CrsReference.from_code("ESRI:102003"))
    with pytest.raises(ValueError, match="needs a CRS with an EPSG code"):
        run(server, lambda gp: gp.chain(StorageLayerId(3), options).buffer(5).run())
    assert server.sent == []


@pytest.mark.parametrize(("note", "srid"), [({"inputSrid": 3857}, 3857), ({"fromSrid": 3857, "toSrid": 2263}, 2263)])
def test_a_geometry_result_read_by_job_id_names_its_crs(run: Run, note: dict[str, int], srid: int) -> None:
    noted = {**POINT, "properties": {"processId": "geometry.simplify", **note}}
    answer = layer_output({"value": {"type": "FeatureCollection", "features": [noted]}})
    server = GpServer(answers={"overlay.clip": answer})
    results = run(server, lambda gp: gp.clip(FEATURES, FEATURES))
    run(server, lambda gp: gp.buffer(results, 1))
    assert srid_of(server.sent[1][1]["input"]) == srid


def test_a_column_of_the_caller_is_not_read_as_a_crs(run: Run) -> None:
    noted = {**POINT, "properties": {"inputSrid": 3857}}
    server = GpServer(answers={"overlay.clip": layer_output({"value": {**FEATURES, "features": [noted]}})})
    results = run(server, lambda gp: gp.clip(FEATURES, FEATURES))
    assert "honua:spatialReference" not in results["outputFeatureLayer"]["value"]


def test_every_way_to_name_an_epsg_code_is_the_same_reference() -> None:
    assert CrsReference(srid=3857) == CrsReference(authority_code="epsg:3857") == CrsReference.from_epsg(3857)


def test_features_in_an_unknown_crs_are_sent_as_unknown(run: Run) -> None:
    server = GpServer()
    run(server, lambda gp: gp.clip({**FEATURES, "crs": None}, FEATURES))
    sent = collection_in_data_uri(server.sent[0][1]["input"])
    assert sent is not None and sent["honua:spatialReference"]["state"] == "unknown"


def test_features_collected_from_several_results_keep_their_crs(run: Run) -> None:
    label = in_crs(3857)["honua:spatialReference"]
    labelled = {**POINT, "honua:spatialReference": label}
    server = GpServer()
    run(server, lambda gp: gp.buffer({"type": "FeatureCollection", "features": [labelled, labelled]}, 1))
    assert srid_of(server.sent[0][1]["input"]) == 3857
    with pytest.raises(ValueError, match="in different coordinate systems"):
        run(server, lambda gp: gp.buffer({"type": "FeatureCollection", "features": [labelled, POINT]}, 1))


def test_a_srid_that_contradicts_the_features_is_refused(run: Run) -> None:
    server = GpServer()
    parameters = {"distance": 1, "srid": 32604}
    point = {"type": "FeatureCollection", "features": [POINT]}
    labelled = LayerReference.from_geojson(point, crs=WEB_MERCATOR)
    with pytest.raises(ValueError, match=r"EPSG:3857, but srid is 32604"):
        run(server, lambda gp: gp.execute("geometry.buffer", labelled, parameters=parameters))
    with pytest.raises(ValueError, match=r"EPSG:3857, but fromSrid is 4326"):
        systems = {"fromSrid": 4326, "toSrid": 32604}
        run(server, lambda gp: gp.execute("transform.reproject", labelled, parameters=systems))
    run(server, lambda gp: gp.execute("geometry.buffer", LayerReference.from_geojson(point), parameters=parameters))
    assert [inputs["srid"] for _process, inputs in server.sent] == ["32604"]


@pytest.mark.parametrize("wrap", [lambda fc: {"out": {"value": fc}}, lambda fc: {"out": {"value": uri_of(fc)}}, dict])
def test_the_result_of_a_geometry_process_keeps_its_crs(run: Run, wrap: Any) -> None:
    server = GpServer(answers={name: wrap(FEATURES) for name in ("geometry.simplify", "geometry.project")})
    parcel = LayerReference.from_geojson({**in_crs(3857), "features": [POINT]})
    simplified = run(server, lambda gp: gp.execute("geometry.simplify", parcel, parameters={"tolerance": 1}))
    projected = run(server, lambda gp: gp.execute("geometry.project", parcel, parameters={"toSrid": 32604}))
    raw = {"wkb": "AQ==", "srid": 3857, "tolerance": 1}
    primitive = run(server, lambda gp: gp.execute_geometry("geometry.simplify", raw))
    for result in (simplified, projected, primitive):
        run(server, lambda gp, result=result: gp.buffer(result, 10))
    assert [srid_of(inputs["input"]) for _process, inputs in server.sent[3:]] == [3857, 32604, 3857]


def test_a_data_uri_with_a_crs_member_keeps_its_crs(run: Run) -> None:
    server = GpServer()
    uri = uri_of({**FEATURES, "crs": {"type": "name", "properties": {"name": "EPSG:3857"}}})
    layer = LayerReference.from_artifact(uri)
    run(server, lambda gp: gp.clip(layer, uri))
    run(server, lambda gp: gp.execute("overlay.clip", layer, parameters={"clip": uri}))
    assert [srid_of(inputs[name]) for _process, inputs in server.sent for name in ("input", "clip")] == [3857] * 4


def test_a_selection_by_geometry_needs_a_crs() -> None:
    envelope = {"xmin": 0, "ymin": 0, "xmax": 1, "ymax": 1}
    with pytest.raises(ValueError, match="needs in_sr"):
        LayerSelection(geometry=envelope).to_inputs()
    own = {**envelope, "spatialReference": {"wkid": 3857}}
    assert "inSR" not in LayerSelection(geometry=own).to_inputs()


def test_a_second_geometry_in_another_crs_is_refused(run: Run) -> None:
    server = GpServer()
    shape = {"type": "Polygon", "coordinates": [[[0, 0], [0, 1], [1, 1], [0, 0]]]}
    feature = {"type": "Feature", "properties": {}, "geometry": shape}
    target = LayerReference.from_geojson({**in_crs(3857), "features": [feature]})

    def intersect(other: Any) -> Any:
        return run(server, lambda gp: gp.execute("geometry.intersect", target, parameters={"intersectorWkb": other}))

    lon_lat = {**feature, "crs": {"type": "name", "properties": {"name": "EPSG:4326"}}}
    with pytest.raises(ValueError, match=r"EPSG:4326.*EPSG:3857"):
        intersect(lon_lat)
    assert server.sent == []
    with pytest.raises(ValueError, match=r"EPSG:4326.*EPSG:3857"):
        intersect(feature)
    assert server.sent == []
    for same in (shape, target):
        intersect(same)
    wkb = geojson_to_base64_wkb(shape)
    assert [inputs["intersectorWkb"] for _process, inputs in server.sent] == [wkb] * 2


def test_a_raster_boundary_keeps_its_crs(run: Run) -> None:
    server = GpServer()
    shape = {"type": "Polygon", "coordinates": [[[0, 0], [0, 1], [1, 1], [0, 0]]]}
    boundary = {**in_crs(3857), "features": [{"type": "Feature", "properties": {}, "geometry": shape}]}
    raster = RasterReference.from_layer_id(7)
    run(server, lambda gp: gp.submit_raster_process("raster.clip", raster, parameters={"boundary": boundary}))
    for unnamed in (boundary["features"][0], shape):
        run(server, lambda gp, cut=unnamed: gp.submit_raster_process("raster.clip", raster, parameters={"boundary": cut}))
    sent = [inputs["plan"]["steps"][0]["inputs"].get("boundarySrid") for _process, inputs in server.sent]
    assert sent == ["3857", "4326", None]


def test_a_chain_without_matches_still_works_in_its_crs(run: Run) -> None:
    unknown = {"schemaVersion": "honua.feature-crs/v1", "state": "unknown"}
    empty = {"type": "FeatureCollection", "features": [], "honua:spatialReference": unknown}
    server = GpServer(answers={"analytics.buffer-aggregate": layer_output({"value": empty})})
    run(server, _chain)
    assert srid_of(server.sent[-1][1]["input"]) == 3857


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
