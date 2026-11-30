"""Inspect Honua 3D scenes through ``SceneClient``.

Lists catalog scenes, fetches one scene's metadata, resolves its tileset URL,
downloads ``tileset.json``, and prints the root bounding volume and child count.
Pass ``--i3s`` to also fetch and print the I3S ``SceneServer`` layer document.
Pass ``--offline`` to run against the recorded fixture without network access.
"""

from __future__ import annotations

import argparse
import json
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from honua_sdk import HonuaClient
from honua_sdk.protocols import (
    HonuaSceneMetadata,
    HonuaSceneResolution,
    HonuaSceneSummary,
    SceneClient,
    enumerate_tileset_contents,
)

DEFAULT_BASE_URL = "https://demo.honua.io"
DEFAULT_FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "scene_catalog.json"
DEFAULT_I3S_LAYER_PATH = "SceneServer/layers/0"
_BOUNDING_VOLUME_KEYS = ("region", "box", "sphere")


@dataclass(frozen=True)
class SceneCatalogOptions:
    """Configuration for inspecting a Honua scene catalog."""

    base_url: str = DEFAULT_BASE_URL
    api_key: str | None = None
    scene_id: str | None = None
    include_i3s: bool = False
    offline: bool = False
    fixture_path: Path = DEFAULT_FIXTURE_PATH


@dataclass(frozen=True)
class TilesetSummary:
    """Key root fields extracted from a 3D Tiles ``tileset.json`` document."""

    asset_version: str | None
    geometric_error: float | None
    bounding_volume_kind: str | None
    bounding_volume_values: tuple[float, ...]
    child_count: int
    content_count: int


@dataclass(frozen=True)
class SceneCatalogReport:
    """Structured output collected from ``SceneClient`` calls."""

    scenes: tuple[HonuaSceneSummary, ...]
    selected_scene: HonuaSceneMetadata
    resolution: HonuaSceneResolution
    tileset: dict[str, Any]
    tileset_summary: TilesetSummary
    i3s_layer: dict[str, Any] | None = None


def load_offline_fixture(path: Path = DEFAULT_FIXTURE_PATH) -> dict[str, Any]:
    """Load a recorded scene-catalog fixture JSON document from disk."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Offline fixture at {path} must decode to a JSON object.")
    return data


def _match_scene_route(path: str, scenes: Mapping[str, Any]) -> dict[str, Any] | None:
    if path.startswith("/api/scenes/"):
        remainder = path.removeprefix("/api/scenes/")
        if remainder.endswith("/resolve"):
            scene_id = remainder.removesuffix("/resolve")
            entry = scenes.get(scene_id)
            return entry.get("resolve") if isinstance(entry, Mapping) else None
        entry = scenes.get(remainder)
        return entry.get("metadata") if isinstance(entry, Mapping) else None

    if path.startswith("/scenes/"):
        scene_id, sep, asset_path = path.removeprefix("/scenes/").partition("/")
        entry = scenes.get(scene_id)
        if not sep or not isinstance(entry, Mapping):
            return None
        if asset_path == "tileset.json":
            return entry.get("tileset")
        if asset_path == DEFAULT_I3S_LAYER_PATH:
            return entry.get("i3s_layer")
    return None


def build_offline_transport(fixture: Mapping[str, Any]) -> httpx.MockTransport:
    """Build an ``httpx.MockTransport`` serving a recorded scene-catalog fixture."""
    list_payload = fixture.get("list_scenes", {"scenes": []})
    scenes = fixture.get("scenes", {})

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/scenes":
            return httpx.Response(200, json=list_payload)
        payload = _match_scene_route(path, scenes) if isinstance(scenes, Mapping) else None
        if payload is not None:
            return httpx.Response(200, json=payload)
        return httpx.Response(
            404,
            json={"error": {"code": 404, "message": f"Offline fixture has no route for {path}"}},
        )

    return httpx.MockTransport(handler)


def _extract_bounding_volume(root: Mapping[str, Any]) -> tuple[str | None, tuple[float, ...]]:
    volume = root.get("boundingVolume")
    if not isinstance(volume, Mapping):
        return None, ()
    for kind in _BOUNDING_VOLUME_KEYS:
        raw_values = volume.get(kind)
        if isinstance(raw_values, list):
            return kind, tuple(float(value) for value in raw_values)
    return None, ()


def summarize_tileset(tileset: Mapping[str, Any]) -> TilesetSummary:
    """Summarize the root bounding volume and child count of a 3D Tiles tileset."""
    asset = tileset.get("asset")
    asset_version = str(asset["version"]) if isinstance(asset, Mapping) and "version" in asset else None

    root = tileset.get("root")
    root_map = root if isinstance(root, Mapping) else {}
    raw_error = tileset.get("geometricError", root_map.get("geometricError"))
    geometric_error = float(raw_error) if isinstance(raw_error, int | float) else None

    bv_kind, bv_values = _extract_bounding_volume(root_map)
    children = root_map.get("children")
    child_count = len(children) if isinstance(children, list) else 0
    content_count = len(enumerate_tileset_contents(tileset))

    return TilesetSummary(
        asset_version=asset_version,
        geometric_error=geometric_error,
        bounding_volume_kind=bv_kind,
        bounding_volume_values=bv_values,
        child_count=child_count,
        content_count=content_count,
    )


def _resolve_transport(
    options: SceneCatalogOptions,
    transport: httpx.BaseTransport | None,
) -> httpx.BaseTransport | None:
    if transport is not None:
        return transport
    if options.offline:
        return build_offline_transport(load_offline_fixture(options.fixture_path))
    return None


def _fetch_i3s_layer(scenes_client: SceneClient, scene_id: str) -> dict[str, Any]:
    response = scenes_client.fetch_tile(scene_id, DEFAULT_I3S_LAYER_PATH)
    parsed = json.loads(response.content.decode("utf-8"))
    if not isinstance(parsed, dict):
        raise ValueError("I3S SceneServer layer document must decode to a JSON object.")
    return parsed


def inspect_scene_catalog(
    options: SceneCatalogOptions,
    *,
    transport: httpx.BaseTransport | None = None,
) -> SceneCatalogReport:
    """List scenes, inspect one scene, resolve its tileset URL, and fetch ``tileset.json``."""
    client_kwargs: dict[str, Any] = {"api_key": options.api_key, "timeout": 15.0}
    resolved_transport = _resolve_transport(options, transport)
    if resolved_transport is not None:
        client_kwargs["transport"] = resolved_transport

    with HonuaClient(options.base_url, **client_kwargs) as client:
        scenes_client = client.scenes()
        catalog = tuple(scenes_client.list_scenes())
        target_id = options.scene_id or (catalog[0].id if catalog else None)
        if not target_id:
            raise RuntimeError("No scenes available in the catalog.")

        selected = scenes_client.get_scene(target_id)
        resolution = scenes_client.resolve_scene(target_id)
        tileset = scenes_client.get_tileset(target_id)
        i3s_layer = _fetch_i3s_layer(scenes_client, target_id) if options.include_i3s else None

    return SceneCatalogReport(
        scenes=catalog,
        selected_scene=selected,
        resolution=resolution,
        tileset=tileset,
        tileset_summary=summarize_tileset(tileset),
        i3s_layer=i3s_layer,
    )


def _format_catalog_lines(report: SceneCatalogReport) -> list[str]:
    lines = [f"Scenes ({len(report.scenes)}):"]
    for scene in report.scenes:
        caps = ", ".join(scene.capabilities) if scene.capabilities else "none"
        lines.append(f"  - {scene.id}: {scene.name} [capabilities: {caps}]")

    selected = report.selected_scene
    lines.append("")
    lines.append(f"Selected scene: {selected.id} ({selected.name})")
    if selected.description:
        lines.append(f"  Description: {selected.description}")
    lines.append(f"  Tileset URL: {report.resolution.tileset_url or 'unavailable'}")
    if report.resolution.terrain_url:
        lines.append(f"  Terrain URL: {report.resolution.terrain_url}")
    if report.resolution.access is not None:
        lines.append(f"  Access mode: {report.resolution.access.mode}")
    return lines


def _format_tileset_lines(summary: TilesetSummary) -> list[str]:
    if summary.bounding_volume_kind:
        formatted_values = ", ".join(f"{value:g}" for value in summary.bounding_volume_values)
        bounding_volume = f"{summary.bounding_volume_kind}=[{formatted_values}]"
    else:
        bounding_volume = "none"

    return [
        "",
        "Tileset:",
        f"  Asset version: {summary.asset_version or 'unknown'}",
        f"  Root bounding volume: {bounding_volume}",
        f"  Root child count: {summary.child_count}",
        f"  Content references: {summary.content_count}",
    ]


def format_report(report: SceneCatalogReport) -> str:
    """Format a ``SceneCatalogReport`` for human-readable terminal output."""
    lines = _format_catalog_lines(report)
    lines.extend(_format_tileset_lines(report.tileset_summary))
    if report.i3s_layer is not None:
        lines.append("")
        lines.append("I3S SceneServer layer document:")
        lines.append(json.dumps(report.i3s_layer, indent=2, sort_keys=True))
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI parser for the scene catalog example."""
    parser = argparse.ArgumentParser(
        description="Inspect Honua 3D scenes, tileset.json metadata, and optional I3S SceneServer layer docs.",
    )
    parser.add_argument(
        "--base-url",
        default=os.environ.get("HONUA_BASE_URL", DEFAULT_BASE_URL),
        help="Honua server base URL (defaults to HONUA_BASE_URL or https://demo.honua.io).",
    )
    parser.add_argument(
        "--api-key",
        default=os.environ.get("HONUA_API_KEY"),
        help="Optional Honua API key (defaults to HONUA_API_KEY).",
    )
    parser.add_argument(
        "--scene-id",
        help="Specific scene ID to inspect (defaults to the first scene returned by list_scenes).",
    )
    parser.add_argument(
        "--i3s",
        action="store_true",
        help="Also fetch and print the I3S SceneServer layer 0 descriptor.",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Run against the recorded offline fixture without making network calls.",
    )
    parser.add_argument(
        "--fixture",
        type=Path,
        default=DEFAULT_FIXTURE_PATH,
        help="Path to the recorded JSON fixture used with --offline.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the scene catalog CLI example."""
    args = build_parser().parse_args(argv)
    options = SceneCatalogOptions(
        base_url=args.base_url,
        api_key=args.api_key,
        scene_id=args.scene_id,
        include_i3s=args.i3s,
        offline=args.offline,
        fixture_path=args.fixture,
    )
    report = inspect_scene_catalog(options)
    print(format_report(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
