"""Unit tests for scripts/skills_eval/grader.py and preregistration spec."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
EVAL_DIR = REPO_ROOT / "scripts" / "skills_eval"
if str(EVAL_DIR) not in sys.path:
    sys.path.insert(0, str(EVAL_DIR))

import grader


def _sample_oracle() -> dict[str, Any]:
    return {
        "parcelCount": 51245,
        "parcelsCollectionId": "1",
        "prefixCount": 10,
        "prefixTmks": [f"23700400{i}" for i in range(1, 10)] + ["237004010"],
        "sampleTmk": "237004006",
        "sampleTaxacres": 0.326,
        "zoningCodes": ["320"],
        "zoningDistricts": ["B-2 Business - Community"],
        "floodZones": ["AE", "X"],
        "tileMatrixSetIds": ["WebMercatorQuad"],
    }


def test_preregistration_file_is_valid() -> None:
    errors = grader.validate_preregistration(grader.DEFAULT_PREREG, REPO_ROOT)
    assert errors == []
    prereg = grader.load_preregistration()
    manifest = json.loads((REPO_ROOT / ".release-please-manifest.json").read_text(encoding="utf-8"))
    resolved = grader.resolve_sdk_version(prereg, REPO_ROOT)
    assert resolved == manifest[prereg["sdk"]["manifestKey"]]
    assert grader.SEMVER_RE.match(resolved)


def test_compare_fingerprints_ignores_timestamp_and_catches_drift() -> None:
    before = {
        "capturedAt": "2026-11-30T00:00:00Z",
        "serverUrl": "https://demo.honua.io",
        "readyStatus": 200,
        "parcelCount": 51245,
        "hashes": {"restServices": "aaa", "ogcFeaturesCollections": "bbb"},
    }
    after_same = {**before, "capturedAt": "2026-11-30T01:00:00Z"}
    assert grader.compare_fingerprints(before, after_same) == []

    after_drift = {
        **after_same,
        "parcelCount": 51246,
        "hashes": {"restServices": "ccc", "ogcFeaturesCollections": "bbb"},
    }
    drift = grader.compare_fingerprints(before, after_drift)
    assert len(drift) == 2
    assert any("parcelCount" in item for item in drift)
    assert any("hashes.restServices" in item for item in drift)


def test_grade_connect_data_report_pass_and_missing_flood_zone() -> None:
    oracle = _sample_oracle()
    passing = {
        "usesPublicSdkOnly": True,
        "parcelsCollectionId": "1",
        "prefixCount": 10,
        "prefixTmks": oracle["prefixTmks"],
        "sampleTmk": "237004006",
        "sampleTaxacres": 0.326,
        "zoningValues": ["B-2 Business - Community"],
        "floodZones": ["AE", "X"],
        "tileMatrixSetIds": ["WebMercatorQuad"],
    }
    grade = grader.grade_connect_data_report(passing, oracle)
    assert grade["allPassed"] is True
    assert grade["passed"] == 8

    only_first_flood = {**passing, "floodZones": ["AE"]}
    failed = grader.grade_connect_data_report(only_first_flood, oracle)
    assert failed["allPassed"] is False
    assert failed["checks"]["spatial-join-flood-all"] is False


def test_grade_map_app_report_handles_adjacent_flood_label_and_transfer_cap() -> None:
    oracle = _sample_oracle()
    passing = {
        "usesPublicSdkOnly": True,
        "loadedParcelCount": 51245,
        "countyZoomRenderedParcels": 420,
        "townZoomRenderedParcels": 35,
        "zoningToggleIsolated": True,
        "floodToggleIsolated": True,
        "clickCardText": "TMK 237004006 | Zoning B-2 | Flood zoneAE, X | Acres 0.326",
    }
    grade = grader.grade_map_app_report(passing, oracle)
    assert grade["allPassed"] is True
    assert grade["passed"] == 10

    capped = {**passing, "loadedParcelCount": 10000, "countyZoomRenderedParcels": 0}
    failed = grader.grade_map_app_report(capped, oracle)
    assert failed["allPassed"] is False
    assert failed["checks"]["full-parcel-pagination"] is False
    assert failed["checks"]["county-zoom-parcels"] is False

    # Zoning tokens must come exclusively from the oracle (never hardcoded B-2).
    other_oracle = {**oracle, "zoningCodes": ["999"], "zoningDistricts": ["Residential"]}
    stale_card = grader.grade_map_app_report(passing, other_oracle)
    assert stale_card["checks"]["click-details-zoning"] is False


def test_evaluate_paired_runs_pass_beat_and_nl_query_rejection() -> None:
    win = grader.evaluate_paired_runs(
        [{"passed": 10, "total": 10, "wallSeconds": 400, "costUsd": 0.50}],
        [{"passed": 10, "total": 10, "wallSeconds": 1600, "costUsd": 2.00}],
    )
    assert win["ship"] is True

    # Mirror nl-query: cheaper cost, slower wall time -> must not ship
    nl_like = grader.evaluate_paired_runs(
        [{"passed": 9, "total": 9, "wallSeconds": 256, "costUsd": 0.39}],
        [{"passed": 9, "total": 9, "wallSeconds": 126, "costUsd": 0.69}],
    )
    assert nl_like["passed"] is True
    assert nl_like["beats"] is False
    assert nl_like["ship"] is False

    # More checks passed beats unaided even without time reduction
    strictly_more = grader.evaluate_paired_runs(
        [{"passed": 10, "total": 10, "wallSeconds": 500, "costUsd": 1.0}],
        [{"passed": 8, "total": 10, "wallSeconds": 400, "costUsd": 0.8}],
    )
    assert strictly_more["ship"] is True


def test_evaluate_paired_runs_rejects_mismatched_lengths() -> None:
    with pytest.raises(ValueError, match="equal length"):
        grader.evaluate_paired_runs([{"passed": 1, "total": 1, "wallSeconds": 1, "costUsd": 0.1}], [])
