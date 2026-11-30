"""Tests for draft candidate skills and the paired-run benchmark runner CLI."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = ROOT / "scripts"
EVAL_DIR = SCRIPTS_DIR / "skills_eval"
for _entry in (str(SCRIPTS_DIR), str(EVAL_DIR)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

import run_benchmark
import verify_skills

SAMPLE_FINGERPRINT = {
    "capturedAt": "2026-11-30T00:00:00Z",
    "serverUrl": "https://demo.honua.io",
    "readyStatus": 200,
    "parcelCount": 51245,
    "hashes": {
        "restServices": "aaa",
        "ogcFeaturesCollections": "bbb",
        "ogcTilesCollections": "ccc",
    },
}

SAMPLE_ORACLE = {
    "parcelCount": 51245,
    "parcelsCollectionId": "1",
    "prefixCount": 2,
    "prefixTmks": ["237004006", "237004007"],
    "sampleTmk": "237004006",
    "sampleTaxacres": 1.234,
    "zoningCodes": ["R-1"],
    "zoningDistricts": ["R-1 Residential"],
    "floodZones": ["AE", "X"],
    "tileMatrixSetIds": ["WebMercatorQuad"],
}


def test_admitted_manifest_remains_honestly_empty() -> None:
    manifest = json.loads((ROOT / "skills" / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["admittedSkills"] == {}
    code, errors, _ = verify_skills.verify_repository(ROOT)
    assert code == 0
    assert errors == []


def test_candidate_skills_pass_all_offline_checks() -> None:
    results = run_benchmark.lint_all_candidates()
    by_name = {item.name: item for item in results}
    assert set(by_name) == {"build-a-map-app", "connect-data"}
    for item in results:
        assert item.errors == (), f"Candidate {item.name} failed checks: {item.errors}"
        assert len(item.sha256) == 64
    assert run_benchmark.main(["lint-candidates"]) == 0


def test_evaluate_bundle_grades_raw_reports_and_enforces_bars() -> None:
    map_report_pass = {
        "usesPublicSdkOnly": True,
        "loadedParcelCount": 51245,
        "countyZoomRenderedParcels": 500,
        "townZoomRenderedParcels": 40,
        "zoningToggleIsolated": True,
        "floodToggleIsolated": True,
        "clickCardText": "TMK 237004006 | Zone R-1 | Flood AE, X | 1.234 acres",
    }
    map_report_fail = {**map_report_pass, "loadedParcelCount": 10000}
    bundle = {
        "skill": "build-a-map-app",
        "serverBefore": SAMPLE_FINGERPRINT,
        "serverAfter": SAMPLE_FINGERPRINT,
        "withSkill": [
            {"model": "model-a", "wallSeconds": 60, "costUsd": 0.4, "report": map_report_pass},
            {"model": "model-b", "wallSeconds": 65, "costUsd": 0.5, "report": map_report_pass},
        ],
        "unaided": [
            {"model": "model-a", "wallSeconds": 120, "costUsd": 1.0, "report": map_report_fail},
            {"model": "model-b", "wallSeconds": 130, "costUsd": 1.1, "report": map_report_fail},
        ],
    }
    summary = run_benchmark.evaluate_bundle(bundle, SAMPLE_ORACLE)
    assert summary["ship"] is True
    assert summary["distinctModels"] == ["model-a", "model-b"]
    assert summary["serverDrift"] == []

    connect_report = {
        "usesPublicSdkOnly": True,
        "parcelsCollectionId": "1",
        "prefixCount": 2,
        "prefixTmks": ["237004006", "237004007"],
        "sampleTmk": "237004006",
        "sampleTaxacres": 1.234,
        "zoningValues": ["R-1"],
        "floodZones": ["AE", "X"],
        "tileMatrixSetIds": ["WebMercatorQuad"],
    }
    connect_bundle = {
        "skill": "connect-data",
        "serverBefore": SAMPLE_FINGERPRINT,
        "serverAfter": SAMPLE_FINGERPRINT,
        "withSkill": [
            {"model": "model-a", "wallSeconds": 40, "costUsd": 0.2, "report": connect_report},
            {"model": "model-b", "wallSeconds": 42, "costUsd": 0.25, "report": connect_report},
        ],
        "unaided": [
            {"model": "model-a", "wallSeconds": 100, "costUsd": 0.8, "report": connect_report},
            {"model": "model-b", "wallSeconds": 110, "costUsd": 0.9, "report": connect_report},
        ],
    }
    connect_summary = run_benchmark.evaluate_bundle(connect_bundle, SAMPLE_ORACLE)
    assert connect_summary["ship"] is True


def test_evaluate_bundle_blocks_drift_single_model_and_unknown_skill() -> None:
    drifted = {**SAMPLE_FINGERPRINT, "parcelCount": 51246}
    bundle = {
        "skill": "connect-data",
        "serverBefore": SAMPLE_FINGERPRINT,
        "serverAfter": drifted,
        "withSkill": [
            {"model": "model-a", "passed": 8, "total": 8, "wallSeconds": 30, "costUsd": 0.2},
            {"model": "model-b", "passed": 8, "total": 8, "wallSeconds": 35, "costUsd": 0.2},
        ],
        "unaided": [
            {"model": "model-a", "passed": 6, "total": 8, "wallSeconds": 80, "costUsd": 0.6},
            {"model": "model-b", "passed": 6, "total": 8, "wallSeconds": 85, "costUsd": 0.6},
        ],
    }
    drift_summary = run_benchmark.evaluate_bundle(bundle)
    assert drift_summary["ship"] is False
    assert drift_summary["serverDrift"]

    single_model = {
        **bundle,
        "serverAfter": SAMPLE_FINGERPRINT,
        "withSkill": [{"model": "model-a", "passed": 8, "total": 8, "wallSeconds": 30, "costUsd": 0.2}],
        "unaided": [{"model": "model-a", "passed": 6, "total": 8, "wallSeconds": 80, "costUsd": 0.6}],
    }
    single_summary = run_benchmark.evaluate_bundle(single_model)
    assert single_summary["minDistinctModelsMet"] is False
    assert single_summary["ship"] is False

    with pytest.raises(ValueError, match="Unknown preregistered skill"):
        run_benchmark.evaluate_bundle({**bundle, "skill": "nl-query"})


def test_evaluate_bundle_rejects_partial_checklists_and_mismatched_models() -> None:
    partial_checklist = {
        "skill": "connect-data",
        "serverBefore": SAMPLE_FINGERPRINT,
        "serverAfter": SAMPLE_FINGERPRINT,
        "withSkill": [
            {"model": "model-a", "passed": 1, "total": 1, "wallSeconds": 20, "costUsd": 0.1},
            {"model": "model-b", "passed": 1, "total": 1, "wallSeconds": 20, "costUsd": 0.1},
        ],
        "unaided": [
            {"model": "model-a", "passed": 0, "total": 1, "wallSeconds": 40, "costUsd": 0.2},
            {"model": "model-b", "passed": 0, "total": 1, "wallSeconds": 40, "costUsd": 0.2},
        ],
    }
    with pytest.raises(ValueError, match="requiredChecks count"):
        run_benchmark.evaluate_bundle(partial_checklist)

    out_of_bounds = {
        **partial_checklist,
        "withSkill": [
            {"model": "model-a", "passed": 9, "total": 8, "wallSeconds": 20, "costUsd": 0.1},
            {"model": "model-b", "passed": 8, "total": 8, "wallSeconds": 20, "costUsd": 0.1},
        ],
        "unaided": [
            {"model": "model-a", "passed": 6, "total": 8, "wallSeconds": 40, "costUsd": 0.2},
            {"model": "model-b", "passed": 6, "total": 8, "wallSeconds": 40, "costUsd": 0.2},
        ],
    }
    with pytest.raises(ValueError, match="between 0 and 8"):
        run_benchmark.evaluate_bundle(out_of_bounds)

    mismatched_models = {
        "skill": "connect-data",
        "serverBefore": SAMPLE_FINGERPRINT,
        "serverAfter": SAMPLE_FINGERPRINT,
        "withSkill": [
            {"model": "model-a", "passed": 8, "total": 8, "wallSeconds": 20, "costUsd": 0.1},
            {"model": "model-b", "passed": 8, "total": 8, "wallSeconds": 20, "costUsd": 0.1},
        ],
        "unaided": [
            {"model": "model-c", "passed": 6, "total": 8, "wallSeconds": 40, "costUsd": 0.2},
            {"model": "model-d", "passed": 6, "total": 8, "wallSeconds": 40, "costUsd": 0.2},
        ],
    }
    with pytest.raises(ValueError, match="matching per-model run counts"):
        run_benchmark.evaluate_bundle(mismatched_models)


def test_receipt_packaging_redacts_secrets_and_blocks_skills_dir(tmp_path: Path) -> None:
    results_file = tmp_path / "paired.json"
    results_file.write_text(
        json.dumps(
            {
                "skill": "connect-data",
                "serverBefore": SAMPLE_FINGERPRINT,
                "serverAfter": SAMPLE_FINGERPRINT,
                "withSkill": [
                    {"model": "model-a", "passed": 8, "total": 8, "wallSeconds": 30, "costUsd": 0.2},
                    {"model": "model-b", "passed": 8, "total": 8, "wallSeconds": 35, "costUsd": 0.2},
                ],
                "unaided": [
                    {"model": "model-a", "passed": 6, "total": 8, "wallSeconds": 80, "costUsd": 0.6},
                    {"model": "model-b", "passed": 6, "total": 8, "wallSeconds": 85, "costUsd": 0.6},
                ],
            }
        ),
        encoding="utf-8",
    )
    receipt_dir = tmp_path / "receipts"
    exit_code = run_benchmark.main(["evaluate", "--results", str(results_file), "--receipt-dir", str(receipt_dir)])
    assert exit_code == 0

    summary_file = receipt_dir / "connect-data-evaluation-summary.json"
    manifest_file = receipt_dir / "manifest.sha256"
    expected_sha = hashlib.sha256(summary_file.read_bytes()).hexdigest()
    assert manifest_file.read_text(encoding="utf-8").startswith(expected_sha)

    with pytest.raises(ValueError, match="skills/"):
        run_benchmark.write_redacted_receipt({"skill": "connect-data", "api_key": "secret"}, ROOT / "skills" / "bad")
