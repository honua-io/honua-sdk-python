"""Hold whole-tree clean-code findings to per-rule budgets that may only shrink."""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

BUDGET = Path(__file__).resolve().parent / "clean-code-tree-budget.json"


def read_report(report: Path) -> tuple[Counter[str], list[str]]:
    """Return finding counts by rule and the paths the scanner could not check."""
    document = json.loads(report.read_text(encoding="utf-8"))
    return Counter(finding["rule"] for finding in document["findings"]), list(document["unchecked"])


def read_budget(path: Path) -> dict[str, int]:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def over_budget(counts: Counter[str] | dict[str, int], budget: dict[str, int]) -> list[str]:
    return sorted(rule for rule, count in counts.items() if count > budget.get(rule, 0))


def print_table(counts: Counter[str], budget: dict[str, int]) -> None:
    print(f"{'rule':<36} {'found':>6} {'budget':>7}")
    for rule in sorted(set(counts) | set(budget)):
        print(f"{rule:<36} {counts.get(rule, 0):>6} {budget.get(rule, 0):>7}")
    print(f"{'total':<36} {sum(counts.values()):>6} {sum(budget.values()):>7}")


def report_errors(title: str, messages: list[str]) -> None:
    for message in messages:
        print(f"::error title={title}::{message}")


def check(counts: Counter[str], unchecked: list[str], ceiling: dict[str, int]) -> int:
    budget = read_budget(BUDGET)
    print_table(counts, budget)
    raised = [f"{rule} budget rose to {budget[rule]} from {ceiling.get(rule, 0)}" for rule in over_budget(budget, ceiling)]
    exceeded = [f"{rule} has {counts[rule]} findings; budget is {budget.get(rule, 0)}" for rule in over_budget(counts, budget)]
    report_errors("Clean code budget raised", raised)
    report_errors("Clean code (whole tree)", exceeded)
    report_errors("Clean code scan incomplete", [f"{path} was not checked" for path in unchecked])
    return int(bool(raised or exceeded or unchecked))


def update(counts: Counter[str]) -> int:
    raised = over_budget(counts, read_budget(BUDGET))
    if raised and BUDGET.is_file():
        print(f"Refusing to raise the budget for {', '.join(raised)}; fix those findings instead.")
        return 1
    BUDGET.write_text(json.dumps(dict(sorted(counts.items())), indent=2) + "\n", encoding="utf-8")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, help="JSON written by check_clean_code.py --json")
    parser.add_argument("--ceiling", type=Path, help="Budget file from the PR base; the budget may not exceed it")
    parser.add_argument("--update", action="store_true", help="Lower the budget to this report's counts")
    options = parser.parse_args()
    counts, unchecked = read_report(options.report)
    if options.update:
        return update(counts)
    has_ceiling = options.ceiling is not None and options.ceiling.is_file()
    ceiling = read_budget(options.ceiling) if has_ceiling else read_budget(BUDGET)
    return check(counts, unchecked, ceiling)


if __name__ == "__main__":
    sys.exit(main())
