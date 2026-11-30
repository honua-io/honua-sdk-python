#!/usr/bin/env python3
"""Paired-run skills benchmark validator, candidate linter, and receipt packager."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

EVAL_DIR = Path(__file__).resolve().parent
SCRIPTS_DIR = EVAL_DIR.parent
REPO_ROOT = SCRIPTS_DIR.parent
CANDIDATES_DIR = EVAL_DIR / "candidates"

for _entry in (str(SCRIPTS_DIR), str(EVAL_DIR)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from _skills_checks import (  # noqa: E402
    SkillContext,
    check_no_credentials,
    check_package_versions,
    check_public_api_surface,
    check_references,
    load_package_versions,
    load_public_api_exports,
    parse_frontmatter,
)
from grader import (  # noqa: E402
    DEFAULT_PREREG,
    compare_fingerprints,
    evaluate_paired_runs,
    grade_connect_data_report,
    grade_map_app_report,
    load_preregistration,
    resolve_sdk_version,
)

MIN_DESCRIPTION_LEN = 20
REDACT_KEY_MARKERS = ("token", "secret", "password", "api_key", "apikey", "authorization", "cookie")


@dataclass(frozen=True)
class CandidateLintResult:
    """Validation outcome for one candidate skill directory."""

    name: str
    path: str
    sha256: str
    errors: tuple[str, ...]


def _validate_candidate_frontmatter(
    fields: dict[str, str | list[str]],
    skill_name: str,
    prereg: dict[str, Any],
) -> list[str]:
    rel_file = f"scripts/skills_eval/candidates/{skill_name}/SKILL.md"
    errors: list[str] = []
    if fields.get("name") != skill_name:
        errors.append(f"{rel_file}: frontmatter name {fields.get('name')!r} must match '{skill_name}'")
    desc = fields.get("description")
    if not isinstance(desc, str) or len(desc.strip()) < MIN_DESCRIPTION_LEN:
        errors.append(f"{rel_file}: frontmatter description must be >= {MIN_DESCRIPTION_LEN} chars")
    if fields.get("release") != prereg["release"]:
        errors.append(f"{rel_file}: frontmatter release {fields.get('release')!r} != {prereg['release']!r}")
    expected_sdk = f"{prereg['sdk']['package']}=={resolve_sdk_version(prereg, REPO_ROOT)}"
    if fields.get("sdk") != expected_sdk:
        errors.append(f"{rel_file}: frontmatter sdk {fields.get('sdk')!r} must equal {expected_sdk!r}")
    if fields.get("status") != "candidate":
        errors.append(f"{rel_file}: candidate skill must declare status: candidate")
    return errors


def lint_candidate(skill_name: str, candidates_dir: Path = CANDIDATES_DIR) -> CandidateLintResult:
    """Validate one candidate SKILL.md against offline skill checks and preregistration."""
    prereg = load_preregistration(DEFAULT_PREREG)
    versions, ver_errors = load_package_versions(REPO_ROOT)
    public_exports = load_public_api_exports(REPO_ROOT)
    skill_path = candidates_dir / skill_name / "SKILL.md"
    rel_file = skill_path.relative_to(REPO_ROOT).as_posix()
    if not skill_path.is_file():
        return CandidateLintResult(skill_name, rel_file, "", (f"{rel_file}: file not found",))
    raw_bytes = skill_path.read_bytes()
    digest = hashlib.sha256(raw_bytes).hexdigest()
    errors: list[str] = list(ver_errors)
    if skill_name not in prereg.get("tasks", {}):
        errors.append(f"{rel_file}: '{skill_name}' is not a preregistered task in preregistration.json")
    fields, body, fm_errors = parse_frontmatter(raw_bytes.decode("utf-8"), rel_file)
    errors.extend(fm_errors)
    if fields is not None:
        errors.extend(_validate_candidate_frontmatter(fields, skill_name, prereg))
        ctx = SkillContext(root=REPO_ROOT, rel_file=rel_file, body=body)
        _, pin_errors = check_package_versions(ctx, versions)
        errors.extend(check_references(ctx))
        errors.extend(check_public_api_surface(ctx, public_exports))
        errors.extend(pin_errors)
        errors.extend(check_no_credentials(body, rel_file))
    return CandidateLintResult(skill_name, rel_file, digest, tuple(errors))


def lint_all_candidates(candidates_dir: Path = CANDIDATES_DIR) -> list[CandidateLintResult]:
    """Lint every candidate skill under ``candidates_dir``."""
    if not candidates_dir.is_dir():
        return []
    names = sorted(entry.name for entry in candidates_dir.iterdir() if entry.is_dir())
    return [lint_candidate(name, candidates_dir) for name in names]


def _require_non_negative_float(arm: dict[str, Any], key: str) -> float:
    raw = arm.get(key)
    if isinstance(raw, bool) or not isinstance(raw, int | float):
        raise ValueError(f"Paired-run arm field {key!r} must be a non-negative finite number.")
    value = float(raw)
    if not math.isfinite(value) or value < 0.0:
        raise ValueError(f"Paired-run arm field {key!r} must be a non-negative finite number.")
    return value


def _require_model_name(arm: dict[str, Any]) -> str:
    raw = arm.get("model")
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("Paired-run arm must declare a non-empty 'model' string.")
    return raw.strip()


def _validate_scored_counts(arm: dict[str, Any], expected_total: int) -> tuple[int, int]:
    passed = arm.get("passed")
    total = arm.get("total")
    if isinstance(passed, bool) or not isinstance(passed, int) or isinstance(total, bool) or not isinstance(total, int):
        raise ValueError("Scored arm 'passed' and 'total' must be integers.")
    if total != expected_total:
        raise ValueError(
            f"Scored arm total ({total}) must match preregistered requiredChecks count ({expected_total})."
        )
    if not (0 <= passed <= total):
        raise ValueError(f"Scored arm passed ({passed}) must be between 0 and {total}.")
    return passed, total


def _grade_arm(skill: str, arm: dict[str, Any], context: tuple[int, dict[str, Any] | None]) -> dict[str, Any]:
    expected_total, oracle = context
    model = _require_model_name(arm)
    wall_seconds = _require_non_negative_float(arm, "wallSeconds")
    cost_usd = _require_non_negative_float(arm, "costUsd")
    if "report" in arm:
        if oracle is None:
            raise ValueError("Paired-run arm contains a raw 'report' but no --oracle payload was supplied.")
        grade = (
            grade_map_app_report(arm["report"], oracle)
            if skill == "build-a-map-app"
            else grade_connect_data_report(arm["report"], oracle)
        )
        return {
            "model": model,
            "passed": grade["passed"],
            "total": grade["total"],
            "wallSeconds": wall_seconds,
            "costUsd": cost_usd,
            "checks": grade["checks"],
        }
    passed, total = _validate_scored_counts(arm, expected_total)
    return {
        "model": model,
        "passed": passed,
        "total": total,
        "wallSeconds": wall_seconds,
        "costUsd": cost_usd,
    }


def evaluate_bundle(bundle: dict[str, Any], oracle: dict[str, Any] | None = None) -> dict[str, Any]:
    """Validate and score a paired-run results bundle against preregistered bars."""
    prereg = load_preregistration(DEFAULT_PREREG)
    skill = str(bundle.get("skill", ""))
    task = prereg.get("tasks", {}).get(skill)
    if task is None:
        raise ValueError(f"Unknown preregistered skill {skill!r}.")
    expected_total = len(task["requiredChecks"])
    drift = compare_fingerprints(bundle["serverBefore"], bundle["serverAfter"])
    grade_context = (expected_total, oracle)
    with_skill = [_grade_arm(skill, arm, grade_context) for arm in bundle["withSkill"]]
    unaided = [_grade_arm(skill, arm, grade_context) for arm in bundle["unaided"]]
    if Counter(arm["model"] for arm in with_skill) != Counter(arm["model"] for arm in unaided):
        raise ValueError("Paired evaluation arms must contain matching per-model run counts.")
    models = sorted({arm["model"] for arm in with_skill})
    min_models = int(prereg["bars"]["minDistinctModels"])
    threshold = float(prereg["bars"]["tieImprovementThreshold"])
    verdict = evaluate_paired_runs(with_skill, unaided, threshold=threshold)
    models_ok = len(models) >= min_models
    zero_drift = not drift
    ship = bool(verdict["ship"]) and models_ok and zero_drift
    return {
        "skill": skill,
        "release": prereg["release"],
        "sdkPackage": prereg["sdk"]["package"],
        "sdkVersion": resolve_sdk_version(prereg, REPO_ROOT),
        "distinctModels": models,
        "minDistinctModelsMet": models_ok,
        "serverDrift": drift,
        "evaluation": verdict,
        "ship": ship,
    }


def _redact(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: _redact(item)
            for key, item in value.items()
            if not any(marker in key.lower() for marker in REDACT_KEY_MARKERS)
        }
    if isinstance(value, list):
        return [_redact(item) for item in value]
    return value


def write_redacted_receipt(summary: dict[str, Any], out_dir: Path) -> Path:
    """Write a redacted evaluation summary and SHA-256 manifest outside ``skills/``."""
    resolved = out_dir.resolve()
    skills_root = (REPO_ROOT / "skills").resolve()
    if resolved == skills_root or skills_root in resolved.parents:
        raise ValueError("Receipt artifacts must never be written inside skills/; use a temporary release directory.")
    resolved.mkdir(parents=True, exist_ok=True)
    summary_path = resolved / f"{summary['skill']}-evaluation-summary.json"
    redacted_bytes = (json.dumps(_redact(summary), indent=2, sort_keys=True) + "\n").encode("utf-8")
    summary_path.write_bytes(redacted_bytes)
    digest = hashlib.sha256(redacted_bytes).hexdigest()
    manifest_path = resolved / "manifest.sha256"
    manifest_path.write_text(f"{digest}  {summary_path.name}\n", encoding="utf-8")
    return summary_path


def _cmd_lint_candidates() -> int:
    results = lint_all_candidates()
    if not results:
        print("No candidate skills found under scripts/skills_eval/candidates/.", file=sys.stderr)
        return 1
    failures: list[str] = []
    for item in results:
        if item.errors:
            failures.extend(item.errors)
        else:
            print(f"OK {item.name} ({item.path}) sha256={item.sha256}")
    if failures:
        for err in failures:
            print(f"- {err}", file=sys.stderr)
        return 1
    return 0


def _cmd_evaluate(args: argparse.Namespace) -> int:
    bundle = json.loads(Path(args.results).read_text(encoding="utf-8"))
    oracle = json.loads(Path(args.oracle).read_text(encoding="utf-8")) if args.oracle else None
    summary = evaluate_bundle(bundle, oracle)
    if args.receipt_dir:
        write_redacted_receipt(summary, Path(args.receipt_dir))
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0 if summary["ship"] else 1


def build_parser() -> argparse.ArgumentParser:
    """Construct the benchmark runner CLI argument parser."""
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("lint-candidates", help="Validate draft candidate skills against offline skill checks.")
    eval_cmd = sub.add_parser("evaluate", help="Score paired-run results against preregistered bars.")
    eval_cmd.add_argument("--results", required=True, help="Path to paired-run JSON bundle.")
    eval_cmd.add_argument("--oracle", help="Optional oracle JSON payload when grading raw reports.")
    eval_cmd.add_argument("--receipt-dir", help="Optional output directory (outside skills/) for redacted receipts.")
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entry point."""
    args = build_parser().parse_args(argv)
    if args.command == "lint-candidates":
        return _cmd_lint_candidates()
    return _cmd_evaluate(args)


if __name__ == "__main__":
    raise SystemExit(main())
