"""Live checks always report a result, and an expected failure that passes turns them red."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
import yaml

from scripts._conformance import CaseResult, ConformanceCase

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"


def _workflow(name: str) -> dict[Any, Any]:
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


def test_live_workflows_always_report_a_result() -> None:
    for name in ("ci.yml", "conformance.yml", "honua-gp-eval.yml"):
        triggers = _workflow(name)[True]
        for event in ("push", "pull_request"):
            assert triggers[event] == {"branches": ["trunk"]}, (name, event)


def _live_cases() -> ModuleType:
    spec = importlib.util.spec_from_file_location("live_cases", ROOT / "tests/conformance/test_live_conformance.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _outcome(status: str, issue: str | None) -> tuple[ConformanceCase, CaseResult]:
    case = ConformanceCase("case", "fixture", "method", "/path", lambda *_: {}, known_gap_issue=issue)
    return case, CaseResult("case", status, "fixture", None, "method", "/path", "start", "end", error="HTTP 500")


def test_an_expected_failure_that_passes_turns_the_job_red() -> None:
    judge = _live_cases().require_expected_outcome
    with pytest.raises(pytest.fail.Exception, match="Remove its entry"):
        judge(*_outcome("passed", "honua-server#1"))
    with pytest.raises(pytest.xfail.Exception):
        judge(*_outcome("failed", "honua-server#1"))
    with pytest.raises(AssertionError, match="HTTP 500"):
        judge(*_outcome("failed", None))
    judge(*_outcome("passed", None))
