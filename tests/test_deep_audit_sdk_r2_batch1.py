"""Adversarial round-2 regression tests (batch 1): realtime, replica, tiles, terrain, and COG."""

from __future__ import annotations

import json
import math

import pytest

from honua_sdk._cog_models import CogTileRequest, CogTransferLimits
from honua_sdk._cog_transport import (
    build_cloud_raster_tile_path,
    normalize_bbox,
    normalize_window_size,
)
from honua_sdk.errors import HonuaCogError
from honua_sdk.protocols._pmtiles_codec import (
    parse_tilejson,
    parse_vector_layers,
    resolve_pmtiles_target,
)
from honua_sdk.protocols._pmtiles_models import HonuaPmtilesError
from honua_sdk.protocols._replica_sync_codec import build_synchronize_form
from honua_sdk.protocols._replica_sync_models import (
    HonuaReplicaSyncError,
    PendingLocalEdit,
    SynchronizeReplicaOptions,
)
from honua_sdk.protocols._replica_uploads import next_upload_edits
from honua_sdk.protocols._terrain_codec import (
    encode_terrain_rgb,
    parse_quantized_mesh_metadata,
    parse_terrain_metadata,
    validate_tms_tile_coord,
    validate_xyz_tile_coord,
)
from honua_sdk.protocols._terrain_models import HonuaTerrainError, TerrainTileCoord
from honua_sdk.protocols._vector_tiles_codec import (
    build_sprite_path,
    parse_vector_tile_metadata,
    validate_vector_tile_coord,
)
from honua_sdk.protocols._vector_tiles_models import HonuaVectorTileError, VectorTileCoord
from honua_sdk.realtime._events import FeatureStreamError, parse_stream_frame
from honua_sdk.realtime._models import FeatureStreamConfig, ReconnectPolicy


class TestRealtimeFrameValidation:
    @pytest.mark.parametrize(
        "payload",
        [
            {"type": "feature-change", "cursor": "oops"},
            {"type": "feature-change", "cursor": None},
            {"type": "feature-change", "cursor": True},
            {"type": "feature-change", "layerId": "bad"},
            {"type": "feature-change", "objectId": False},
            {"type": "snapshot-begin", "sequence": "x"},
            {"type": "snapshot-begin", "cursor": True},
            {"type": "snapshot-feature", "layerId": None},
            {"type": "snapshot-feature", "objectId": True},
            {"type": "snapshot-end", "featureCount": "NaN"},
            {"type": "snapshot-end", "sequence": False},
            {"type": "snapshot", "cursor": "nope"},
            {"type": "snapshot", "featureCount": True},
        ],
    )
    def test_malformed_integer_fields_raise_feature_stream_error(self, payload: dict[str, object]) -> None:
        with pytest.raises(FeatureStreamError) as exc_info:
            parse_stream_frame(json.dumps(payload))
        assert exc_info.value.code == "invalid-frame"


class TestRealtimeModelIntValidation:
    def test_reconnect_policy_rejects_float_max_attempts(self) -> None:
        with pytest.raises(ValueError, match="max_attempts"):
            ReconnectPolicy(max_attempts=1.5)  # type: ignore[arg-type]

    def test_feature_stream_config_rejects_float_byte_limits(self) -> None:
        with pytest.raises(ValueError, match="max_message_bytes"):
            FeatureStreamConfig(base_url="https://example.test", max_message_bytes=10.5)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="max_control_frame_bytes"):
            FeatureStreamConfig(base_url="https://example.test", max_control_frame_bytes=10.5)  # type: ignore[arg-type]


class TestReplicaValidation:
    @pytest.mark.parametrize("bad_limit", [0, -1, True, False, 1.5])
    def test_next_upload_edits_rejects_invalid_max_edits(self, bad_limit: object) -> None:
        pending = [
            PendingLocalEdit(
                edit_id=1,
                replica_id="r1",
                layer_id=0,
                operation="delete",
                object_id=42,
                payload=None,
                created_at=1,
            )
        ]
        with pytest.raises(ValueError, match="max_edits"):
            next_upload_edits(pending, max_edits=bad_limit)  # type: ignore[arg-type]

    @pytest.mark.parametrize("bad_gen", [True, False, 1.5])
    def test_build_synchronize_form_rejects_non_int_replica_server_gen(self, bad_gen: object) -> None:
        opts = SynchronizeReplicaOptions(replica_id="r1", replica_server_gen=bad_gen)  # type: ignore[arg-type]
        with pytest.raises(HonuaReplicaSyncError, match="replica_server_gen"):
            build_synchronize_form(opts)


class TestPmtilesValidation:
    def test_parse_vector_layers_rejects_bool_zooms(self) -> None:
        layers = parse_vector_layers([{"id": "roads", "minzoom": True, "maxzoom": False}])
        assert len(layers) == 1
        assert layers[0].min_zoom is None
        assert layers[0].max_zoom is None

    def test_parse_tilejson_rejects_bool_zooms_and_bad_bounds_or_center(self) -> None:
        doc = parse_tilejson(
            {
                "tilejson": "3.0.0",
                "minzoom": True,
                "maxzoom": False,
                "bounds": [math.nan, 0, 1, 1],
                "center": [True, 0, 2],
            }
        )
        assert doc.min_zoom is None
        assert doc.max_zoom is None
        assert doc.bounds is None
        assert doc.center is None

    def test_resolve_pmtiles_target_rejects_protocol_relative_url(self) -> None:
        with pytest.raises(HonuaPmtilesError):
            resolve_pmtiles_target("//evil.example/archive.pmtiles")


class TestVectorTilesValidation:
    def test_validate_vector_tile_coord_rejects_bool(self) -> None:
        with pytest.raises(HonuaVectorTileError):
            validate_vector_tile_coord(VectorTileCoord(z=True, x=0, y=0))  # type: ignore[arg-type]
        with pytest.raises(HonuaVectorTileError):
            validate_vector_tile_coord(VectorTileCoord(z=2, x=False, y=0))  # type: ignore[arg-type]

    def test_build_sprite_path_rejects_backslash(self) -> None:
        with pytest.raises(HonuaVectorTileError):
            build_sprite_path("/rest/services/s/VectorTileServer", r"..\..\secret.json")

    def test_parse_vector_tile_metadata_rejects_non_finite_or_bool_geometry(self) -> None:
        with pytest.raises(HonuaVectorTileError):
            parse_vector_tile_metadata(
                {
                    "fullExtent": {
                        "xmin": math.nan,
                        "ymin": 0.0,
                        "xmax": 1.0,
                        "ymax": 1.0,
                        "spatialReference": {"wkid": 3857},
                    }
                }
            )
        with pytest.raises(HonuaVectorTileError):
            parse_vector_tile_metadata(
                {
                    "tileInfo": {
                        "origin": {"x": True, "y": 0.0},
                        "lods": [],
                    }
                }
            )
        with pytest.raises(HonuaVectorTileError):
            parse_vector_tile_metadata(
                {
                    "tileInfo": {
                        "lods": [{"level": True, "resolution": 1.0, "scale": 1.0}],
                    }
                }
            )


class TestTerrainValidation:
    def test_encode_terrain_rgb_rejects_bool(self) -> None:
        with pytest.raises(HonuaTerrainError):
            encode_terrain_rgb(True)

    def test_tile_coord_validators_reject_bool(self) -> None:
        with pytest.raises(HonuaTerrainError):
            validate_xyz_tile_coord(TerrainTileCoord(z=True, x=0, y=0))  # type: ignore[arg-type]
        with pytest.raises(HonuaTerrainError):
            validate_tms_tile_coord(TerrainTileCoord(z=1, x=False, y=0))  # type: ignore[arg-type]

    def test_parse_terrain_metadata_ignores_invalid_bounds_center_and_sentinel(self) -> None:
        meta = parse_terrain_metadata(
            {
                "bounds": [0, math.inf, 1, 1],
                "center": [True, 0, 2],
                "noData": {"terrainRgbSentinel": "123"},
            }
        )
        assert meta.bounds is None
        assert meta.center is None
        assert meta.no_data.terrain_rgb_sentinel == (0, 0, 0)

    def test_parse_quantized_mesh_metadata_rejects_bad_available_ranges(self) -> None:
        with pytest.raises(HonuaTerrainError):
            parse_quantized_mesh_metadata({"available": [[{"startX": True, "startY": 0, "endX": 1, "endY": 1}]]})


class TestCogTransportValidation:
    def test_normalize_bbox_rejects_bool(self) -> None:
        with pytest.raises(HonuaCogError):
            normalize_bbox((False, False, True, True))

    def test_normalize_window_size_rejects_bool(self) -> None:
        limits = CogTransferLimits()
        with pytest.raises(HonuaCogError):
            normalize_window_size((True, True), limits)

    def test_build_cloud_raster_tile_path_rejects_float_id_and_bool_coords(self) -> None:
        req = CogTileRequest(z=1, x=0, y=0)
        with pytest.raises(ValueError, match="cloud_raster_id"):
            build_cloud_raster_tile_path(1.5, req)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="Tile coordinates"):
            build_cloud_raster_tile_path(1, CogTileRequest(z=True, x=0, y=0))  # type: ignore[arg-type]
