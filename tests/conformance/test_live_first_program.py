"""Check that the first program of ``llms.txt`` runs as written against the seeded server."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from _doc_examples import python_blocks
from honua_sdk import HonuaClient

pytestmark = [pytest.mark.integration, pytest.mark.conformance]


def test_the_first_program_prints_rows_of_the_layer(conformance_client: HonuaClient, tmp_path: Path) -> None:
    index = Path(__file__).resolve().parents[2] / "docs" / "llms.txt"
    ((_line, program),) = python_blocks(index.read_text(encoding="utf-8"))
    run = subprocess.run(  # noqa: S603 -- runs the documented program with this interpreter
        [sys.executable, "-c", program], cwd=tmp_path, capture_output=True, text=True, timeout=60, check=False
    )
    assert run.returncode == 0, run.stderr
    assert run.stdout.strip()
