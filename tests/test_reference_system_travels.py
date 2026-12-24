"""The coordinate system that the data states stays with it through every reader, conversion and writer."""

from __future__ import annotations

import io
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

from honua_sdk import HonuaClient, HonuaError, Result, SourceDescriptor
from honua_sdk._geojson_crs import crs_from_geojson
from honua_sdk.io import (
    CsvReadOptions,
    CsvWriteOptions,
    FlatGeobufReadOptions,
    FlatGeobufWriteOptions,
    read_csv_features,
    read_flatgeobuf,
    read_geoparquet,
    write_csv_features,
    write_flatgeobuf,
)
from honua_sdk.models import FeatureSet, LayerSchema, QueryFeature
from honua_sdk.realtime import FeatureStreamLayerCapability

from _reference_systems import (
    PLACES,
    Place,
    every_place,
    pyproj,
    read_with_gdal,
    shapely,
    write_flatgeobuf_with_gdal,
    write_geoparquet_with_arrow,
)

from honua_sdk.geopandas import (
    features_to_geodataframe,
    geodataframe_to_geojson,
    ogc_features_to_geodataframe,
    result_to_geodataframe,
    to_geodataframe,
    typed_features_to_geodataframe,
)

Reader = Callable[[Path, Place], Any]
BACKENDS = ("pyogrio", "fiona")


def _flatgeobuf(backend: str) -> Reader:
    def read(folder: Path, place: Place) -> Any:
        pytest.importorskip(backend)
        path = write_flatgeobuf_with_gdal(folder / "in.fgb", place)
        return read_flatgeobuf(path, options=FlatGeobufReadOptions(backend=backend))  # type: ignore[arg-type]

    return read


def _geoparquet(folder: Path, place: Place) -> Any:
    return read_geoparquet(write_geoparquet_with_arrow(folder / "in.parquet", place))


def _geoparquet_bytes(folder: Path, place: Place) -> Any:
    return read_geoparquet(write_geoparquet_with_arrow(folder / "in.parquet", place).read_bytes())


def _csv(folder: Path, place: Place) -> Any:
    x, y = place.xy
    return read_csv_features(io.StringIO(f"name,x,y\na,{x},{y}\n"), options=CsvReadOptions(crs=place.crs))


def _ask(protocol: str, body: dict[str, Any], headers: dict[str, str]) -> Any:
    locator = {"service_id": "roads", "layer_id": 0, "collection_id": "roads"}
    descriptor = SourceDescriptor.from_dict({"id": "roads", "protocol": protocol, "locator": locator})
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=body, headers=headers))
    with HonuaClient("https://example.test", transport=transport) as client:
        return client.source(descriptor).query()


def _geoservices_body(place: Place) -> dict[str, Any]:
    x, y = place.xy
    row = {"attributes": {"OBJECTID": 1, "name": "a"}, "geometry": {"x": x, "y": y}}
    return {"objectIdFieldName": "OBJECTID", "features": [row], "spatialReference": place.spatial_reference}


def _geoservices(folder: Path, place: Place) -> Any:
    return _ask("geoservices-feature-service", _geoservices_body(place), {})


def _feature_set(folder: Path, place: Place) -> Any:
    return FeatureSet.from_dict(_geoservices_body(place))


def _ogc_page(place: Place) -> tuple[dict[str, Any], str]:
    authority = place.system.to_authority()
    if authority is None:
        pytest.skip("OGC API Features names a system by its identifier")
    x, y = place.xy
    north_first = place.system.axis_info[0].direction == "north"
    point = {"type": "Point", "coordinates": [y, x] if north_first else [x, y]}
    row = {"type": "Feature", "id": 1, "properties": {"name": "a"}, "geometry": point}
    uri = f"http://www.opengis.net/def/crs/{authority[0]}/0/{authority[1]}"
    return {"type": "FeatureCollection", "features": [row]}, uri


def _ogc(folder: Path, place: Place) -> Any:
    page, uri = _ogc_page(place)
    return _ask("ogc-features", page, {"Content-Crs": f"<{uri}>"})


def _ogc_items(folder: Path, place: Place) -> Any:
    page, uri = _ogc_page(place)
    return {**page, "coordRefSys": uri}


def _geojson_2008(folder: Path, place: Place) -> Any:
    x, y = place.xy
    row = {"type": "Feature", "properties": {"name": "a"}, "geometry": {"type": "Point", "coordinates": [x, y]}}
    crs = {"type": "name", "properties": {"name": place.crs}}
    return {"type": "FeatureCollection", "crs": crs, "features": [row]}


def _grpc(folder: Path, place: Place) -> Any:
    pytest.importorskip("grpc")
    from honua_sdk._source_grpc_pages import _result_from_grpc_response
    from honua_sdk.grpc import Feature, QueryFeaturesResponse, SpatialReference
    from honua_sdk.models import Query

    x, y = place.xy
    row = Feature(id=1, attributes={"name": "a"}, geometry={"x": x, "y": y})
    response = QueryFeaturesResponse(features=(row,), spatial_reference=SpatialReference(**place.spatial_reference))
    descriptor = SourceDescriptor.from_dict({"id": "roads", "protocol": "grpc", "locator": {"service_id": "roads"}})
    return _result_from_grpc_response(response, descriptor, Query())


FILE_READERS: dict[str, Reader] = {
    "flatgeobuf-pyogrio": _flatgeobuf("pyogrio"),
    "flatgeobuf-fiona": _flatgeobuf("fiona"),
    "geoparquet": _geoparquet,
    "geoparquet-bytes": _geoparquet_bytes,
    "csv": _csv,
}
MODEL_READERS: dict[str, Reader] = {
    **FILE_READERS,
    "geoservices": _geoservices,
    "feature-set": _feature_set,
    "ogc": _ogc,
    "grpc": _grpc,
}
READERS: dict[str, Reader] = {**MODEL_READERS, "ogc-items": _ogc_items, "geojson-2008": _geojson_2008}


def _params(readers: dict[str, Reader]) -> Any:
    return pytest.mark.parametrize("read", readers.values(), ids=readers.keys())


@every_place
@_params(MODEL_READERS)
def test_a_frame_of_what_was_read(read: Reader, place: Place, tmp_path: Path) -> None:
    data = read(tmp_path, place)

    frames = [result_to_geodataframe(data), to_geodataframe(data), typed_features_to_geodataframe(data.features)]
    if isinstance(data, Result):
        frames += [data.to_geodataframe(), data.to_geodataframe(source="features")]

    for frame in frames:
        place.assert_is_at(frame.crs, frame.geometry[0])


@every_place
@_params(MODEL_READERS)
def test_an_arrow_table_of_what_was_read(read: Reader, place: Place, tmp_path: Path) -> None:
    pytest.importorskip("pyarrow")
    geopandas = pytest.importorskip("geopandas")
    from honua_sdk.arrow import result_to_arrow

    table = result_to_arrow(read(tmp_path, place))

    for frame in (geopandas.GeoDataFrame.from_arrow(table), to_geodataframe(table)):
        place.assert_is_at(frame.crs, frame.geometry[0])


@every_place
@_params(READERS)
def test_a_flatgeobuf_file_of_what_was_read(read: Reader, place: Place, tmp_path: Path) -> None:
    data = read(tmp_path, place)
    sources = [data] if isinstance(data, dict) else [data, list(data.features)]

    for backend in BACKENDS:
        pytest.importorskip(backend)
        for source in sources:
            write_flatgeobuf(source, tmp_path / "out.fgb", options=FlatGeobufWriteOptions(backend=backend))  # type: ignore[arg-type]
            place.assert_is_at(*read_with_gdal(tmp_path / "out.fgb"))


@every_place
@_params(READERS)
def test_a_csv_file_holds_x_then_y(read: Reader, place: Place, tmp_path: Path) -> None:
    data = read(tmp_path, place)
    text, columns = io.StringIO(), io.StringIO()

    write_csv_features(data, text)
    write_csv_features(data, columns, options=CsvWriteOptions(geometry_mode="latlon", lat_column="y", lon_column="x"))

    point = shapely.from_wkt(text.getvalue().splitlines()[1].rpartition(",")[2])
    assert (point.x, point.y) == pytest.approx(place.xy, abs=1e-5)
    x, y = columns.getvalue().splitlines()[1].split(",")[-2:]
    assert (float(x), float(y)) == pytest.approx(place.xy, abs=1e-5)


@every_place
def test_a_frame_of_a_raw_response(place: Place, tmp_path: Path) -> None:
    frames = [features_to_geodataframe(_geoservices_body(place))]
    if place.system.to_authority() is not None:
        frames += [ogc_features_to_geodataframe(_ogc_items(tmp_path, place))]
    frames += [to_geodataframe(_geojson_2008(tmp_path, place))]

    for frame in frames:
        place.assert_is_at(frame.crs, frame.geometry[0])


@pytest.mark.parametrize("read", ["pyogrio", "fiona", "geoparquet", "csv"])
def test_a_file_without_a_system_is_not_given_one(read: str, tmp_path: Path) -> None:
    if read == "geoparquet":
        result = read_geoparquet(write_geoparquet_with_arrow(tmp_path / "in.parquet", None))
    elif read == "csv":
        result = read_csv_features(io.StringIO("x,y\n500000,4200000\n"))
    else:
        pytest.importorskip(read)
        path = write_flatgeobuf_with_gdal(tmp_path / "in.fgb", None)
        result = read_flatgeobuf(path, options=FlatGeobufReadOptions(backend=read))  # type: ignore[arg-type]

    assert result.raw["crs"] is None
    assert result.to_geodataframe().crs is None
    assert typed_features_to_geodataframe(result.features).crs is None
    for backend in BACKENDS:
        pytest.importorskip(backend)
        write_flatgeobuf(result, tmp_path / "out.fgb", options=FlatGeobufWriteOptions(backend=backend))  # type: ignore[arg-type]
        assert read_with_gdal(tmp_path / "out.fgb")[0] is None


def test_an_empty_file_keeps_its_system(tmp_path: Path) -> None:
    path = write_flatgeobuf_with_gdal(tmp_path / "in.fgb", PLACES["false-easting"])
    result = read_flatgeobuf(path, options=FlatGeobufReadOptions(where="name = 'none'"))

    assert result.features == ()
    assert result.to_geodataframe().crs == "EPSG:32610"


@pytest.mark.parametrize(
    ("text", "crs"),
    [
        ("lat,lon\n37.75,-122.5\n", "EPSG:4326"),
        ('wkt\n"SRID=32610;POINT (500000 4200000)"\n', "EPSG:32610"),
        ('wkt\n"SRID=0;POINT (500000 4200000)"\n', None),
        ('wkt\n"POINT (500000 4200000)"\n', None),
    ],
)
def test_a_csv_file_states_its_system_by_srid_or_by_column_name(text: str, crs: str | None) -> None:
    result = read_csv_features(io.StringIO(text))

    assert result.raw["crs"] == crs
    assert result.to_geodataframe().crs == (None if crs is None else pyproj.CRS(crs))


def test_a_csv_file_with_different_srids_is_refused() -> None:
    with pytest.raises(ValueError, match="different SRIDs"):
        read_csv_features(io.StringIO('wkt\n"SRID=32610;POINT (1 2)"\n"SRID=4326;POINT (1 2)"\n'))


def test_projected_coordinates_are_not_written_as_latitude_and_longitude(tmp_path: Path) -> None:
    result = _csv(tmp_path, PLACES["false-easting"])
    target = tmp_path / "out.csv"

    with pytest.raises(ValueError, match="not latitude and longitude"):
        write_csv_features(result, target, options=CsvWriteOptions(geometry_mode="latlon"))
    assert not target.exists()


def test_features_in_different_systems_do_not_share_a_label(tmp_path: Path) -> None:
    mixed = [_csv(tmp_path, PLACES[name]).features[0] for name in ("false-easting", "north-first")]

    with pytest.raises(ValueError, match="EPSG:2193, EPSG:32610"):
        write_flatgeobuf(mixed, tmp_path / "out.fgb")
    with pytest.raises(ValueError, match="different coordinate systems"):
        typed_features_to_geodataframe(mixed)


def test_the_caller_names_a_system_that_the_features_do_not_state(tmp_path: Path) -> None:
    point = {"type": "Point", "coordinates": [500_000.0, 4_200_000.0]}
    features = [QueryFeature(id=1, properties={}, geometry=point)]

    write_flatgeobuf(features, tmp_path / "out.fgb", options=FlatGeobufWriteOptions(crs="EPSG:32610"))

    assert read_with_gdal(tmp_path / "out.fgb")[0] == "EPSG:32610"
    assert typed_features_to_geodataframe(features, crs=pyproj.CRS(32610)).crs == "EPSG:32610"


@pytest.mark.parametrize("protocol", ["geoservices-feature-service", "ogc-features"])
def test_a_requested_system_that_the_response_does_not_state_is_unknown(protocol: str) -> None:
    geometry = {"x": 1.0, "y": 2.0} if protocol != "ogc-features" else {"type": "Point", "coordinates": [1.0, 2.0]}
    row = {"type": "Feature", "id": 1, "properties": {}, "attributes": {"OBJECTID": 1}, "geometry": geometry}
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"features": [row]}))
    locator = {"service_id": "roads", "layer_id": 0, "collection_id": "roads"}
    descriptor = SourceDescriptor.from_dict({"id": "roads", "protocol": protocol, "locator": locator})
    with HonuaClient("https://example.test", transport=transport) as client:
        result = client.source(descriptor).query(crs=3857)
        streamed = list(client.source(descriptor).stream(crs=3857))

    assert result.to_geodataframe().crs is None
    assert typed_features_to_geodataframe(result.features).crs is None
    assert typed_features_to_geodataframe(streamed).crs is None


def test_a_null_crs_member_means_that_the_system_is_unknown() -> None:
    point = {"type": "Point", "coordinates": [1.0, 2.0]}
    page = {"type": "FeatureCollection", "crs": None, "features": [{"type": "Feature", "geometry": point}]}
    assert ogc_features_to_geodataframe(page).crs is None


def test_a_system_that_no_registry_knows_names_the_remedy() -> None:
    row = {"attributes": {}, "geometry": {"x": 1.0, "y": 2.0}}
    response = {"features": [row], "spatialReference": {"wkid": 2_000_000}}
    result = FeatureSet.from_dict(response)

    for convert in (features_to_geodataframe, lambda _: result_to_geodataframe(result)):
        with pytest.raises(HonuaError, match="crs argument"):
            convert(response)
    assert to_geodataframe(result, crs=3857).crs == "EPSG:3857"
    assert to_geodataframe(response, source="features", crs=3857).crs == "EPSG:3857"


def test_a_frame_without_a_system_says_so_in_geojson(tmp_path: Path) -> None:
    frame = read_csv_features(io.StringIO("x,y\n500000,4200000\n")).to_geodataframe()

    collection = geodataframe_to_geojson(frame)

    assert collection["honua:spatialReference"] == {"schemaVersion": "honua.feature-crs/v1", "state": "unknown"}
    assert to_geodataframe(collection).crs is None
    assert "honua:spatialReference" not in geodataframe_to_geojson(frame.set_crs(32610))


@pytest.mark.parametrize(("srid", "name"), [(102008, "ESRI:102008"), (3857, "EPSG:3857")])
def test_a_layer_card_names_the_authority_of_the_code(srid: int, name: str) -> None:
    schema = LayerSchema.from_metadata({"id": 0, "name": "roads", "spatialReference": {"wkid": srid}})
    assert name in schema._repr_html_()


def test_a_stream_capability_without_a_system_has_none() -> None:
    assert FeatureStreamLayerCapability.from_dict({"layerId": 1}).crs is None
    assert FeatureStreamLayerCapability.from_dict({"layerId": 1, "crs": "EPSG:3857"}).crs == "EPSG:3857"


@pytest.mark.parametrize("protocol", ["ogc-features", "stac"])
@pytest.mark.parametrize("member", ["crs", "honua:spatialReference"])
def test_the_system_that_a_page_states_counts_for_its_features(protocol: str, member: str, tmp_path: Path) -> None:
    place = PLACES["false-easting"]
    known = {"schemaVersion": "honua.feature-crs/v1", "state": "known", "srid": 32610}
    page = _geojson_2008(tmp_path, place)
    if member != "crs":
        del page["crs"]
        page[member] = known
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=page))
    descriptor = SourceDescriptor.from_dict(
        {"id": "roads", "protocol": protocol, "locator": {"collection_id": "roads"}}
    )
    with HonuaClient("https://example.test", transport=transport) as client:
        result = client.source(descriptor).query()
        streamed = list(client.source(descriptor).stream())

    for frame in (result.to_geodataframe(), typed_features_to_geodataframe(streamed)):
        place.assert_is_at(frame.crs, frame.geometry[0])
    write_flatgeobuf(result, tmp_path / "out.fgb")
    place.assert_is_at(*read_with_gdal(tmp_path / "out.fgb"))


def test_a_result_with_rows_in_different_systems_is_refused(tmp_path: Path) -> None:
    names = [{"type": "name", "properties": {"name": name}} for name in ("EPSG:3857", "EPSG:4326")]
    rows = [
        {"ObjectId": index, "Geometry": {"type": "Point", "coordinates": [1.0, 2.0], "crs": crs}}
        for index, crs in enumerate(names, start=1)
    ]
    result = _ask("odata", {"value": rows}, {})

    with pytest.raises(ValueError, match="different coordinate systems"):
        write_flatgeobuf(result, tmp_path / "out.fgb")


def test_features_without_geometry_keep_the_system_that_they_state() -> None:
    feature = QueryFeature(id=1, properties={}, geometry=None, spatial_reference={"wkid": 2193})
    assert typed_features_to_geodataframe([feature]).crs == "EPSG:2193"


def test_a_system_without_a_named_datum_is_not_given_the_code_of_a_similar_one(tmp_path: Path) -> None:
    airy = "+proj=tmerc +lat_0=49 +lon_0=-2 +k=0.9996012717 +x_0=400000 +y_0=-100000 +ellps=airy +units=m +no_defs"
    result = read_geoparquet(write_geoparquet_with_arrow(tmp_path / "in.parquet", Place(airy, -1.0, 52.0)))

    assert result.to_geodataframe().crs.to_epsg(min_confidence=100) is None
    assert result.to_geodataframe().crs.equals(pyproj.CRS(airy))


@pytest.mark.parametrize("name", ["EPSG:" + ":" * 40 + "x", "a:" * 400 + "x", "EPSG:" + "1." * 400 + "x"])
def test_a_strange_name_of_a_system_is_read_quickly(name: str) -> None:
    started = time.perf_counter()
    assert crs_from_geojson({"crs": {"type": "name", "properties": {"name": name}}}) == name
    assert time.perf_counter() - started < 1
