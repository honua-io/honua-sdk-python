"""Build real Arrow tables, skipping the test when the ``arrow`` extra is not installed."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import pytest


def arrow_table(rows: Sequence[dict[str, Any]]) -> Any:
    """Return *rows* as a :class:`pyarrow.Table`."""
    return pytest.importorskip("pyarrow").Table.from_pylist(list(rows))
