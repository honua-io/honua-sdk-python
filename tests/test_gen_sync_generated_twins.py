"""Tests verifying intra-file GENERATED_TWINS code generation in scripts/gen_sync.py."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GEN_SYNC_PATH = ROOT / "scripts" / "gen_sync.py"

SPEC = importlib.util.spec_from_file_location("gen_sync_generated_twins", GEN_SYNC_PATH)
assert SPEC is not None
assert SPEC.loader is not None
gen_sync = importlib.util.module_from_spec(SPEC)
sys.modules["gen_sync_generated_twins"] = gen_sync
SPEC.loader.exec_module(gen_sync)


def test_all_generated_twins_are_fresh_and_exist() -> None:
    assert len(gen_sync.GENERATED_TWINS) >= 10
    for twin in gen_sync.GENERATED_TWINS:
        assert twin.source.exists(), f"missing generated twin source: {twin.source_rel}"
        current = twin.source.read_text(encoding="utf-8")
        regenerated = gen_sync.generate_twin_file(current, (twin,))
        assert regenerated == current, f"stale generated sync twin in {twin.source_rel} ({twin.sync_class})"


def test_generate_twin_file_detects_staleness_on_modified_sync_block() -> None:
    sample = (
        "# gen_sync: begin DemoClient from AsyncDemoClient\n"
        "# AUTO-GENERATED from AsyncDemoClient by scripts/gen_sync.py — do not edit by hand.\n"
        "class DemoClient:\n"
        "    def stale(self) -> int:\n"
        "        return 0\n"
        "# gen_sync: end DemoClient\n\n"
        "class AsyncDemoClient:\n"
        "    async def fetch(self) -> int:\n"
        "        return await self._inner()\n"
    )
    twin = gen_sync.GeneratedTwin(Path("demo.py"), "AsyncDemoClient", "DemoClient")
    regenerated = gen_sync.generate_twin_file(sample, (twin,))
    assert regenerated != sample
    assert "def fetch(self) -> int:" in regenerated
    assert "return self._inner()" in regenerated
    assert "def stale" not in regenerated
