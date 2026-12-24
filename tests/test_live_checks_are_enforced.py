"""Live checks always report a result, and an expected failure that passes turns them red."""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
import yaml

from scripts._conformance import CaseResult, ConformanceCase
from scripts.require_live_tests import main as require_live_tests

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"
CALLED_WORKFLOWS = {
    "conformance": "conformance.yml",
    "scenarios": "conformance-scenarios.yml",
    "honua-gp-eval": "honua-gp-eval.yml",
}


def _workflow(name: str) -> dict[Any, Any]:
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


def test_live_workflows_always_report_a_result() -> None:
    triggers = _workflow("ci.yml")[True]
    for event in ("push", "pull_request"):
        assert triggers[event] == {"branches": ["trunk"]}, event
    for job, name in CALLED_WORKFLOWS.items():
        triggers = _workflow(name)[True]
        assert triggers["push"] == {"branches": ["trunk"]}, name
        assert "pull_request" not in triggers, "ci.yml calls it for a pull request, so it would run twice"
        called = _workflow("ci.yml")["jobs"][job]
        assert (called["uses"], called["if"]) == (f"./.github/workflows/{name}", "github.event_name == 'pull_request'")


def _package_steps() -> list[dict[str, Any]]:
    package = _workflow("ci.yml")["jobs"]["package"]
    assert package["if"] == "always()", "a skipped required check does not block a merge"
    assert {"grpc-interop", *CALLED_WORKFLOWS} <= set(package["needs"])
    return [step for step in package["steps"] if "live" in step["name"]]


def _accepts(step: dict[str, Any], **values: str) -> bool:
    bash = shutil.which("bash")
    assert bash is not None
    assert values.keys() == step["env"].keys()
    result = subprocess.run(  # noqa: S603 -- maintained workflow step
        [bash, "-ec", step["run"]], env={**os.environ, **values}, capture_output=True, check=False)
    return result.returncode == 0


def test_the_required_check_reads_the_verdict_of_each_live_job() -> None:
    grpc, scenarios, called = _package_steps()
    for step, job in ((grpc, "grpc-interop"), (scenarios, "scenarios")):
        assert step["env"]["VERDICT"] == f"${{{{ needs.{job}.result }}}} ${{{{ needs.{job}.outputs.verdict }}}}"
    for job in ("conformance", "honua-gp-eval"):
        assert f"needs.{job}.result" in called["env"]["RESULTS"]
        assert f"needs.{job}.outputs." in called["env"]["VERDICTS"]


@pytest.mark.parametrize("result", ["failure", "cancelled", "skipped"])
def test_the_required_check_fails_with_any_live_job(result: str) -> None:
    grpc, scenarios, called = _package_steps()
    for step in (grpc, scenarios):
        assert _accepts(step, VERDICT="success passed")
        assert not _accepts(step, VERDICT=f"{result} ")
    assert _accepts(called, RESULTS="success success", VERDICTS="passed passed passed")
    assert not _accepts(called, RESULTS=f"{result} success", VERDICTS=" passed passed")
    assert not _accepts(called, RESULTS=f"success {result}", VERDICTS="passed  ")


def test_the_required_check_fails_when_a_live_job_states_no_verdict() -> None:
    grpc, scenarios, called = _package_steps()
    assert not _accepts(grpc, VERDICT="success ")
    assert not _accepts(scenarios, VERDICT="success ")
    for verdicts in (" passed passed", "passed  passed", "passed passed "):
        assert not _accepts(called, RESULTS="success success", VERDICTS=verdicts)


@pytest.mark.parametrize(
    ("workflow", "job", "step_id"),
    [("ci.yml", "grpc-interop", "live-tests"), ("conformance.yml", "conformance", "live-tests"),
     ("conformance-scenarios.yml", "scenarios", "verdict"), ("honua-gp-eval.yml", "eval", "eval")],
)
def test_a_live_job_states_its_verdict_after_its_tests(workflow: str, job: str, step_id: str) -> None:
    definition = _workflow(workflow)["jobs"][job]
    assert definition["outputs"]["verdict"] == f"${{{{ steps.{step_id}.outputs.verdict }}}}"
    (step,) = (step for step in definition["steps"] if step.get("id") == step_id)
    assert step["run"].rstrip().endswith('echo "verdict=passed" >> "${GITHUB_OUTPUT}"')
    assert "always()" not in str(step.get("if", ""))
    assert "continue-on-error" not in step


def test_the_scenarios_state_their_verdict_after_the_check_of_their_results() -> None:
    steps = _workflow("conformance-scenarios.yml")["jobs"]["scenarios"]["steps"]
    verify, verdict = steps[-2:]
    assert "/sdk-conformance/verify@" in verify["uses"] and "continue-on-error" not in verify
    assert verdict["id"] == "verdict" and "if" not in verdict


PASSED = '<testcase classname="live" name="reads"/>'
SKIPPED = '<testcase classname="live" name="skips"><skipped type="pytest.skip" message="no server"/></testcase>'
KNOWN_GAP = '<testcase classname="live" name="gap"><skipped type="pytest.xfail" message="known"/></testcase>'
FAILED = '<testcase classname="live" name="breaks"><failure message="wrong count"/></testcase>'
BROKEN = '<testcase classname="live" name="starts"><error message="no fixture"/></testcase>'


@pytest.mark.parametrize(
    ("cases", "exit_code"),
    [(PASSED, 0), (PASSED + KNOWN_GAP, 0), ("", 1), (PASSED + SKIPPED, 1), (PASSED + FAILED, 1), (BROKEN, 1)],
    ids=["passed", "known-gap", "empty", "skipped", "failed", "error"],
)
def test_a_report_counts_only_when_every_test_ran(cases: str, exit_code: int, tmp_path: Path) -> None:
    complete, report = tmp_path / "complete.xml", tmp_path / "report.xml"
    complete.write_text(f"<testsuites><testsuite>{PASSED}</testsuite></testsuites>", encoding="utf-8")
    report.write_text(f"<testsuites><testsuite>{cases}</testsuite></testsuites>", encoding="utf-8")
    assert require_live_tests([str(complete), str(report)]) == exit_code


def test_a_missing_report_is_refused(tmp_path: Path) -> None:
    assert require_live_tests([str(tmp_path / "missing.xml")]) == 1
    assert require_live_tests([]) == 1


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
