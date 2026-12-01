"""Smoke tests verifying every Wave 2 and Wave 2.5 runnable example runs offline."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from examples import (
    admin_ops_and_transfer,
    ai_adapters_and_local_io,
    branch_versioning,
    offline_replica_sync,
    printing_and_static_maps,
    temporal_h3_realtime,
    terrain_and_vector_tiles,
)

REPO_ROOT = Path(__file__).resolve().parents[2]

_EXAMPLE_SCRIPTS: tuple[tuple[str, str], ...] = (
    ("examples/branch_versioning.py", "Default version: sde.DEFAULT"),
    ("examples/offline_replica_sync.py", "gRPC replica checkpoint: chk-gen-11"),
    ("examples/terrain_and_vector_tiles.py", "Terrain-RGB codec round-trip: 232.4 m"),
    ("examples/printing_and_static_maps.py", "Sync PDF downloaded:"),
    ("examples/temporal_h3_realtime.py", "FeatureStream: enabled=True"),
    ("examples/admin_ops_and_transfer.py", "Transfers: imported=12 features"),
    ("examples/ai_adapters_and_local_io.py", "Local CSV I/O: loaded=2"),
)


def test_branch_versioning_example() -> None:
    summary = branch_versioning.run_example()

    assert summary.default_version_name == "sde.DEFAULT"
    assert summary.conflicts_found == 1
    assert summary.conflicts_remaining == 0
    assert summary.posted_changes == 3
    assert summary.async_job_status == "succeeded"
    assert "Conflicts inspected: 1, remaining: 0" in branch_versioning.format_summary(summary)


def test_offline_replica_sync_example() -> None:
    summary = offline_replica_sync.run_example()

    assert summary.replica_id == "rep-field-1"
    assert summary.initial_feature_count == 2
    assert summary.open_conflicts_before_resolution == 1
    assert summary.open_conflicts_after_resolution == 0
    assert summary.post_pull_feature_count == 3
    assert summary.grpc_checkpoint == "chk-gen-11"
    assert summary.grpc_feature_count == 1
    assert "chk-gen-11" in offline_replica_sync.format_summary(summary)


def test_terrain_and_vector_tiles_example() -> None:
    summary = terrain_and_vector_tiles.run_example()

    assert summary.terrain_name == "Oahu DEM"
    assert summary.terrain_rgb_bytes > 0
    assert summary.codec_decoded_meters == pytest.approx(232.4)
    assert summary.quantized_mesh_bytes > 0
    assert summary.point_elevation_meters == pytest.approx(232.4)
    assert summary.profile_sample_count == 2
    assert summary.vector_service_name == "streets"
    assert summary.tilemap_has_origin is True
    assert summary.mvt_tile_bytes > 0
    assert summary.empty_tile_status == 204
    assert "Oahu DEM" in terrain_and_vector_tiles.format_summary(summary)


def test_printing_and_static_maps_example() -> None:
    summary = printing_and_static_maps.run_example()

    assert "PDF" in summary.advertised_formats
    assert summary.template_count == 2
    assert summary.sync_pdf_bytes > 0
    assert summary.async_job_id == "print-job-42"
    assert "/static/maui-zoning/" in summary.static_center_url
    assert "/bbox/" in summary.static_bbox_url
    assert summary.static_image_bytes > 0
    assert "print-job-42" in printing_and_static_maps.format_summary(summary)


def test_temporal_h3_realtime_example() -> None:
    summary = temporal_h3_realtime.run_example()

    assert summary.as_of_features == 1
    assert summary.diff_total == 2
    assert summary.timeline_revisions == 2
    assert summary.rollback_job_id == "rb-job-9"
    assert summary.fs_h3_cells == 1
    assert summary.ogc_h3_cells == 2
    assert summary.stream_enabled is True
    assert summary.stream_change_count == 1
    assert summary.last_resume_cursor == "features:101"
    assert "features:101" in temporal_h3_realtime.format_summary(summary)


def test_admin_ops_and_transfer_example() -> None:
    summary = admin_ops_and_transfer.run_example()

    assert summary.zone_id == 101
    assert summary.rule_id == 202
    assert summary.resolved_event_status == "resolved"
    assert summary.redriven_count == 2
    assert summary.schedule_run_id == "run-1"
    assert summary.imported_features == 12
    assert summary.exported_bytes > 0
    assert "run-1" in admin_ops_and_transfer.format_summary(summary)


def test_ai_adapters_and_local_io_example() -> None:
    summary = ai_adapters_and_local_io.run_example()

    assert set(summary.langchain_tool_names) == {"honua_list_services", "honua_query_features"}
    assert summary.langchain_redaction_verified is True
    assert summary.pydantic_ai_tool_count == 2
    assert set(summary.mcp_registered_names) == {"honua_list_services", "honua_query_features"}
    assert summary.mcp_capped_feature_count == 3
    assert summary.csv_loaded_count == 2
    assert summary.csv_roundtrip_wkt_rows == 2
    assert summary.fgb_read_options_max == 25
    assert "redaction verified=True" in ai_adapters_and_local_io.format_summary(summary)


@pytest.mark.parametrize(("script_rel", "expected_snippet"), _EXAMPLE_SCRIPTS, ids=[item[0] for item in _EXAMPLE_SCRIPTS])
def test_wave25_example_scripts_execute_cleanly(script_rel: str, expected_snippet: str) -> None:
    completed = subprocess.run(  # noqa: S603 -- sys.executable + literal repo script path
        [sys.executable, str(REPO_ROOT / script_rel)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )

    assert completed.returncode == 0, f"{script_rel} failed:\n{completed.stderr}"
    assert expected_snippet in completed.stdout
