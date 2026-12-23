"""Run a test as if an optional library were not installed."""

from __future__ import annotations

import sys

import pytest


def hide_libraries(monkeypatch: pytest.MonkeyPatch, *libraries: str) -> None:
    """Make every import of *libraries* and their submodules fail for the rest of the test."""
    loaded = [name for name in sys.modules if name.partition(".")[0] in libraries]
    for name in {*libraries, *loaded}:
        monkeypatch.setitem(sys.modules, name, None)
