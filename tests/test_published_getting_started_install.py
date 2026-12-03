"""Getting-started release installs stay on the admitted published package.

The executable-docs gate must not run source-checkout fences: a direct-origin
install replaces the admitted package, and release qualification refuses that
origin even when the version string matches.
"""
from __future__ import annotations

from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[1]
DOCUMENTS = ("README.md", "INSTALL.md")
FENCE = re.compile(r"^```([^\n]*)\n(.*?)^```[ \t]*$", re.MULTILINE | re.DOTALL)
SKIP = re.compile(
    r"<!--\s*doc-run:\s*skip\s+reason=\"[^\"]+\"\s*-->\s*$",
    re.MULTILINE,
)
DIRECT_ORIGIN = re.compile(
    r"git\s+clone\b|pip\s+install\s+-e\b|pip\s+install\s+\.?/?packages/|pip\s+install\s+\"\./packages/",
)


def _release_fences(text: str) -> list[tuple[str, str, str]]:
    """Return (info, preceding, code) for each fence."""
    found = []
    cursor = 0
    for match in FENCE.finditer(text):
        found.append((match.group(1), text[cursor:match.start()], match.group(2)))
        cursor = match.end()
    return found


def test_release_install_fences_use_the_published_package() -> None:
    for name in DOCUMENTS:
        text = (ROOT / name).read_text(encoding="utf-8")
        release_installs = []
        for info, preceding, code in _release_fences(text):
            if info.strip().split()[0] not in {"bash", "sh", "shell"}:
                continue
            if SKIP.search(preceding):
                continue
            assert DIRECT_ORIGIN.search(code) is None, name
            if "pip install" in code and "honua-sdk" in code:
                release_installs.append(code)
        assert release_installs, name
        assert any(re.search(r"^pip install honua-sdk\b", line) or 'pip install "honua-sdk' in line
                   for code in release_installs for line in code.splitlines()), name
