"""The documented commands check what CI checks."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
_MYPY_COMMAND = re.compile(r"python -m mypy (?P<packages>packages/[^#\n]+)")


def _checked_packages(document: str) -> list[set[str]]:
    text = (_ROOT / document).read_text(encoding="utf-8")
    return [set(match["packages"].split()) for match in _MYPY_COMMAND.finditer(text)]


@pytest.mark.parametrize("document", ["AGENTS.md", "README.md"])
def test_the_documented_type_check_covers_the_packages_that_ci_checks(document: str) -> None:
    (checked_by_ci,) = _checked_packages(".github/workflows/ci.yml")
    assert _checked_packages(document) == [checked_by_ci]
