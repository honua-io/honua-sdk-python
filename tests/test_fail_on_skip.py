"""``--fail-on-skip`` turns a skipped test into a failed run."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SKIPS_ONE_TEST = "import pytest\ndef test_it():\n    pytest.skip('no library')\n"
SKIPS_THE_MODULE = "import pytest\npytest.importorskip('no_such_library')\ndef test_it(): pass\n"
FAILS_AS_EXPECTED = "import pytest\n@pytest.mark.xfail(strict=True)\ndef test_it():\n    assert False\n"
PASSES = "def test_it(): pass\n"
_TESTS = Path(__file__).parent


def _run(directory: Path, source: str, *options: str) -> subprocess.CompletedProcess[str]:
    for name in ("conftest.py", "_process_requests.py"):
        shutil.copy(_TESTS / name, directory)
    (directory / "test_a.py").write_text(source, encoding="utf-8")
    (directory / "test_b.py").write_text(PASSES, encoding="utf-8")
    return subprocess.run(  # noqa: S603 -- runs the test files written above
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *options, str(directory)],
        capture_output=True, text=True, cwd=directory, check=False, env={**os.environ, "PYTHONPATH": str(_TESTS.parent)},
    )


@pytest.mark.parametrize("source", [SKIPS_ONE_TEST, SKIPS_THE_MODULE])
def test_a_skip_fails_the_run_on_request(tmp_path: Path, source: str) -> None:
    run = _run(tmp_path, source, "--fail-on-skip")
    assert run.returncode == pytest.ExitCode.TESTS_FAILED, run.stdout
    assert "refused by --fail-on-skip" in run.stdout
    assert "test_a.py" in run.stdout


@pytest.mark.parametrize(
    ("source", "options"),
    [(SKIPS_ONE_TEST, []), (FAILS_AS_EXPECTED, ["--fail-on-skip"]), (PASSES, ["--fail-on-skip"])],
)
def test_other_runs_pass(tmp_path: Path, source: str, options: list[str]) -> None:
    run = _run(tmp_path, source, *options)
    assert run.returncode == pytest.ExitCode.OK, run.stdout
