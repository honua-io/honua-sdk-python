"""Bounding boxes reach every protocol with the exact coordinates the caller gave."""

from __future__ import annotations

import json
import random
import struct
from collections.abc import Callable
from decimal import Decimal
from typing import Any

import httpx
import pytest
from honua_admin import LayerExportRequest
from honua_admin._transfer_codec import build_layer_export_path_and_params
from honua_sdk import HonuaClient
from honua_sdk._endpoints import build_export_map_request
from honua_sdk._geoprocessing_models import LayerSelection
from honua_sdk._query import feature_server_extra_params
from honua_sdk.models import FeatureQuery, Query, SourceDescriptor
from honua_sdk._ogc_features_helpers import ogc_items_params as _items_params
from honua_sdk.protocols import CoverageRequest, WcsGetCoverageRequest
from honua_sdk.protocols._base import _ogc_records_params
from honua_sdk.protocols._coverage_query import build_ogc_coverage_query, build_wcs_get_coverage_query
from honua_sdk.protocols._geoservices_image import export_image_params
from honua_sdk.realtime import SubscriptionFilter

Box = tuple[float, float, float, float]


def _wms_bbox(bbox: Any, crs: str = "EPSG:3857") -> str:
    sent: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request.url.params["bbox"])
        return httpx.Response(200, content=b"image")

    with HonuaClient("https://example.test", transport=httpx.MockTransport(handler)) as client:
        client.wms("roads").map(layers=["roads"], bbox=bbox, width=64, height=64, crs=crs)
    return sent[0]


def _admin_export_bbox(bbox: Any) -> str:
    request = LayerExportRequest(service_name="roads", layer_index=0, format="csv", bbox=bbox)
    return build_layer_export_path_and_params(request)[1]["bbox"]


SENDERS: dict[str, Callable[[Any], str]] = {
    "coverage": lambda bbox: build_ogc_coverage_query(CoverageRequest(bbox=bbox))[0]["bbox"],
    "wcs": lambda bbox: build_wcs_get_coverage_query("c", WcsGetCoverageRequest(bbox=bbox))[0]["BBOX"],
    "wms": _wms_bbox,
    "image export": lambda bbox: export_image_params(bbox)["bbox"],
    "map export": lambda bbox: build_export_map_request("roads", bbox).params["bbox"],  # type: ignore[index]
    "ogc features": lambda bbox: _items_params(bbox=bbox)["bbox"],
    "ogc records": lambda bbox: _ogc_records_params(bbox=bbox)["bbox"],
    "geoprocessing": lambda bbox: LayerSelection(bbox=bbox).to_inputs()["geometry"],
    "feature stream": lambda bbox: SubscriptionFilter(bbox=bbox).to_query_params()["bbox"],
    "admin export": _admin_export_bbox,
}


@pytest.mark.parametrize("send", SENDERS.values(), ids=SENDERS.keys())
@pytest.mark.parametrize(
    "bbox",
    [
        (-17480123, 2341987, -17479123, 2342987),
        (1234567.0, 2289761.0, 1234568.0, 2300000.0),
        (0.00000123, 1e-7, 0.1 + 0.2, 1e16),
    ],
)
def test_every_protocol_sends_the_exact_box(send: Callable[[Any], str], bbox: Box) -> None:
    text = send(bbox)
    assert tuple(float(part) for part in text.split(",")) == bbox
    assert "e" not in text.lower()


@pytest.mark.parametrize("send", SENDERS.values(), ids=SENDERS.keys())
@pytest.mark.parametrize(
    "bbox",
    [
        (float("nan"), 0.0, 1.0, 1.0),
        (0.0, 0.0, float("inf"), 1.0),
        (10.0, 0.0, 5.0, 1.0),
        (0.0, 2.0, 1.0, 1.0),
        (0.0, 0.0, 1.0),
    ],
)
def test_every_protocol_rejects_an_unusable_box(send: Callable[[Any], str], bbox: Any) -> None:
    with pytest.raises(ValueError, match="bbox|BBOX"):
        send(bbox)


def test_any_pair_of_finite_numbers_reads_back_exactly() -> None:
    generator = random.Random(540)  # noqa: S311 -- reproducible test values
    checked = 0
    while checked < 2_000:
        low, high = sorted(struct.unpack("<2d", generator.randbytes(16)))
        if not Decimal(low).is_finite() or not Decimal(high).is_finite():
            continue
        text = _items_params(bbox=(low, low, high, high))["bbox"]
        assert [float(part) for part in text.split(",")] == [low, low, high, high]
        assert "e" not in text.lower()
        checked += 1


def test_text_boxes_are_validated_and_keep_every_digit() -> None:
    assert _items_params(bbox=" 1.23e6, 0, 1230000.123456789012345678, 1")["bbox"] == (
        "1230000,0,1230000.123456789012345678,1"
    )
    for bad in ("", "0,0,1", "0,0,nan,1", "0,0,east,1", "5,0,1,1"):
        with pytest.raises(ValueError, match="bbox"):
            _items_params(bbox=bad)


def test_non_numeric_coordinates_are_rejected() -> None:
    for bad in ((True, 0, 1, 1), (None, 0, 1, 1), (0, 0, 10**400, 1), b"1234"):
        with pytest.raises(ValueError, match="numbers"):
            _items_params(bbox=bad)  # type: ignore[arg-type]


def test_box_crossing_the_antimeridian_is_sent_as_written() -> None:
    assert _items_params(bbox=(170, -20, -170, -10))["bbox"] == "170,-20,-170,-10"


def test_map_box_crosses_the_antimeridian_on_the_axis_that_holds_longitude() -> None:
    for latitude_first in ("EPSG:4326", "urn:ogc:def:crs:EPSG::4326", "http://www.opengis.net/def/crs/EPSG/0/4326"):
        assert _wms_bbox((10, 170, 20, -170), latitude_first) == "10,170,20,-170"
    for longitude_first in ("CRS:84", "http://www.opengis.net/def/crs/OGC/1.3/CRS84"):
        assert _wms_bbox((170, 10, -170, 20), longitude_first) == "170,10,-170,20"
    with pytest.raises(ValueError, match="lower bounds"):
        _wms_bbox((10, 0, -10, 10), "EPSG:4326")


def test_three_dimensional_box_is_ordered_corner_by_corner() -> None:
    assert _items_params(bbox=(-1, -2, -3, 1, 2, 3))["bbox"] == "-1,-2,-3,1,2,3"
    with pytest.raises(ValueError, match="lower bounds"):
        _items_params(bbox=(-1, -2, 3, 1, 2, -3))
    with pytest.raises(ValueError, match="4 values"):
        build_ogc_coverage_query(CoverageRequest(bbox=(-1, -2, -3, 1, 2, 3)))  # type: ignore[arg-type]


def test_feature_service_envelopes_validate_the_box() -> None:
    envelope = json.loads(feature_server_extra_params(FeatureQuery("roads", bbox="1234567,1,1234568,2"))["geometry"])
    assert (envelope["xmin"], envelope["xmax"]) == (1234567, 1234568)
    with pytest.raises(ValueError, match="lower bounds"):
        feature_server_extra_params(FeatureQuery("roads", bbox=(5, 0, 1, 1)))


def test_grpc_envelope_validates_the_box() -> None:
    pytest.importorskip("grpc")
    from honua_sdk._source_grpc import _build_grpc_request

    descriptor = SourceDescriptor(id="roads", protocol="grpc")
    request = _build_grpc_request(descriptor, Query(bbox=(1234567, 1, 1234568, 2)), limit=0)
    assert request.spatial_filter.geometry == {"xmin": 1234567, "ymin": 1, "xmax": 1234568, "ymax": 2}
    with pytest.raises(ValueError, match="lower bounds"):
        _build_grpc_request(descriptor, Query(bbox=(5, 0, 1, 1)), limit=0)
