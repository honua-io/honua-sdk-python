"""One query gives the same rows, counts and coordinates over every protocol, or a documented refusal."""

from __future__ import annotations

import math
from collections.abc import Mapping
from itertools import combinations
from typing import Any

import pytest

from honua_sdk import HonuaCapabilityNotSupportedError, HonuaClient
from honua_sdk.errors import HonuaHttpError
from honua_sdk.protocols import CoverageRequest
from live_layers import GEOSERVICES, GRPC, ODATA, OGC, PROTOCOLS, open_layer, with_both_clients
from scripts._conformance import ConformanceTarget

pytestmark = [pytest.mark.integration, pytest.mark.conformance]

FIRST_ID = 12_000_001
LAYER_SRID = 26910
WEB_MERCATOR = 3857
CENTER = (-122.52, 37.72)
RASTER_COLLECTION = "2000"
FIELDS = ("name", "status", "zone", "note")
Rows = list[tuple[int, dict[str, Any], tuple[tuple[float, float], ...]]]


def _condition(protocol: str, sql: str) -> dict[str, Any]:
    """The option that carries *sql*, which compares with ``=``, in the filter language of the protocol."""
    if protocol == OGC:
        return {"cql_filter": sql}
    return {"where": sql.replace(" = ", " eq ").replace(" < ", " lt ").replace("objectid", "ObjectId") if protocol == ODATA else sql}


def _newest_first(protocol: str) -> str:
    return {OGC: "-objectid", ODATA: "ObjectId desc"}.get(protocol, "objectid DESC")


def _circle(vertex_count: int, radius: float = 0.004) -> list[list[float]]:
    """A closed counter-clockwise ring around the middle of the layer, in degrees."""
    x, y = CENTER
    angles = [2 * math.pi * step / vertex_count for step in range(vertex_count)]
    ring = [[round(x + radius * math.cos(angle), 5), round(y + radius * math.sin(angle), 5)] for angle in angles]
    return [*ring, ring[0]]


def _inside(protocol: str, ring: list[list[float]]) -> dict[str, Any]:
    text = "POLYGON((" + ",".join(f"{x} {y}" for x, y in ring) + "))"
    if protocol == OGC:
        return {"cql_filter": f"S_INTERSECTS(geometry,{text})"}
    if protocol == ODATA:
        return {"where": f"geo.intersects(Geometry,geography'SRID=4326;{text}')"}
    return {
        "spatial_filter": {
            "geometry": {"type": "Polygon", "coordinates": [ring]},
            "spatial_relationship": "intersects",
            "spatial_reference": 4326,
        }
    }


def _vertices(shape: Any) -> tuple[tuple[float, float], ...]:
    """The distinct vertices to 0.1 metre in a fixed order, as protocols may start and turn a ring differently."""
    if shape is None:
        return ()
    rings = [ring for part in getattr(shape, "geoms", [shape]) for ring in (part.exterior, *part.interiors)]
    digits = 6 if abs(shape.bounds[0]) <= 180 else 1
    return tuple(sorted({(round(x, digits), round(y, digits)) for ring in rings for x, y in ring.coords}))


def _rows(features: Any) -> Rows:
    return [
        (int(feature.id), {name: feature.properties[name] for name in FIELDS}, _vertices(feature.to_shapely()))
        for feature in features
    ]


def _read(target: ConformanceTarget, protocol: str, options: Mapping[str, Any]) -> Rows:
    """Read with both clients, which must agree, and return the rows."""
    results = with_both_clients(target, lambda client: open_layer(client, protocol).query(**options))
    rows, async_rows = (_rows(result.features) for result in results)
    assert rows == async_rows
    return rows


def _assert_every_pair_agrees(rows_by_protocol: Mapping[str, Rows]) -> None:
    for left, right in combinations(rows_by_protocol, 2):
        assert rows_by_protocol[left] == rows_by_protocol[right], f"{left} and {right} disagree"


def _without_shapes(rows: Rows) -> Rows:
    return [(object_id, attributes, ()) for object_id, attributes, _ in rows]


def test_offset_and_sort_select_the_same_window(conformance_target: ConformanceTarget) -> None:
    window = {"offset": 1_234, "limit": 25}
    read = {
        protocol: _without_shapes(_read(conformance_target, protocol, {**window, "order_by": _newest_first(protocol)}))
        for protocol in PROTOCOLS
    }
    last_id = FIRST_ID + 50_000 - 1
    assert [row[0] for row in read[GEOSERVICES]] == list(range(last_id - 1_234, last_id - 1_234 - 25, -1))
    _assert_every_pair_agrees(read)


@pytest.mark.parametrize("crs", [LAYER_SRID, WEB_MERCATOR, 4326])
def test_coordinates_agree_in_every_output_crs(crs: int, conformance_target: ConformanceTarget) -> None:
    read = {}
    for protocol in PROTOCOLS:
        options = {**_condition(protocol, f"objectid < {FIRST_ID + 40}"), "order_by": _newest_first(protocol)}
        if protocol != ODATA:
            options["crs"] = crs
        elif crs != LAYER_SRID:
            continue
        read[protocol] = _read(conformance_target, protocol, options)
    assert len(read[GEOSERVICES]) == 40
    assert sum(not vertices for _, _, vertices in read[GEOSERVICES]) == 2
    _assert_every_pair_agrees(read)


def test_every_field_is_returned_with_its_nulls(conformance_target: ConformanceTarget) -> None:
    read = {}
    for protocol in PROTOCOLS:
        options = {**_condition(protocol, f"objectid < {FIRST_ID + 40}"), "order_by": _newest_first(protocol)}
        read[protocol] = _without_shapes(_read(conformance_target, protocol, {**options, "fields": "*"}))
        assert read[protocol] == _without_shapes(_read(conformance_target, protocol, options))
    assert sum(attributes["note"] is None for _, attributes, _ in read[GEOSERVICES]) == 8
    _assert_every_pair_agrees(read)


def test_a_polygon_with_many_vertices_selects_the_same_rows(conformance_target: ConformanceTarget) -> None:
    ring = _circle(250)
    read = {
        protocol: sorted(_without_shapes(_read(conformance_target, protocol, _inside(protocol, ring))), key=lambda row: row[0])
        for protocol in PROTOCOLS
    }
    assert 800 < len(read[GEOSERVICES]) < 5_000
    _assert_every_pair_agrees(read)


def test_a_polygon_too_long_for_a_url_is_read_or_refused(conformance_target: ConformanceTarget) -> None:
    ring = _circle(3_000)
    read = {
        protocol: sorted(row[0] for row in _read(conformance_target, protocol, _inside(protocol, ring)))
        for protocol in (GEOSERVICES, GRPC)
    }
    assert read[GEOSERVICES] == read[GRPC] != []
    for protocol in (OGC, ODATA):
        with pytest.raises(HonuaHttpError) as refusal:
            _read(conformance_target, protocol, _inside(protocol, ring))
        assert refusal.value.status_code == 414


def test_a_selection_of_more_than_800_ids_is_read_completely(conformance_target: ConformanceTarget) -> None:
    ids = list(range(FIRST_ID, FIRST_ID + 40 * 900, 40))
    read = {
        protocol: sorted(_read(conformance_target, protocol, {"ids": ids}), key=lambda row: row[0])
        for protocol in (GEOSERVICES, GRPC)
    }
    assert [row[0] for row in read[GEOSERVICES]] == ids
    _assert_every_pair_agrees({name: _without_shapes(rows) for name, rows in read.items()})


@pytest.mark.parametrize(
    ("protocol", "options"),
    [(OGC, {"ids": [FIRST_ID]}), (ODATA, {"ids": [FIRST_ID]}), (ODATA, {"crs": WEB_MERCATOR}), (GRPC, {"cql_filter": "zone = 1"}),
     (OGC, {"include_geometry": False}), (ODATA, {"bbox": (-123, 37, -122, 38)}), (GEOSERVICES, {"cql_filter": "zone = 1"})],
    ids=lambda value: value if isinstance(value, str) else "-".join(value),
)
def test_an_option_a_protocol_cannot_honour_is_refused(
    protocol: str, options: dict[str, Any], conformance_target: ConformanceTarget
) -> None:
    with HonuaClient(conformance_target.base_url, api_key=conformance_target.api_key) as client:
        with pytest.raises(HonuaCapabilityNotSupportedError):
            open_layer(client, protocol).query(**options)


def _mercator(longitude: float, latitude: float) -> tuple[float, float]:
    radius = 6378137.0
    return radius * math.radians(longitude), radius * math.log(math.tan(math.pi / 4 + math.radians(latitude) / 2))


def test_a_projected_coverage_window_is_the_geographic_one(conformance_target: ConformanceTarget) -> None:
    west, south, east, north = -122.48, 37.71, -122.42, 37.77
    requests = {
        "geographic": CoverageRequest(bbox=(west, south, east, north)),
        "projected": CoverageRequest(
            bbox=(*_mercator(west, south), *_mercator(east, north)), bbox_crs="http://www.opengis.net/def/crs/EPSG/0/3857"
        ),
    }
    windows = {}
    for name, request in requests.items():
        for result in with_both_clients(
            conformance_target, lambda client, request=request: client.ogc_coverages().get_coverage(RASTER_COLLECTION, request)
        ):
            windows.setdefault(name, []).append(result.to_xarray())
    geographic, *others = windows["geographic"] + windows["projected"]
    assert geographic.size > 0
    for window in others:
        assert window.shape == geographic.shape
        assert (window.values == geographic.values).all()
