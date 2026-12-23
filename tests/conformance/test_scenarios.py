"""Records what this SDK observes in every shared conformance scenario that applies to it.

The suite's own checker decides whether the recorded run is green, so a scenario that fails here is written to the
results file with its observations and does not stop the run.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Iterator
from importlib.metadata import version
from pathlib import Path
from typing import Any

import pytest

from scenario_runner.catalog import SCENARIO_STEPS
from scenario_runner.environment import (
    ENVIRONMENT_VARIABLE,
    RESULTS_VARIABLE,
    SDK_KEY,
    Attempt,
    Environment,
    ScenarioRun,
)


def _sends_an_invalid_token(case: Any) -> bool:
    """The server locks out an address after repeated bad credentials, so these cases run after all others."""
    return case.parameters.get("failure") == "bad-token" or "badTokenTypedError" in case.scenario["observations"]


ENVIRONMENT = Environment.from_process()
CASES = sorted(ENVIRONMENT.applicable_cases(), key=_sends_an_invalid_token) if ENVIRONMENT else []

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(ENVIRONMENT is None, reason=f"set {ENVIRONMENT_VARIABLE} to run the conformance scenarios"),
]


def _case_name(case: Any) -> str:
    return "-".join([case.scenario["id"], case.transport, *(str(value) for value in case.parameters.values())])


@pytest.fixture(scope="module")
def results() -> Iterator[list[dict[str, Any]]]:
    recorded: list[dict[str, Any]] = []
    yield recorded
    package = {"packageVersion": version("honua-sdk")} if ENVIRONMENT.tests_a_published_package else {}
    document = {"sdk": SDK_KEY, "suiteVersion": ENVIRONMENT.scenarios["version"], **package, "results": recorded}
    path = Path(os.environ.get(RESULTS_VARIABLE, "artifacts/conformance/scenario-results.json"))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, indent=2), encoding="utf-8")


@pytest.fixture
def scenario_run(case: Any, tmp_path: Path) -> Iterator[ScenarioRun]:
    writes = not {"editable", "replica"}.isdisjoint(case.scenario["layers"])
    ENVIRONMENT.proxy.clear_faults()
    if writes:
        ENVIRONMENT.change_data("reset")
    yield ScenarioRun(ENVIRONMENT, case.transport, case.parameters, tmp_path)
    ENVIRONMENT.proxy.clear_faults()


@pytest.mark.parametrize("case", CASES, ids=_case_name)
def test_scenario_is_recorded(case: Any, scenario_run: ScenarioRun, results: list[dict[str, Any]]) -> None:
    started = time.monotonic()
    with Attempt() as attempt:
        SCENARIO_STEPS[case.scenario["id"]](scenario_run)
    problem = attempt.error and f"{type(attempt.error).__name__}: {attempt.error}"
    broken = ENVIRONMENT.broken_assertions(case, scenario_run.observations)
    message = "; ".join(filter(None, [problem, *scenario_run.notes]))
    result = {
        "scenario": case.scenario["id"],
        "transport": case.transport,
        **({"parameters": case.parameters} if case.parameters else {}),
        "status": "failed" if problem or broken else "passed",
        "observations": scenario_run.observations,
        "durationSeconds": round(time.monotonic() - started, 3),
        **({"message": message[:2000]} if message else {}),
    }
    results.append(result)
    if result["status"] == "failed":
        print(json.dumps({**result, "broken": [assertion["actual"] for assertion in broken if "actual" in assertion]}))
