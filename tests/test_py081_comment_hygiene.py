"""Guard against false per-call claims and historical wording in package docstrings."""

from __future__ import annotations

import re
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_TARGETS = (
    _ROOT / "packages/honua-sdk/honua_sdk",
    _ROOT / "packages/honua-admin/honua_admin",
    _ROOT / "packages/honua-gp/honua_gp",
)
_BANNED_PATTERNS = (
    re.compile(r"\bexposed on every method\b", re.IGNORECASE),
    re.compile(r"\bhistorically duplicated\b", re.IGNORECASE),
    re.compile(r"\bformer single-file\b", re.IGNORECASE),
)


def test_source_docstrings_have_no_false_or_historical_wording() -> None:
    hits: list[str] = []
    for base in _TARGETS:
        for path in sorted(base.rglob("*.py")):
            rel = path.relative_to(_ROOT).as_posix()
            if "_generated" in rel:
                continue
            text = path.read_text(encoding="utf-8")
            for pattern in _BANNED_PATTERNS:
                if pattern.search(text):
                    hits.append(f"{rel}: matched {pattern.pattern!r}")
    assert not hits, "Stale/historical comment wording found:\n" + "\n".join(hits)
