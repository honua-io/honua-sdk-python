"""Unit tests for scripts/verify_skills.py and scripts/_skills_checks.py."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import verify_skills
from _skills_checks import SkillContext, check_no_credentials, check_public_api_surface


def _seed_packages(tmp_path: Path) -> None:
    (tmp_path / ".release-please-manifest.json").write_text(
        json.dumps({"packages/honua-sdk": "0.3.3", "packages/honua-admin": "0.3.3", "packages/honua-gp": "0.1.3"}),
        encoding="utf-8",
    )
    for pkg, name, ver in (
        ("packages/honua-sdk", "honua-sdk", "0.3.3"),
        ("packages/honua-admin", "honua-admin", "0.3.3"),
        ("packages/honua-gp", "honua-gp", "0.1.3"),
    ):
        pkg_dir = tmp_path / pkg
        pkg_dir.mkdir(parents=True, exist_ok=True)
        (pkg_dir / "pyproject.toml").write_text(f'[project]\nname = "{name}"\nversion = "{ver}"\n', encoding="utf-8")


def _seed_repo(tmp_path: Path, admitted: dict[str, Any] | None = None) -> Path:
    _seed_packages(tmp_path)
    (tmp_path / "compatibility").mkdir(parents=True, exist_ok=True)
    (tmp_path / "compatibility" / "public-api.json").write_text(
        json.dumps({"modules": {"honua_sdk": {"exports": ["HonuaClient", "Query", "SourceDescriptor"]}}}),
        encoding="utf-8",
    )
    (tmp_path / "README.md").write_text("# Root\n", encoding="utf-8")
    (tmp_path / "scripts").mkdir(parents=True, exist_ok=True)
    (tmp_path / "scripts" / "verify_skills.py").write_text("# stub\n", encoding="utf-8")
    skills_dir = tmp_path / "skills"
    skills_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "schemaVersion": 1,
        "release": "2026.1",
        "serverUrl": "https://demo.honua.io",
        "releaseTagPattern": r"^skills-evidence-\d{4}\.\d+-r\d+$",
        "receiptUrlPrefix": "https://github.com/honua-io/honua-sdk-python/releases/tag/",
        "admittedSkills": admitted or {},
    }
    (skills_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (skills_dir / "README.md").write_text(
        "# Skills\n\n" + verify_skills.README_START + "\nplaceholder\n" + verify_skills.README_END + "\n",
        encoding="utf-8",
    )
    return tmp_path


def _add_valid_skill(root: Path, name: str = "connect-data", extra_body: str = "") -> Path:
    tag = "skills-evidence-2026.1-r1"
    receipt_url = f"https://github.com/honua-io/honua-sdk-python/releases/tag/{tag}"
    skill_text = (
        "---\n"
        f"name: {name}\n"
        "description: Use when querying geospatial layers from a Honua server with honua-sdk.\n"
        'release: "2026.1"\n'
        'sdk: "honua-sdk==0.3.3"\n'
        f'evidence: "{receipt_url}"\n'
        "---\n\n"
        "# Connect to data\n\n"
        "```bash\npip install honua-sdk==0.3.3\n```\n\n"
        "```python\nfrom honua_sdk import HonuaClient, Query\n```\n"
        f"{extra_body}\n"
    )
    skill_dir = root / "skills" / name
    skill_dir.mkdir(parents=True, exist_ok=True)
    skill_path = skill_dir / "SKILL.md"
    skill_path.write_text(skill_text, encoding="utf-8")
    sha = hashlib.sha256(skill_path.read_bytes()).hexdigest()
    manifest_path = root / "skills" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["admittedSkills"][name] = {
        "status": "passed",
        "skillSha256": sha,
        "sdkPackage": "honua-sdk",
        "sdkVersion": "0.3.3",
        "releaseTag": tag,
        "receiptUrl": receipt_url,
        "models": ["model-alpha", "model-beta"],
    }
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    return skill_path


def test_real_repository_passes_gate() -> None:
    code, errors, message = verify_skills.verify_repository(REPO_ROOT)
    assert code == 0, errors
    assert "0 admitted skill(s)" in message


def test_admitted_skill_passes_after_write_readme(tmp_path: Path) -> None:
    root = _seed_repo(tmp_path)
    _add_valid_skill(root)
    code, errors, message = verify_skills.verify_repository(root, mode="write-readme")
    assert code == 0, errors
    assert "1 admitted skill(s)" in message
    code2, errors2, _ = verify_skills.verify_repository(root)
    assert code2 == 0, errors2


def test_unadmitted_skill_directory_is_rejected(tmp_path: Path) -> None:
    root = _seed_repo(tmp_path)
    (root / "skills" / "unproven-skill").mkdir(parents=True)
    (root / "skills" / "unproven-skill" / "SKILL.md").write_text("---\nname: unproven-skill\n---\n", encoding="utf-8")
    code, errors, _ = verify_skills.verify_repository(root)
    assert code == 1
    assert any("unadmitted skill" in err for err in errors)


def test_sha256_drift_after_edit_is_rejected(tmp_path: Path) -> None:
    root = _seed_repo(tmp_path)
    skill_path = _add_valid_skill(root)
    verify_skills.verify_repository(root, mode="write-readme")
    skill_path.write_text(skill_path.read_text(encoding="utf-8") + "\nExtra unverified advice.\n", encoding="utf-8")
    code, errors, _ = verify_skills.verify_repository(root)
    assert code == 1
    assert any("SHA-256" in err for err in errors)


def test_evidence_manifest_rejects_bad_status_models_and_url(tmp_path: Path) -> None:
    root = _seed_repo(tmp_path)
    _add_valid_skill(root)
    manifest_path = root / "skills" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["admittedSkills"]["connect-data"]["status"] = "pending"
    manifest["admittedSkills"]["connect-data"]["models"] = ["single-model"]
    manifest["admittedSkills"]["connect-data"]["receiptUrl"] = "https://example.com/fake"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    code, errors, _ = verify_skills.verify_repository(root)
    assert code == 1
    assert any("status must be 'passed'" in err for err in errors)
    assert any("at least 2 distinct models" in err for err in errors)
    assert any("receiptUrl must equal" in err for err in errors)


def test_pinned_version_mismatch_and_non_exact_installs_rejected(tmp_path: Path) -> None:
    root = _seed_repo(tmp_path)
    extra = '```bash\npip install honua-sdk==0.3.2\npip install "honua-sdk>=0.1"\npip install honua-admin\n```'
    _add_valid_skill(root, extra_body=extra)
    code, errors, _ = verify_skills.verify_repository(root, mode="write-readme")
    assert code == 1
    assert any("pins honua-sdk==0.3.2" in err for err in errors)
    assert any("honua-sdk>=0.1" in err for err in errors)
    assert any("non-exact pip install 'honua-admin'" in err for err in errors)


def test_public_api_only_enforcement_including_submodules() -> None:
    exports = {"honua_sdk": {"HonuaClient"}}
    body = (
        "```python\n"
        "from honua_sdk import HonuaClient, NonExistentSymbol\n"
        "from honua_sdk._http import _encode_path_segment\n"
        "from honua_sdk.ogc import HonuaOgcFeatures, NotInOgc\n"
        "from honua_sdk.not_a_real_module import MissingClass\n"
        "```\n"
        "Avoid packages/honua-sdk/honua_sdk/client.py directly.\n"
    )
    errors = check_public_api_surface(SkillContext(root=REPO_ROOT, rel_file="skills/demo/SKILL.md", body=body), exports)
    assert any("NonExistentSymbol" in err for err in errors)
    assert any("honua_sdk._http" in err for err in errors)
    assert any("NotInOgc" in err for err in errors)
    assert any("not_a_real_module" in err for err in errors)
    assert not any("HonuaOgcFeatures" in err for err in errors)
    assert any("source checkout path" in err for err in errors)


def test_raw_curl_and_missing_file_reference_rejected(tmp_path: Path) -> None:
    root = _seed_repo(tmp_path)
    _add_valid_skill(root, extra_body="Run curl https://demo.honua.io and see docs/does-not-exist.md.")
    code, errors, _ = verify_skills.verify_repository(root, mode="write-readme")
    assert code == 1
    assert any("raw HTTP command" in err for err in errors)
    assert any("does-not-exist.md" in err for err in errors)


def test_credential_literals_and_committed_receipts_rejected(tmp_path: Path) -> None:
    root = _seed_repo(tmp_path)
    (root / "skills" / "sdk-skills-evidence.tar.gz").write_bytes(b"archive")
    secret_errors = check_no_credentials("api_key = 'supersecretvalue1234'", "skills/x/SKILL.md")
    placeholder_errors = check_no_credentials("api_key = '<your-api-key>'", "skills/x/SKILL.md")
    assert len(secret_errors) == 1
    assert placeholder_errors == []
    code, errors, _ = verify_skills.verify_repository(root, mode="write-readme")
    assert code == 1
    assert any("receipt artifacts belong in GitHub Release assets" in err for err in errors)


def test_stale_readme_and_missing_markers_handled_cleanly(tmp_path: Path) -> None:
    root = _seed_repo(tmp_path)
    code, errors, _ = verify_skills.verify_repository(root)
    assert code == 1
    assert any("managed skills table is stale" in err for err in errors)
    (root / "skills" / "README.md").write_text("# Skills without markers\n", encoding="utf-8")
    code2, errors2, _ = verify_skills.verify_repository(root, mode="write-readme")
    assert code2 == 1
    assert any("missing" in err and verify_skills.README_START in err for err in errors2)
