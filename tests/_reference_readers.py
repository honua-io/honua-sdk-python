"""Every way in which data enters the SDK, for one place in one coordinate system."""

from __future__ import annotations

import io
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

from honua_sdk import HonuaClient, SourceDescriptor
from honua_sdk.io import CsvReadOptions, FlatGeobufReadOptions, read_csv_features, read_flatgeobuf, read_geoparquet
from honua_sdk.models import FeatureSet

from _reference_systems import PLACES, Place, write_flatgeobuf_with_gdal, write_geoparquet_with_arrow

Reader = Callable[[Path, Place], Any]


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


def read_csv_place(folder: Path, place: Place) -> Any:
    x, y = place.xy
    return read_csv_features(io.StringIO(f"name,x,y\na,{x},{y}\n"), options=CsvReadOptions(crs=place.crs))


def ask_source(protocol: str, body: dict[str, Any], headers: dict[str, str]) -> Any:
    locator = {"service_id": "roads", "layer_id": 0, "collection_id": "roads"}
    descriptor = SourceDescriptor.from_dict({"id": "roads", "protocol": protocol, "locator": locator})
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=body, headers=headers))
    with HonuaClient("https://example.test", transport=transport) as client:
        return client.source(descriptor).query()


def geoservices_body(place: Place) -> dict[str, Any]:
    x, y = place.xy
    row = {"attributes": {"OBJECTID": 1, "name": "a"}, "geometry": {"x": x, "y": y}}
    return {"objectIdFieldName": "OBJECTID", "features": [row], "spatialReference": place.spatial_reference}


def _geoservices(folder: Path, place: Place) -> Any:
    return ask_source("geoservices-feature-service", geoservices_body(place), {})


def _feature_set(folder: Path, place: Place) -> Any:
    return FeatureSet.from_dict(geoservices_body(place))


def _ogc_page(place: Place) -> tuple[dict[str, Any], str]:
    authority = place.system.to_authority()
    x, y = place.xy
    north_first = place.system.axis_info[0].direction == "north"
    point = {"type": "Point", "coordinates": [y, x] if north_first else [x, y]}
    row = {"type": "Feature", "id": 1, "properties": {"name": "a"}, "geometry": point}
    uri = f"http://www.opengis.net/def/crs/{authority[0]}/0/{authority[1]}"
    return {"type": "FeatureCollection", "features": [row]}, uri


def _ogc(folder: Path, place: Place) -> Any:
    page, uri = _ogc_page(place)
    return ask_source("ogc-features", page, {"Content-Crs": f"<{uri}>"})


def ogc_items(folder: Path, place: Place) -> Any:
    page, uri = _ogc_page(place)
    return {**page, "coordRefSys": uri}


def geojson_2008(folder: Path, place: Place) -> Any:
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
    "csv": read_csv_place,
}
MODEL_READERS: dict[str, Reader] = {
    **FILE_READERS,
    "geoservices": _geoservices,
    "feature-set": _feature_set,
    "ogc": _ogc,
    "grpc": _grpc,
}
READERS: dict[str, Reader] = {**MODEL_READERS, "ogc-items": ogc_items, "geojson-2008": geojson_2008}
#: These name a system by its identifier, so they cannot name one that has none.
_BY_IDENTIFIER = (_ogc, ogc_items)


def from_every_place(readers: dict[str, Reader]) -> Any:
    """Give a test ``read`` and ``place``: every reader, with each place that it can state."""
    cases = [
        pytest.param(read, place, id=f"{reader_name}-{place_name}")
        for reader_name, read in readers.items()
        for place_name, place in PLACES.items()
        if read not in _BY_IDENTIFIER or place.system.to_authority() is not None
    ]
    return pytest.mark.parametrize(("read", "place"), cases)
