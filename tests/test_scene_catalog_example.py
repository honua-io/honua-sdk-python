"""Smoke coverage for the scene example's SDK flow and offline boundary."""

import runpy
from pathlib import Path

import pytest

from examples import scene_catalog


def test_offline_scene_catalog(monkeypatch, capsys, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HONUA_BASE_URL", "https://must-not-be-contacted.invalid")
    monkeypatch.setenv("HONUA_API_KEY", "must-not-be-used")
    monkeypatch.setattr("sys.argv", ["scene_catalog.py", "--offline"])
    with pytest.raises(SystemExit) as result:
        runpy.run_path(str(Path(scene_catalog.__file__).resolve()), run_name="__main__")
    assert result.value.code == 0
    output = capsys.readouterr().out
    assert "OFFLINE: synthetic" in output
    assert "Scenes: 1" in output
    assert "Selected: synthetic-city: Synthetic city" in output
    assert 'Root bounding volume: {"region":' in output
    assert "Root child count: 1" in output
    assert "synthetic-secret" not in output
    assert "#private" not in output


def test_live_scene_catalog_requires_deployment(monkeypatch, capsys):
    monkeypatch.delenv("HONUA_BASE_URL", raising=False)
    with pytest.raises(SystemExit) as result:
        scene_catalog.main([])
    assert result.value.code == 2
    assert "Set HONUA_BASE_URL" in capsys.readouterr().err


def test_empty_catalog_reports_actionable_error(monkeypatch, capsys):
    import httpx

    monkeypatch.setattr(
        scene_catalog, "offline_transport",
        lambda: httpx.MockTransport(lambda request: httpx.Response(200, json={"scenes": []})),
    )
    with pytest.raises(SystemExit) as result:
        scene_catalog.main(["--offline"])
    assert result.value.code == 2
    assert "no 3D Tiles scenes" in capsys.readouterr().err
