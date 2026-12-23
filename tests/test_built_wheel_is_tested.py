"""The conformance lane tests the wheel of the commit it runs on, and names no published version."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"


def _workflow(name: str) -> dict[Any, Any]:
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


def test_no_published_version_is_named_in_the_conformance_lane() -> None:
    sources = [WORKFLOWS / "conformance.yml", *sorted((ROOT / "tests" / "conformance").rglob("*.py"))]
    named = {path.name for path in sources
             if re.search(r"honua[-_]sdk[-= ]+\d+\.\d+|LEGACY_PRODUCER|PUBLIC_VERSION: ", path.read_text(encoding="utf-8"))}
    assert named == set()


def test_a_trunk_push_builds_its_own_wheel() -> None:
    steps = {step.get("name"): step for step in _workflow("conformance.yml")["jobs"]["conformance"]["steps"]}
    build = steps["Build and install the wheels of this commit"]
    assert build["if"] == "${{ env.PUBLISHED_WHEEL_REQUESTED != 'true' }}"
    installer = (ROOT / "conformance" / "install-built-wheel.sh").read_text(encoding="utf-8")
    assert "for package in honua-sdk honua-admin honua-gp; do" in installer
    assert 'python -m build --wheel --no-isolation --outdir dist "packages/${package}"' in installer
    assert "source_sha=$(git rev-parse HEAD)" in installer
    assert "built from commit ${source_sha}" in installer
