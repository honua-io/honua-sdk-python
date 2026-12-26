"""Guard capability claims, package maturity labels, policy agreement, and CHANGELOG accuracy."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

_STATUS_CLASSIFIER = re.compile(r"Development Status :: \d+ - (Alpha|Beta|Production/Stable)")
_README_STATUS = re.compile(r"\*\*Status:\s*(Alpha|Beta|Production/Stable)\s*\(`0\.x`\)\.\*\*")


def _package_status(package_dir: Path) -> str:
    data = tomllib.loads((package_dir / "pyproject.toml").read_text(encoding="utf-8"))
    for classifier in data["project"]["classifiers"]:
        match = _STATUS_CLASSIFIER.fullmatch(classifier)
        if match is not None:
            return match.group(1)
    raise AssertionError(f"Missing Development Status classifier in {package_dir / 'pyproject.toml'}")


def test_readme_status_matches_pyproject_classifiers() -> None:
    sdk_status = _package_status(ROOT / "packages" / "honua-sdk")
    admin_status = _package_status(ROOT / "packages" / "honua-admin")
    gp_status = _package_status(ROOT / "packages" / "honua-gp")

    for pkg_name, expected in (("honua-sdk", sdk_status), ("honua-admin", admin_status)):
        readme = (ROOT / "packages" / pkg_name / "README.md").read_text(encoding="utf-8")
        match = _README_STATUS.search(readme)
        assert match is not None, f"Missing status line in packages/{pkg_name}/README.md"
        assert match.group(1) == expected, f"packages/{pkg_name}/README.md disagrees with pyproject.toml"

    root_readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert f"{sdk_status} (`0.x`) for `honua-sdk` and `honua-admin`" in root_readme
    assert f"{gp_status} (`0.x`) for `honua-gp`" in root_readme


def test_capability_claims_match_implementation() -> None:
    root_readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "zero-copy" not in root_readme.lower()

    docs_index = (ROOT / "docs" / "index.md").read_text(encoding="utf-8")
    assert "OData, and WFS protocols." not in docs_index
    assert "OData, and gRPC protocols." in docs_index

    zarr_doc = (ROOT / "docs" / "zarr-routing-pmtiles.md").read_text(encoding="utf-8")
    assert "stores and chunks" not in zarr_doc.lower()
    assert "datacubes and chunks" not in zarr_doc.lower()

    zarr_src = (ROOT / "packages" / "honua-sdk" / "honua_sdk" / "protocols" / "zarr.py").read_text(encoding="utf-8")
    assert "metadata, and chunk client" not in zarr_src.lower()


def test_policy_pages_agree_on_contributions_and_issues() -> None:
    contributing = (ROOT / ".github" / "CONTRIBUTING.md").read_text(encoding="utf-8").lower()
    root_readme = (ROOT / "README.md").read_text(encoding="utf-8").lower()

    for name, text in ((".github/CONTRIBUTING.md", contributing), ("README.md", root_readme)):
        assert "does not accept" in text and "code contributions" in text, name
        assert "bug reports" in text and "feature requests" in text, name


def test_root_changelog_matches_current_api_and_packages() -> None:
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    for pkg in ("honua-sdk", "honua-admin", "honua-gp"):
        assert f"packages/{pkg}/CHANGELOG.md" in changelog

    assert "0.1.x → 0.2.x (planned)" not in changelog
    assert "deprecated in 0.1.x" not in changelog
    assert "removed in 0.2.x" not in changelog
    assert "iter_query(" not in changelog
    assert re.search(r"Query\([^)]*\bout_fields=", changelog) is None
    assert re.search(r"Query\([^)]*\breturn_geometry=", changelog) is None
    assert "every protocol" not in changelog.lower()
