"""Run a test as if an optional library were not installed."""

from __future__ import annotations

import sys

import pytest

DECODER_LIBRARIES = ("imagecodecs", "zstandard", "PIL", "rasterio")


def hide_libraries(monkeypatch: pytest.MonkeyPatch, *libraries: str) -> None:
    """Make every import of *libraries* and their submodules fail for the rest of the test."""
    loaded = [name for name in sys.modules if name.partition(".")[0] in libraries]
    for name in {*libraries, *loaded}:
        monkeypatch.setitem(sys.modules, name, None)


def use_only_decoder(monkeypatch: pytest.MonkeyPatch, library: str) -> None:
    """Leave *library* as the only optional tile decoder."""
    pytest.importorskip(library)
    hide_libraries(monkeypatch, *(other for other in DECODER_LIBRARIES if other != library))
