"""Curated SDK capability coverage inventory for ``scripts/gen_sdk_coverage.py``."""

from __future__ import annotations

from _sdk_coverage_data_plane import DATA_PLANE_COVERAGE, CoverageEntry
from _sdk_coverage_platform import PLATFORM_COVERAGE

# Hand-curated coverage inventory combining data-plane and platform entries.
# Every capability NOT listed here is intentionally omitted (status "none",
# never padded).
COVERAGE: tuple[CoverageEntry, ...] = (*DATA_PLANE_COVERAGE, *PLATFORM_COVERAGE)

__all__ = ["COVERAGE", "CoverageEntry"]
