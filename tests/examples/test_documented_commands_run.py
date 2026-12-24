"""Every script command in the documentation runs against the offline server."""

from __future__ import annotations

import re
import runpy
import shlex
import sys
from pathlib import Path

import pytest

for _library in ("geopandas", "grpc", "matplotlib", "pyarrow", "pyproj"):
    pytest.importorskip(_library)

from tests.doc_server.session import ENVIRONMENT, offline_session

ROOT = Path(__file__).resolve().parents[2]
EXAMPLES = ROOT / "examples"
_PAGES = [ROOT / "README.md", *sorted(EXAMPLES.rglob("*.md")), *sorted((ROOT / "docs").rglob("*.md"))]
_TABLE_COMMAND = re.compile(r"`python (examples/[^`]+)`")
_BLOCK_COMMAND = re.compile(r"^(?:\w+=\S+ )*python (examples/.+)$", re.MULTILINE)
_REJECTED_ROWS = 1


def _commands(page: Path) -> list[str]:
    text = page.read_text(encoding="utf-8")
    return _TABLE_COMMAND.findall(text) + _BLOCK_COMMAND.findall(text.replace("\\\n", " "))


_README_COMMANDS = _commands(EXAMPLES / "README.md")
_COMMANDS = sorted({command for page in _PAGES for command in _commands(page)})
_SCRIPTS = {
    path.relative_to(ROOT).as_posix()
    for path in EXAMPLES.rglob("*.py")
    if 'if __name__ == "__main__":' in path.read_text(encoding="utf-8")
}
_AREA = (
    '{"type":"FeatureCollection","features":[{"type":"Feature","properties":{"zone":"A"},"geometry":'
    '{"type":"Polygon","coordinates":[[[-158,21],[-157,21],[-157,22],[-158,21]]]}}]}'
)
_READER_VALUES = {
    "--process-id <id>": "--process-id surface.slope",
    "--inputs-json <json>": "--inputs-json '{}'",
    "--storage-layer-id <id>": "--storage-layer-id 7",
    "--group-by-field <field>": "--group-by-field zone",
    "--clip-aoi-json <json>": f"--clip-aoi-json '{_AREA}'",
}


def _arguments(command: str) -> list[str]:
    for placeholder, value in _READER_VALUES.items():
        command = command.replace(placeholder, value)
    assert "<" not in command, f"{command} has a placeholder without a value"
    return shlex.split(command)


def _run(script: str) -> int | str:
    try:
        runpy.run_path(str(ROOT / script), run_name="__main__")
    except SystemExit as stopped:
        return stopped.code or 0
    return 0


def test_the_readme_has_a_command_for_every_script() -> None:
    assert {shlex.split(command)[0] for command in _README_COMMANDS} == _SCRIPTS


@pytest.mark.parametrize("command", _COMMANDS, ids=lambda command: " ".join(command.split()))
def test_a_documented_command_runs(
    command: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for name, value in {**ENVIRONMENT, "HONUA_MAP_SERVICE_ID": "basemap"}.items():
        monkeypatch.setenv(name, value)
    arguments = _arguments(command)
    monkeypatch.setattr(sys, "argv", arguments)

    with offline_session() as server:
        exit_code = _run(arguments[0])

    expected = _REJECTED_ROWS if arguments[0] == "examples/data_quality_report.py" else 0
    assert exit_code == expected, capsys.readouterr().err
    assert server.unanswered == []
