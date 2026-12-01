"""Tests for the repository compatibility gate."""

from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
GATE_PATH = ROOT / "scripts" / "compatibility_gate.py"
SPEC = importlib.util.spec_from_file_location("compatibility_gate", GATE_PATH)
assert SPEC is not None
assert SPEC.loader is not None
compatibility_gate = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(compatibility_gate)


def test_public_api_snapshot_is_current() -> None:
    assert compatibility_gate.check_public_api_snapshot(compatibility_gate.API_SNAPSHOT_PATH) == []


def test_public_api_snapshot_detects_removed_export(tmp_path: Path) -> None:
    snapshot = compatibility_gate.collect_public_api_surface()
    snapshot["modules"]["honua_sdk"]["exports"].remove("HonuaClient")

    snapshot_path = tmp_path / "public-api.json"
    snapshot_path.write_text(json.dumps(snapshot, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    failures = compatibility_gate.check_public_api_snapshot(snapshot_path)

    assert any("Public API snapshot drift detected" in failure for failure in failures)
    assert any("HonuaClient" in failure for failure in failures)


def test_protocol_factory_snapshot_is_current() -> None:
    assert compatibility_gate.check_protocol_factory_snapshot(compatibility_gate.PROTOCOL_FACTORY_SNAPSHOT_PATH) == []


def test_protocol_factory_snapshot_detects_sync_factory_drift(tmp_path: Path) -> None:
    snapshot = json.loads(compatibility_gate.PROTOCOL_FACTORY_SNAPSHOT_PATH.read_text(encoding="utf-8"))
    del snapshot["clients"]["sync"]["feature_server"]

    snapshot_path = tmp_path / "protocol-factories.json"
    snapshot_path.write_text(json.dumps(snapshot, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    failures = compatibility_gate.check_protocol_factory_snapshot(snapshot_path)

    assert any("Protocol factory snapshot drift detected" in failure for failure in failures)
    assert any("feature_server" in failure for failure in failures)


def test_protocol_factory_parity_requires_async_gap_allowlist() -> None:
    snapshot = copy.deepcopy(compatibility_gate.collect_protocol_factory_surface())
    snapshot["allowedAsyncMissing"] = {}
    snapshot["allowedSyncMissing"] = {}
    del snapshot["clients"]["async"]["ogc_features"]

    failures = compatibility_gate.check_protocol_factory_parity(snapshot)

    assert any("missing from AsyncHonuaClient" in failure for failure in failures)
    assert any("ogc_features" in failure for failure in failures)


def test_protocol_factory_parity_rejects_stale_allowlist() -> None:
    snapshot = copy.deepcopy(compatibility_gate.collect_protocol_factory_surface())
    snapshot["allowedAsyncMissing"] = {"ogc_features": "No longer missing."}
    snapshot["allowedSyncMissing"] = {}

    failures = compatibility_gate.check_protocol_factory_parity(snapshot)

    assert any("allowedAsyncMissing entries are stale" in failure for failure in failures)
    assert any("ogc_features" in failure for failure in failures)


def test_server_matrix_is_valid() -> None:
    assert compatibility_gate.check_server_matrix(compatibility_gate.MATRIX_PATH) == []


def test_server_matrix_rejects_baseline_drift(tmp_path: Path) -> None:
    matrix = json.loads(compatibility_gate.MATRIX_PATH.read_text(encoding="utf-8"))
    matrix["baseline"]["minimumServerVersion"] = "1900.1.1"

    matrix_path = tmp_path / "server-matrix.json"
    matrix_path.write_text(json.dumps(matrix, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    failures = compatibility_gate.check_server_matrix(matrix_path)

    assert any("baseline does not match" in failure for failure in failures)


def test_breaking_classifier_passes_on_current_snapshot() -> None:
    assert compatibility_gate.check_breaking_api_changes(compatibility_gate.API_SNAPSHOT_PATH) == []


def test_breaking_classifier_allows_additive_exports_and_optional_kwonly_params() -> None:
    baseline: dict[str, Any] = {
        "schemaVersion": 1,
        "modules": {
            "honua_sdk": {
                "exports": ["sample_fn"],
                "symbols": {
                    "sample_fn": {
                        "kind": "function",
                        "module": "honua_sdk",
                        "qualname": "sample_fn",
                        "signature": "(url: 'str', *, timeout: 'float' = 30.0) -> 'None'",
                    }
                },
            }
        },
    }
    candidate = copy.deepcopy(baseline)
    candidate["modules"]["honua_sdk"]["exports"].append("NewAdditiveHelper")
    candidate["modules"]["honua_sdk"]["symbols"]["NewAdditiveHelper"] = {
        "kind": "function",
        "module": "honua_sdk",
        "qualname": "NewAdditiveHelper",
        "signature": "(value: 'str', *, strict: 'bool' = False) -> 'str'",
    }
    candidate["modules"]["honua_sdk"]["symbols"]["sample_fn"]["signature"] = (
        "(url: 'str', *, timeout: 'float' = 30.0, max_retries: 'int' = 3) -> 'None'"
    )

    assert compatibility_gate.classify_api_breaking_changes(baseline, candidate) == []


def test_breaking_classifier_catches_removed_export_and_method() -> None:
    baseline = copy.deepcopy(compatibility_gate.collect_public_api_surface())
    candidate = copy.deepcopy(baseline)
    candidate["modules"]["honua_sdk"]["exports"].remove("connect")
    del candidate["modules"]["honua_sdk"]["symbols"]["connect"]
    del candidate["modules"]["honua_sdk"]["symbols"]["HonuaClient"]["methods"]["layer"]

    issues = compatibility_gate.classify_api_breaking_changes(baseline, candidate)

    assert any("honua_sdk.connect" in issue and "removed" in issue for issue in issues)
    assert any("honua_sdk.HonuaClient.layer" in issue and "removed" in issue for issue in issues)


def test_breaking_classifier_catches_signature_narrowing_and_new_required_param() -> None:
    baseline: dict[str, Any] = {
        "schemaVersion": 1,
        "modules": {
            "honua_sdk": {
                "exports": ["sample_fn"],
                "symbols": {
                    "sample_fn": {
                        "kind": "function",
                        "signature": "(a: 'str', b: 'int' = 1, *, flag: 'bool' = False) -> 'None'",
                    }
                },
            }
        },
    }
    narrowed = copy.deepcopy(baseline)
    narrowed["modules"]["honua_sdk"]["symbols"]["sample_fn"]["signature"] = (
        "(a: 'str', *, b: 'int' = 1, flag: 'bool' = False, required_kw: 'str') -> 'None'"
    )

    issues = compatibility_gate.classify_api_breaking_changes(baseline, narrowed)

    assert any("narrowed from positional-or-keyword to keyword-only" in issue for issue in issues)
    assert any("added required keyword-only parameter 'required_kw'" in issue for issue in issues)


def test_breaking_classifier_catches_dataclass_enum_and_async_regressions() -> None:
    baseline: dict[str, Any] = {
        "schemaVersion": 1,
        "modules": {
            "honua_sdk": {
                "exports": ["SampleModel", "SampleEnum", "SampleClient"],
                "symbols": {
                    "SampleModel": {
                        "kind": "class",
                        "fields": [
                            {"name": "id", "annotation": "str"},
                            {"name": "label", "annotation": "str", "default": "''"},
                        ],
                    },
                    "SampleEnum": {
                        "kind": "enum",
                        "members": {"FAST": "fast", "SAFE": "safe"},
                    },
                    "SampleClient": {
                        "kind": "class",
                        "methods": {
                            "fetch": {"kind": "method", "async": True, "signature": "(self, item_id: 'str') -> 'dict'"},
                        },
                    },
                },
            }
        },
    }
    regressed = copy.deepcopy(baseline)
    regressed["modules"]["honua_sdk"]["symbols"]["SampleModel"]["fields"] = [{"name": "label", "annotation": "str"}]
    regressed["modules"]["honua_sdk"]["symbols"]["SampleEnum"]["members"] = {"FAST": "faster"}
    regressed["modules"]["honua_sdk"]["symbols"]["SampleClient"]["methods"]["fetch"]["async"] = False

    issues = compatibility_gate.classify_api_breaking_changes(baseline, regressed)

    assert any("dataclass field 'id' was removed" in issue for issue in issues)
    assert any("dataclass field 'label' lost its default value" in issue for issue in issues)
    assert any("SampleEnum.FAST" in issue and "enum value changed" in issue for issue in issues)
    assert any("SampleEnum.SAFE" in issue and "enum member was removed" in issue for issue in issues)
    assert any("SampleClient.fetch" in issue and "async/sync" in issue for issue in issues)


def test_public_api_snapshot_reports_breaking_summary_on_drift(tmp_path: Path) -> None:
    snapshot = copy.deepcopy(compatibility_gate.collect_public_api_surface())
    snapshot["modules"]["honua_sdk"]["exports"].append("RemovedLegacySymbol")
    snapshot["modules"]["honua_sdk"]["symbols"]["RemovedLegacySymbol"] = {
        "kind": "function",
        "module": "honua_sdk",
        "qualname": "RemovedLegacySymbol",
        "signature": "() -> None",
    }

    snapshot_path = tmp_path / "public-api.json"
    snapshot_path.write_text(json.dumps(snapshot, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    failures = compatibility_gate.check_public_api_snapshot(snapshot_path)

    assert any("Breaking API changes detected:" in failure for failure in failures)
    assert any("honua_sdk.RemovedLegacySymbol: public export was removed." in failure for failure in failures)


def test_breaking_classifier_catches_reordered_params_and_last_method_removal() -> None:
    baseline: dict[str, Any] = {
        "schemaVersion": 1,
        "modules": {
            "honua_sdk": {
                "exports": ["swap_fn", "SingleMethodClass"],
                "symbols": {
                    "swap_fn": {"kind": "function", "signature": "(a: 'str', b: 'int') -> 'None'"},
                    "SingleMethodClass": {
                        "kind": "class",
                        "methods": {"only_method": {"kind": "method", "signature": "(self) -> 'None'"}},
                    },
                },
            }
        },
    }
    regressed: dict[str, Any] = {
        "schemaVersion": 1,
        "modules": {
            "honua_sdk": {
                "exports": ["swap_fn", "SingleMethodClass"],
                "symbols": {
                    "swap_fn": {"kind": "function", "signature": "(b: 'int', a: 'str') -> 'None'"},
                    "SingleMethodClass": {"kind": "class"},
                },
            }
        },
    }

    issues = compatibility_gate.classify_api_breaking_changes(baseline, regressed)

    assert any("parameter 'a' was reordered to 'b'" in issue for issue in issues)
    assert any("SingleMethodClass.only_method: public method or property was removed." in issue for issue in issues)
