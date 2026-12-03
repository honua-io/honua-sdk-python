"""Whole-tree clean-code budget gate."""

from __future__ import annotations

import importlib.util
import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("check_clean_code_tree", ROOT / "scripts" / "check_clean_code_tree.py")
assert SPEC is not None and SPEC.loader is not None
gate = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(gate)


def test_rules_without_a_budget_allow_no_findings() -> None:
    counts = Counter({"ruff/PLR0913": 2, "clean-code/ticket-reference": 1})

    assert gate.over_budget(counts, {"ruff/PLR0913": 2}) == ["clean-code/ticket-reference"]


def test_counts_at_or_below_budget_pass() -> None:
    assert gate.over_budget(Counter({"ruff/PLR0913": 1}), {"ruff/PLR0913": 2}) == []


def test_report_counts_findings_by_rule_and_lists_unchecked_paths(tmp_path: Path) -> None:
    report = tmp_path / "report.json"
    findings = [{"rule": "ruff/C901"}, {"rule": "ruff/C901"}, {"rule": "ruff/PLR2004"}]
    report.write_text(json.dumps({"findings": findings, "unchecked": ["a.py"]}), encoding="utf-8")

    assert gate.read_report(report) == (Counter({"ruff/C901": 2, "ruff/PLR2004": 1}), ["a.py"])


def test_budget_raised_above_the_base_fails() -> None:
    budget = json.loads(gate.BUDGET.read_text(encoding="utf-8"))
    lower_base = {rule: count - 1 for rule, count in budget.items()}

    assert gate.check(Counter(budget), [], lower_base) == 1
    assert gate.check(Counter(budget), [], budget) == 0


def test_unchecked_paths_fail_the_scan() -> None:
    budget = json.loads(gate.BUDGET.read_text(encoding="utf-8"))

    assert gate.check(Counter(budget), ["broken.py"], budget) == 1


def test_committed_budget_holds_no_comment_rules() -> None:
    budget = json.loads(gate.BUDGET.read_text(encoding="utf-8"))

    assert not {rule for rule in budget if "comment" in rule or rule in {
        "clean-code/ticket-reference", "clean-code/history-comment", "clean-code/reviewer-note", "ruff/ERA001",
    }}
