"""Live-server contract cases.

Each test asserts one shared geospatial-grpc fixture's contract against the pinned live server through the
``httpx`` clients. A failure is red unless the case names an open server issue, and an expected failure that
passes is red too, so an entry cannot outlive its issue.

See ``scripts/_conformance.py`` for the fixture loader and the gRPC->REST contract mapping.
"""

from __future__ import annotations

import pytest

from scripts._conformance import KNOWN_SERVER_GAPS, CaseResult, ConformanceCase, build_cases

pytestmark = [
    pytest.mark.integration,
    pytest.mark.conformance,
]

_CASES = build_cases()


def test_known_server_gaps_are_registered() -> None:
    """Every case's declared known-gap issue must be in the tracked registry.

    Guards against typos or unfiled references in case definitions so an xfail
    can never hide behind an unknown issue id.
    """
    for case in _CASES:
        if case.known_gap_issue is not None:
            assert case.known_gap_issue in KNOWN_SERVER_GAPS, (
                f"case {case.name!r} references untracked gap {case.known_gap_issue!r}"
            )


def require_expected_outcome(case: ConformanceCase, result: CaseResult) -> None:
    if case.known_gap_issue is not None:
        if result.status == "passed":
            pytest.fail(
                f"{case.name} passes, but is listed as failing because of {case.known_gap_issue}. "
                "Remove its entry in scripts/_conformance.py."
            )
        pytest.xfail(f"{case.known_gap_issue}: {KNOWN_SERVER_GAPS.get(case.known_gap_issue)} ({result.error})")
    assert result.status == "passed", (
        f"conformance drift in {case.name} "
        f"[{result.message_type or 'n/a'}] via {result.sdk_method}: {result.error}"
    )


@pytest.mark.parametrize("case", _CASES, ids=[c.name for c in _CASES])
def test_live_conformance_case(case, conformance_results) -> None:
    require_expected_outcome(*conformance_results[case.name])
