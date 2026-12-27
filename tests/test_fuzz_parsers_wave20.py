"""Deterministic regression and seeded fuzz tests for SDK parsers and codecs."""

from __future__ import annotations

import json
import math
import random
import struct
from dataclasses import replace
from decimal import Decimal
from typing import Any

import pytest

from honua_sdk import _arguments, _bbox, _http, _portal_urls, _rings, _wkb
from honua_sdk._cog_georeference import int_tuple
from honua_sdk._cog_models import CogMetadata, CogOverviewLevel
from honua_sdk._cog_tiff import parse_ifd_chain
from honua_sdk._cog_window import plan_window_read
from honua_sdk.errors import HonuaCogError, HonuaInvalidArgumentError
from honua_sdk.geofence import geometry_to_wkt
from honua_sdk.io._wkt import compute_extent, geojson_to_wkt, wkt_to_geojson
from honua_sdk.protocols import _printing_codec, _scene_package_parser, _temporal_codec
from honua_sdk.protocols._printing_models import HonuaPrintingError
from honua_sdk.protocols._scene_models import HonuaScenePackageError
from honua_sdk.protocols._temporal_models import HonuaTemporalError

_SEED = 20261226


def _sample_cog_metadata() -> CogMetadata:
    return CogMetadata(
        width=16,
        height=16,
        tile_width=8,
        tile_height=8,
        band_count=1,
        bits_per_sample=32,
        sample_format=3,
        pixel_type="float32",
        compression="DEFLATE",
        predictor=1,
        photometric=1,
        planar_configuration=1,
        srid=4326,
        geo_transform=(0.0, 1.0, 0.0, 16.0, 0.0, -1.0),
        bounds=(0.0, 0.0, 16.0, 16.0),
        nodata="nan",
        overviews=(
            CogOverviewLevel(
                index=0,
                width=16,
                height=16,
                tile_width=8,
                tile_height=8,
                tile_offsets=(0, 10, 20, 30),
                tile_byte_counts=(10, 10, 10, 10),
            ),
        ),
    )


def test_wkt_rejects_nonfinite_coordinates_and_deep_nesting() -> None:
    for bad in ("POINT (nan inf)", "POINT (-inf 1)", "LINESTRING (0 0, 1 nan)"):
        with pytest.raises(ValueError, match="finite"):
            wkt_to_geojson(bad)

    deep_wkt = "GEOMETRYCOLLECTION (" * 80 + "POINT (1 2)" + ")" * 80
    with pytest.raises(ValueError, match="nesting depth"):
        wkt_to_geojson(deep_wkt)

    deep_geojson: dict[str, Any] = {"type": "Point", "coordinates": [1.0, 2.0]}
    for _ in range(80):
        deep_geojson = {"type": "GeometryCollection", "geometries": [deep_geojson]}
    with pytest.raises(ValueError, match="nesting depth"):
        geojson_to_wkt(deep_geojson)
    with pytest.raises(ValueError, match="nesting depth"):
        compute_extent([deep_geojson])


def test_bbox_rejects_extreme_decimal_exponents_and_normalizes_zero() -> None:
    for bad in ("1e-99999999,0,1,1", "1e99999999,0,1,1", "0e-99999999,0,1,1", "sNaN,0,1,1"):
        with pytest.raises(HonuaInvalidArgumentError, match="finite numbers"):
            _bbox.format_bbox(bad)

    with pytest.raises(HonuaInvalidArgumentError, match="bounded finite"):
        _bbox.format_coordinate(Decimal("1e-99999999"))
    assert _bbox.format_coordinate(Decimal("0.0")) == "0.0"
    assert _bbox.format_coordinate(Decimal("0.000")) == "0.000"
    assert _bbox.parse_bbox("0.000,0,1,1") == (Decimal(0), Decimal(0), Decimal(1), Decimal(1))


def test_wkb_rejects_int_overflow_and_deep_nesting() -> None:
    with pytest.raises(_wkb.WkbEncodingError):
        _wkb.geojson_to_wkb({"type": "Point", "coordinates": [10**400, 0]})

    deep: dict[str, Any] = {"type": "Point", "coordinates": [1.0, 2.0]}
    for _ in range(80):
        deep = {"type": "GeometryCollection", "geometries": [deep]}
    with pytest.raises(_wkb.WkbEncodingError, match="nesting depth"):
        _wkb.geojson_to_wkb(deep)


def test_group_rings_rejects_nonfinite_and_overflowing_rings() -> None:
    with pytest.raises(ValueError, match="finite"):
        _rings.group_rings([[[0, 0], [math.inf, 0], [10, 10], [0, 0]], [[1, 1], [2, 1], [2, 2], [1, 1]]])

    huge = [
        [[1e150, 25.0], [-1e308, 1e308], [1e308, -1e308], [1e150, 25.0]],
        [[1e150, 1e150], [-38.0, 1e150], [1e150, -1e308], [1e150, 1e150]],
    ]
    with pytest.raises(ValueError, match="overflows"):
        _rings.group_rings(huge)


def test_portal_urls_reject_malformed_ipv6_and_ports() -> None:
    with pytest.raises(HonuaInvalidArgumentError, match="malformed"):
        _portal_urls._split_portal_urls("http://[invalid")
    with pytest.raises(ValueError, match="malformed"):
        _portal_urls.resolve_feature_service_url("http://[invalid")
    with pytest.raises(ValueError, match="invalid port"):
        _portal_urls.resolve_feature_service_url("http://example.com:99999/rest/services/a/FeatureServer/0")
    with pytest.raises(ValueError, match="valid port"):
        _portal_urls.resolve_feature_service_url("http://example.com:0/rest/services/a/FeatureServer/0")


def test_cog_tiff_georef_and_window_reject_invalid_tags_and_extents() -> None:
    nan_width = (
        struct.pack("<2sHIH", b"II", 42, 8, 4)
        + struct.pack("<HHIf", 256, 11, 1, math.inf)
        + struct.pack("<HHII", 257, 4, 1, 16)
        + struct.pack("<HHII", 322, 4, 1, 16)
        + struct.pack("<HHII", 323, 4, 1, 16)
        + struct.pack("<I", 0)
    )
    with pytest.raises(HonuaCogError):
        parse_ifd_chain(nan_width)

    bad_jpeg_tables = (
        struct.pack("<2sHIH", b"II", 42, 8, 5)
        + struct.pack("<HHII", 256, 4, 1, 16)
        + struct.pack("<HHII", 257, 4, 1, 16)
        + struct.pack("<HHII", 322, 4, 1, 16)
        + struct.pack("<HHII", 323, 4, 1, 16)
        + struct.pack("<HHII", 347, 3, 2, 0x01000100)
        + struct.pack("<I", 0)
    )
    with pytest.raises(HonuaCogError, match="JPEGTables"):
        parse_ifd_chain(bad_jpeg_tables)

    assert int_tuple({34735: (1, math.nan, math.inf, True, 2.0)}, 34735) == (1, 2)

    meta = _sample_cog_metadata()
    for bbox, out_size in (
        ((math.nan, 0.0, 16.0, 16.0), (4, 4)),
        ((0.0, 0.0, math.inf, 16.0), (4, 4)),
        ((-1e308, -1e308, 1e308, 1e308), (4, 4)),
        ((0.0, 0.0, 16.0, 16.0), (0, 4)),
    ):
        with pytest.raises(ValueError):
            plan_window_read(meta, bbox, out_size)
    # Overflowing pixel grid subtraction also fails cleanly.
    shifted = replace(meta, geo_transform=(-1e308, 1.0, 0.0, 16.0, 0.0, -1.0))
    with pytest.raises(ValueError, match="overflows"):
        plan_window_read(shifted, (1e308, 0.0, 1e308, 16.0), (4, 4))


def test_grpc_web_timeout_rejects_nonfinite_and_handles_huge_finite() -> None:
    pytest.importorskip("grpc")
    from honua_sdk.grpc._web import _grpc_timeout

    for bad in (math.nan, math.inf, -math.inf):
        with pytest.raises(ValueError, match="finite"):
            _grpc_timeout(bad)
    assert _grpc_timeout(1e308) == "99999999S"
    assert _grpc_timeout(-1e308) == "1m"


def test_scene_manifest_printing_temporal_geofence_and_surrogates() -> None:
    with pytest.raises(HonuaScenePackageError, match="UTF-8"):
        _scene_package_parser.parse_scene_package_manifest(b"\xff\xfe\xfd")
    with pytest.raises(HonuaScenePackageError, match="malformed|did not contain an object"):
        _scene_package_parser.parse_scene_package_manifest("[" * 1000 + "]" * 1000)

    for raw_val in (
        [{"layoutTemplate": "A4", "pageSize": ["bad", "x"], "webMapFrameSize": [1, 1]}],
        [{"layoutTemplate": "A4", "pageSize": [None, 1], "webMapFrameSize": [1, 1]}],
        [{"layoutTemplate": "A4", "pageSize": [10**400, 1], "webMapFrameSize": [1, 1]}],
        [{"layoutTemplate": "A4", "pageSize": [math.nan, 1], "webMapFrameSize": [1, 1]}],
    ):
        with pytest.raises(HonuaPrintingError):
            _printing_codec.parse_layout_templates({"results": [{"paramName": "Output_JSON", "value": raw_val}]})

    with pytest.raises(HonuaPrintingError, match="valid JSON"):
        _printing_codec.parse_layout_templates(
            {"results": [{"paramName": "Output_JSON", "value": "[" * 10000 + "]" * 10000}]}
        )
    with pytest.raises(HonuaPrintingError):
        _printing_codec.parse_layout_templates(
            {"results": [{"paramName": "Output_JSON", "value": "{bad"}]}
        )

    for fn in (
        _temporal_codec.parse_capability,
        _temporal_codec.parse_as_of,
        _temporal_codec.parse_diff,
        _temporal_codec.parse_timeline,
        _temporal_codec.parse_rollback_plan,
        _temporal_codec.parse_rollback_job,
    ):
        with pytest.raises(HonuaTemporalError, match="object"):
            fn(None)  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="finite"):
        geometry_to_wkt({"type": "Polygon", "coordinates": [[[0, 0], [10**400, 0], [1, 1], [0, 0]]]})

    with pytest.raises(HonuaInvalidArgumentError):
        _arguments.address("base_url", "http://example.com/\ud800")
    with pytest.raises(HonuaInvalidArgumentError):
        _http.encode_path_segment("a\ud800b")
    with pytest.raises(ValueError, match="Unicode"):
        _http.encode_request_path("/api/\ud800")


def test_seeded_parser_fuzz_smoke() -> None:
    rng = random.Random(_SEED)  # noqa: S311 -- deterministic regression fuzzing
    wkt_alphabet = "POINTLSRGYMUC() ,.;=-+0123456789eEinfaN \t"
    bbox_alphabet = "0123456789.,-+eEnNaAiIfFsS "
    url_alphabet = ":/?#[]@abcd0123.-_%\ud800 "

    for _ in range(250):
        raw_wkt = "".join(rng.choices(wkt_alphabet, k=rng.randint(0, 48)))
        try:
            geom = wkt_to_geojson(raw_wkt)
        except ValueError:
            geom = None
        if geom is not None:
            text = geojson_to_wkt(geom)
            assert text == "" or "nan" not in text.lower()

        raw_bbox = "".join(rng.choices(bbox_alphabet, k=rng.randint(0, 32)))
        try:
            _bbox.format_bbox(raw_bbox)
        except HonuaInvalidArgumentError:
            pass

        raw_url = "".join(rng.choices(url_alphabet, k=rng.randint(0, 40)))
        try:
            _portal_urls._split_portal_urls(raw_url)
        except HonuaInvalidArgumentError:
            pass

        raw_scene = json.dumps({"schemaVersion": rng.choice(("v1", 123, None)), "assets": rng.choice(([], "bad"))})
        _scene_package_parser.parse_scene_package_manifest(raw_scene)
