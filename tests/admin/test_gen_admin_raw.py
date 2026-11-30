"""Offline unit tests for ``scripts/gen_admin_raw.py``."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import gen_admin_raw


def _write_synthetic_fixture(tmp_path: Path, count: int) -> tuple[Path, Path]:
    paths: dict[str, Any] = {}
    for index in range(count):
        paths[f"/items/{index}"] = {
            "get": {
                "operationId": f"getItem{index:03d}",
                "summary": f"Get item {index}",
                "tags": ["Items"],
                "responses": {"200": {"content": {"application/json": {}}}},
            }
        }
    spec_text = json.dumps({"openapi": "3.1.0", "paths": paths}, indent=2) + "\n"
    spec_file = tmp_path / "admin-api.json"
    spec_file.write_text(spec_text, encoding="utf-8")

    manifest = {
        "schemaVersion": "honua.admin-client-source.v1",
        "serverRepository": "honua-io/honua-server",
        "serverSha": "a" * 40,
        "specPath": "docs/developer/api-specs/admin-api.json",
        "specSha256": hashlib.sha256(spec_text.encode("utf-8")).hexdigest(),
        "operationCount": count,
        "adminBasePath": "/api/v1/admin",
    }
    manifest_file = tmp_path / "admin-client.v1.json"
    manifest_file.write_text(json.dumps(manifest), encoding="utf-8")
    return manifest_file, spec_file


def test_gen_admin_raw_write_and_check_roundtrip(tmp_path: Path) -> None:
    manifest_file, spec_file = _write_synthetic_fixture(tmp_path, gen_admin_raw.MIN_OPERATION_COUNT)
    out_file = tmp_path / "operations.py"

    assert gen_admin_raw.main(["--manifest", str(manifest_file), "--spec", str(spec_file), "--output", str(out_file)]) == 0
    assert out_file.exists()
    assert gen_admin_raw.main(["--check", "--manifest", str(manifest_file), "--spec", str(spec_file), "--output", str(out_file)]) == 0

    out_file.write_text("# drifted\n", encoding="utf-8")
    assert gen_admin_raw.main(["--check", "--manifest", str(manifest_file), "--spec", str(spec_file), "--output", str(out_file)]) == 1


def test_gen_admin_raw_rejects_digest_mismatch(tmp_path: Path) -> None:
    manifest_file, spec_file = _write_synthetic_fixture(tmp_path, gen_admin_raw.MIN_OPERATION_COUNT)
    spec_file.write_text('{"openapi": "3.1.0", "paths": {}}', encoding="utf-8")

    with pytest.raises(ValueError, match="digest mismatch"):
        gen_admin_raw.generate_catalog(manifest_path=manifest_file, spec_path=spec_file)


def test_gen_admin_raw_rejects_low_operation_count(tmp_path: Path) -> None:
    manifest_file, _ = _write_synthetic_fixture(tmp_path, 10)
    with pytest.raises(ValueError, match="operationCount >="):
        gen_admin_raw.load_source_manifest(manifest_file)


def test_gen_admin_raw_rejects_duplicate_operation_id() -> None:
    doc = {
        "paths": {
            "/a": {"get": {"operationId": "dupOp", "responses": {}}},
            "/b": {"post": {"operationId": "dupOp", "responses": {}}},
        }
    }
    with pytest.raises(ValueError, match="Duplicate operationId"):
        gen_admin_raw.collect_operations(doc)
