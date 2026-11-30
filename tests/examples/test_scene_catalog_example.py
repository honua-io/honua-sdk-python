"""Smoke tests for ``examples/scene_catalog.py`` using the offline fixture."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import httpx
import pytest

from examples.scene_catalog import (
    DEFAULT_BASE_URL,
    DEFAULT_FIXTURE_PATH,
    SceneCatalogOptions,
    build_offline_transport,
    build_parser,
    format_report,
    inspect_scene_catalog,
    load_offline_fixture,
    main,
    summarize_tileset,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = REPO_ROOT / "examples" / "scene_catalog.py"


def test_offline_scene_catalog_lists_resolves_and_summarizes_tileset() -> None:
    report = inspect_scene_catalog(SceneCatalogOptions(offline=True))

    assert len(report.scenes) >= 1
    assert report.selected_scene.id == "downtown-honolulu"
    assert report.resolution.tileset_url == "https://demo.honua.io/scenes/downtown-honolulu/tileset.json"
    assert report.tileset_summary.asset_version == "1.1"
    assert report.tileset_summary.bounding_volume_kind == "region"
    assert len(report.tileset_summary.bounding_volume_values) == 6
    assert report.tileset_summary.child_count == 2
    assert report.tileset_summary.content_count == 3
    assert report.i3s_layer is None

    rendered = format_report(report)
    assert "downtown-honolulu" in rendered
    assert "Root bounding volume: region=[" in rendered
    assert "Root child count: 2" in rendered
    assert "I3S SceneServer layer document:" not in rendered


def test_offline_scene_catalog_with_i3s_prints_layer_document(capsys: pytest.CaptureFixture[str]) -> None:
    exit_code = main(["--offline", "--i3s"])
    output = capsys.readouterr().out

    assert exit_code == 0
    assert "Scenes (1):" in output
    assert "downtown-honolulu" in output
    assert "Root bounding volume: region=[" in output
    assert "Root child count: 2" in output
    assert "I3S SceneServer layer document:" in output
    assert '"layerType": "3DObject"' in output


def test_cli_script_offline_exits_zero_and_prints_scene() -> None:
    completed = subprocess.run(  # noqa: S603 -- sys.executable + literal script path
        [sys.executable, str(SCRIPT_PATH), "--offline"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr
    assert "Scenes (1):" in completed.stdout
    assert "downtown-honolulu" in completed.stdout
    assert "Root bounding volume:" in completed.stdout
    assert "Root child count: 2" in completed.stdout


def test_summarize_tileset_handles_box_and_missing_children() -> None:
    summary = summarize_tileset(
        {
            "asset": {"version": "1.0"},
            "root": {
                "boundingVolume": {"box": [0, 0, 0, 10, 0, 0, 0, 10, 0, 0, 0, 10]},
                "geometricError": 16.0,
            },
        }
    )

    assert summary.asset_version == "1.0"
    assert summary.geometric_error == 16.0
    assert summary.bounding_volume_kind == "box"
    assert len(summary.bounding_volume_values) == 12
    assert summary.child_count == 0
    assert summary.content_count == 0


def test_default_offline_fixture_exists() -> None:
    assert DEFAULT_FIXTURE_PATH.is_file()


def test_request_sequence_and_i3s_endpoint() -> None:
    fixture = load_offline_fixture()
    inner = build_offline_transport(fixture)
    seen: list[tuple[str, str]] = []

    def recording_handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path))
        return inner.handle_request(request)

    report = inspect_scene_catalog(
        SceneCatalogOptions(include_i3s=True),
        transport=httpx.MockTransport(recording_handler),
    )

    assert report.i3s_layer is not None
    assert report.i3s_layer["layerType"] == "3DObject"
    assert seen == [
        ("GET", "/api/scenes"),
        ("GET", "/api/scenes/downtown-honolulu"),
        ("GET", "/api/scenes/downtown-honolulu/resolve"),
        ("GET", "/scenes/downtown-honolulu/tileset.json"),
        ("GET", "/scenes/downtown-honolulu/SceneServer/layers/0"),
    ]


def test_empty_catalog_raises_runtime_error() -> None:
    transport = build_offline_transport({"list_scenes": {"scenes": []}, "scenes": {}})

    with pytest.raises(RuntimeError, match="No scenes available"):
        inspect_scene_catalog(SceneCatalogOptions(), transport=transport)


def test_parser_honors_honua_base_url_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HONUA_BASE_URL", raising=False)
    assert build_parser().parse_args([]).base_url == DEFAULT_BASE_URL

    monkeypatch.setenv("HONUA_BASE_URL", "https://staging.honua.example")
    assert build_parser().parse_args([]).base_url == "https://staging.honua.example"

