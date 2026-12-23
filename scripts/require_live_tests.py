"""Fail a live job unless every JUnit report it names holds tests and none of them was skipped.

A test marked as an expected failure of a known server gap did run, so it does not count as skipped.
"""

from __future__ import annotations

import sys
from pathlib import Path
from xml.etree import ElementTree


def problems_in(report: Path) -> list[str]:
    if not report.is_file():
        return [f"{report} does not exist"]
    cases = list(ElementTree.parse(report).getroot().iter("testcase"))  # noqa: S314 -- written by this job's pytest run.
    problems = [] if cases else [f"{report} holds no test"]
    for case in cases:
        name = f"{case.get('classname')}::{case.get('name')}"
        if case.find("failure") is not None or case.find("error") is not None:
            problems.append(f"{name} failed")
        skipped = case.find("skipped")
        if skipped is not None and skipped.get("type") != "pytest.xfail":
            problems.append(f"{name} was skipped: {skipped.get('message')}")
    return problems


def main(arguments: list[str]) -> int:
    if not arguments:
        print("::error::name at least one JUnit report")
        return 1
    problems = [problem for argument in arguments for problem in problems_in(Path(argument))]
    for problem in problems:
        print(f"::error::{problem}")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
