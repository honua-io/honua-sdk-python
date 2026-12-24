"""The user guides talk to users of the SDK, and not about how decisions are made inside the project."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

_REPOSITORY = Path(__file__).resolve().parent.parent
_GUIDES = [_REPOSITORY / "README.md", *sorted((_REPOSITORY / "docs").glob("*.md"))]
_INTERNAL_WORDING = re.compile(r"\b(founder|founder's|owner decision|internal decision)\b", re.IGNORECASE)


@pytest.mark.parametrize("guide", _GUIDES, ids=lambda guide: guide.name)
def test_a_guide_contains_no_internal_wording(guide: Path) -> None:
    assert _INTERNAL_WORDING.findall(guide.read_text(encoding="utf-8")) == []
