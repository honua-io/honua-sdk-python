"""The live tests need no stand-in for the server's checks: the server itself checks each request."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _server_contract() -> None:
    """Replace the offline check of the same name."""
