"""Adversarial round-2 regression tests (batch 2): OGC, EDR, SensorThings, routing, geocoding, scene, paging."""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from honua_sdk._geocoding_batch import _parse_location_item
from honua_sdk._geocoding_models import _extract_location_xy, _parse_forward_candidates
from honua_sdk._json_pages import next_link
from honua_sdk.protocols._coverage_models import CoverageRequest, WcsGetCoverageRequest
from honua_sdk.protocols._coverage_parsers import normalize_coverage_domain_set
from honua_sdk.protocols._coverage_query import (
    build_ogc_coverage_query,
    build_wcs_get_coverage_query,
)
from honua_sdk.protocols._ows_capabilities import (
    parse_wfs_capabilities,
    parse_wms_capabilities,
)
from honua_sdk.protocols._routing_codec import (
    build_od_matrix_form,
    build_route_solve_form,
    parse_route_solve,
)
from honua_sdk.protocols._routing_location import build_location_allocation_form
from honua_sdk.protocols._routing_models import HonuaRoutingError, OdCostMatrixOptions
from honua_sdk.protocols._scene_models import HonuaSceneBounds
from honua_sdk.protocols._scene_package_models import (
    CURRENT_PACKAGE_SCHEMA_VERSION,
    HonuaScenePackageAsset,
    HonuaScenePackageByteBudget,
    HonuaScenePackageLod,
    HonuaScenePackageManifest,
    HonuaScenePackageState,
)
from honua_sdk.protocols._scene_package_validation import (
    is_valid_extent,
    validate_scene_package_manifest,
)
from honua_sdk.protocols._scene_parse_helpers import (
    _get_float,
    _parse_bounds,
    _parse_coordinate,
)
from honua_sdk.protocols.edr import (
    _format_bbox,
    _format_coords,
    coverage_to_rows,
    coverage_to_xarray,
)
from honua_sdk.protocols.sensorthings import (
    AsyncSensorThingsClient,
    SensorThingsClient,
    _resolve_next_link,
)


class _FakeSyncClient:
    _base_url = "https://example.test"

    def __init__(self, payload: dict[str, Any]) -> None:
        self._payload = payload
        self.calls: list[tuple[str, str, dict[str, str] | None]] = []

    def _request_json(
        self, method: str, path: str, *, params: dict[str, str] | None = None, **_: Any
    ) -> dict[str, Any]:
        self.calls.append((method, path, params))
        return self._payload


class _FakeAsyncClient:
    _base_url = "https://example.test"

    def __init__(self, payload: dict[str, Any]) -> None:
        self._payload = payload
        self.calls: list[tuple[str, str, dict[str, str] | None]] = []

    async def _request_json(
        self, method: str, path: str, *, params: dict[str, str] | None = None, **_: Any
    ) -> dict[str, Any]:
        self.calls.append((method, path, params))
        return self._payload


def _valid_manifest(**overrides: Any) -> HonuaScenePackageManifest:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    defaults: dict[str, Any] = {
        "schema_version": CURRENT_PACKAGE_SCHEMA_VERSION,
        "package_id": "pkg-1",
        "scene_id": "scene-1",
        "server_revision": "rev-1",
        "edition_gate": "community",
        "created_at_utc": now,
        "stale_after_utc": now + timedelta(days=1),
        "offline_use_expires_at_utc": now + timedelta(days=2),
        "extent": HonuaSceneBounds(-1.0, -1.0, 1.0, 1.0),
        "lod": HonuaScenePackageLod(min_zoom=0, max_zoom=5, max_geometric_error_meters=1.0),
        "byte_budget": HonuaScenePackageByteBudget(max_package_bytes=1024, declared_bytes=128),
        "assets": (
            HonuaScenePackageAsset(
                key="meta",
                type="scene-metadata",
                path="scene.json",
                bytes=128,
                sha256="a" * 64,
                required=True,
            ),
        ),
    }
    defaults.update(overrides)
    return HonuaScenePackageManifest(**defaults)


class TestCoverageAndOwsValidation:
    def test_domain_set_filters_non_finite_resolution_and_bbox(self) -> None:
        domain = normalize_coverage_domain_set(
            {
                "id": "dem",
                "domain": {"axes": {"x": {"resolution": math.nan}, "y": {"resolution": math.inf}}},
                "extent": {"spatial": {"bbox": [[0, 0, math.inf, 1]]}},
            }
        )
        assert domain.axes[0].resolution is None
        assert domain.axes[1].resolution is None
        assert domain.bbox is None

    def test_ogc_and_wcs_queries_reject_bool_scaling(self) -> None:
        with pytest.raises(ValueError, match="resolution"):
            build_ogc_coverage_query(CoverageRequest(resolution=True))
        with pytest.raises(ValueError, match="resolution"):
            build_ogc_coverage_query(CoverageRequest(resolution=(True, 1.0)))
        with pytest.raises(ValueError, match="scale"):
            build_wcs_get_coverage_query("dem", WcsGetCoverageRequest(scale_axes={"x": True}))

    def test_ows_capabilities_reject_non_finite_bboxes_and_self_closing_layers(self) -> None:
        wfs_xml = (
            '<WFS_Capabilities version="2.0.0"><FeatureTypeList><FeatureType>'
            "<Name>parcels</Name>"
            "<WGS84BoundingBox><LowerCorner>NaN 0</LowerCorner><UpperCorner>1 1</UpperCorner></WGS84BoundingBox>"
            "</FeatureType></FeatureTypeList></WFS_Capabilities>"
        )
        assert parse_wfs_capabilities(wfs_xml).feature_types[0].bbox is None

        wms_xml = (
            '<WMS_Capabilities version="1.3.0"><Capability><Layer>'
            '<Layer queryable="1"/>'
            "<Layer><Name>roads</Name>"
            "<EX_GeographicBoundingBox>"
            "<westBoundLongitude>-inf</westBoundLongitude><southBoundLatitude>0</southBoundLatitude>"
            "<eastBoundLongitude>1</eastBoundLongitude><northBoundLatitude>1</northBoundLatitude>"
            "</EX_GeographicBoundingBox></Layer>"
            "</Layer></Capability></WMS_Capabilities>"
        )
        caps = parse_wms_capabilities(wms_xml)
        assert [layer.name for layer in caps.layers] == ["roads"]
        assert caps.layers[0].bbox is None


class TestEdrValidation:
    def test_format_coords_and_bbox_reject_bool(self) -> None:
        with pytest.raises(ValueError):
            _format_coords([True, False])
        with pytest.raises(ValueError):
            _format_bbox([False, False, True, True])

    def test_coverage_to_rows_tolerates_null_unit_and_t_values(self) -> None:
        rows = coverage_to_rows(
            {
                "domain": {"axes": {"t": {"values": None}}},
                "ranges": {"temp": {"values": [12.5]}},
                "parameters": {"temp": {"unit": None}},
            }
        )
        assert rows == []

    def test_coverage_to_xarray_tolerates_null_axis_values(self) -> None:
        pytest.importorskip("xarray")
        ds = coverage_to_xarray(
            {
                "domain": {"axes": {"t": {"values": None}}},
                "ranges": {},
            }
        )
        assert "t" not in ds.coords


class TestSensorThingsValidation:
    def test_resolve_next_link_normalizes_host_case_and_default_port(self) -> None:
        resolved = _resolve_next_link("https://example.test", "HTTPS://EXAMPLE.TEST:443/sta/v1.1/Things?$skip=10")
        assert resolved is not None

    def test_iter_collection_detects_first_page_cycle_with_query_params(self) -> None:
        payload = {
            "value": [{"@iot.id": 1}],
            "@iot.nextLink": "https://example.test/sta/v1.1/Observations?%24top=10",
        }
        fake = _FakeSyncClient(payload)
        client = SensorThingsClient(fake)  # type: ignore[arg-type]
        seen: list[dict[str, Any]] = []
        with pytest.raises(RuntimeError, match="repeated"):
            for item in client.iter_collection("/sta/v1.1/Observations", top=10):
                seen.append(item)
        assert len(seen) == 1
        assert len(fake.calls) == 1

    def test_async_iter_collection_detects_first_page_cycle_with_query_params(self) -> None:
        import anyio

        async def _run() -> None:
            payload = {
                "value": [{"@iot.id": 1}],
                "@iot.nextLink": "https://example.test/sta/v1.1/Observations?%24top=10",
            }
            fake = _FakeAsyncClient(payload)
            client = AsyncSensorThingsClient(fake)  # type: ignore[arg-type]
            seen: list[dict[str, Any]] = []
            with pytest.raises(RuntimeError, match="repeated"):
                async for item in client.iter_collection("/sta/v1.1/Observations", top=10):
                    seen.append(item)
            assert len(seen) == 1
            assert len(fake.calls) == 1

        anyio.run(_run)


class TestRoutingValidation:
    def test_route_and_demand_points_reject_bool_tuples(self) -> None:
        with pytest.raises(HonuaRoutingError):
            build_route_solve_form([(True, False), (1.0, 2.0)], None)
        with pytest.raises(HonuaRoutingError):
            build_location_allocation_form([(0.0, 0.0)], [(True, False)], None)

    def test_od_matrix_rejects_float_count_and_non_numeric_cutoff(self) -> None:
        with pytest.raises(HonuaRoutingError):
            build_od_matrix_form(
                [(0.0, 0.0)],
                [(1.0, 1.0)],
                OdCostMatrixOptions(target_destination_count=1.5),  # type: ignore[arg-type]
            )
        with pytest.raises(HonuaRoutingError):
            build_od_matrix_form(
                [(0.0, 0.0)],
                [(1.0, 1.0)],
                OdCostMatrixOptions(cutoff="bad"),  # type: ignore[arg-type]
            )

    def test_parse_route_solve_sanitizes_non_finite_costs_and_bad_coords(self) -> None:
        parsed = parse_route_solve(
            {
                "routes": {
                    "features": [
                        {
                            "attributes": {"Name": "r1", "Total_Length": math.nan, "Total_TravelTime": math.inf},
                            "geometry": {"paths": [[[0.0, 1.0], [True, "bad"], [2.0, math.nan]]]},
                        }
                    ]
                }
            }
        )
        route = parsed.routes[0]
        assert route.total_length_meters is None
        assert route.total_travel_time_minutes is None
        assert route.paths == (((0.0, 1.0),),)


class TestGeocodingValidation:
    @pytest.mark.parametrize(
        "location",
        [
            {"x": True, "y": False},
            {"x": math.nan, "y": 1.0},
            {"x": "Inf", "y": 1.0},
        ],
    )
    def test_extract_location_xy_rejects_bool_and_non_finite(self, location: dict[str, Any]) -> None:
        assert _extract_location_xy(location) is None

    def test_forward_and_batch_scores_sanitize_bad_values(self) -> None:
        results = _parse_forward_candidates(
            {
                "candidates": [
                    {"address": "a", "location": {"x": 1.0, "y": 2.0}, "score": True},
                    {"address": "b", "location": {"x": 1.0, "y": 2.0}, "score": "bad"},
                    {"address": "c", "location": {"x": 1.0, "y": 2.0}, "score": math.nan},
                ]
            }
        )
        assert [item.score for item in results] == [0.0, 0.0, 0.0]

        batch_item = _parse_location_item(
            {"location": {"x": 1.0, "y": 2.0}, "score": math.inf, "attributes": {"Status": "M"}},
            1,
            "1 Main St",
        )
        assert batch_item.score == 0.0


class TestSceneAndPagingValidation:
    def test_scene_parse_helpers_reject_non_finite(self) -> None:
        assert _get_float({"v": math.nan}, "v") is None
        assert _get_float({"v": "Infinity"}, "v") is None
        assert _parse_bounds({"bbox": [0, 0, math.inf, 1]}) is None
        assert _parse_bounds({"bbox": [0, 0, math.nan, 10, 10, 20]}) is None
        assert _parse_coordinate({"pos": [0, math.nan]}, "pos") is None
        assert _parse_coordinate({"pos": [0, math.nan, 5]}, "pos") is None

    def test_is_valid_extent_rejects_non_finite_heights(self) -> None:
        assert not is_valid_extent(HonuaSceneBounds(-1, -1, 1, 1, min_height=math.nan, max_height=10))
        assert not is_valid_extent(HonuaSceneBounds(-1, -1, 1, 1, min_height=0, max_height=math.inf))

    @pytest.mark.parametrize("bad_path", ["scene\x00.json", "C:scene.json", "C:/scene.json"])
    def test_manifest_rejects_null_byte_and_drive_letter_paths(self, bad_path: str) -> None:
        manifest = _valid_manifest(
            assets=(
                HonuaScenePackageAsset(
                    key="meta",
                    type="scene-metadata",
                    path=bad_path,
                    bytes=128,
                    sha256="a" * 64,
                    required=True,
                ),
            )
        )
        result = validate_scene_package_manifest(manifest, datetime(2026, 1, 1, tzinfo=UTC))
        assert result.state == HonuaScenePackageState.INVALID

    def test_manifest_rejects_non_finite_lod_error(self) -> None:
        manifest = _valid_manifest(
            lod=HonuaScenePackageLod(min_zoom=0, max_zoom=5, max_geometric_error_meters=math.nan)
        )
        result = validate_scene_package_manifest(manifest, datetime(2026, 1, 1, tzinfo=UTC))
        assert result.state == HonuaScenePackageState.INVALID

    def test_next_link_ignores_empty_or_whitespace_href(self) -> None:
        assert next_link({"links": [{"rel": "next", "href": ""}, {"rel": "next", "href": "   "}]}) is None
