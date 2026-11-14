"""Discover a scene and inspect its root tileset using the installed SDK.

Run with HONUA_BASE_URL (and optionally HONUA_API_KEY), or pass --offline
to use a synthetic fixture without connecting to a deployment.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import httpx

from honua_sdk import HonuaClient
from honua_sdk.protocols.scenes import HonuaSceneCapabilities, SceneClient


def offline_transport() -> httpx.MockTransport:
    """Serve only the bundled synthetic responses; never fall back to HTTP."""
    fixture = Path(__file__).resolve().parent / "data" / "scene_catalog.json"
    responses = json.loads(fixture.read_text(encoding="utf-8"))

    def respond(request: httpx.Request) -> httpx.Response:
        if request.method != "GET" or request.url.path not in responses:
            return httpx.Response(404, json={"error": "No synthetic response for this request"})
        return httpx.Response(200, json=responses[request.url.path])

    return httpx.MockTransport(respond)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true", help="Use synthetic data without network access")
    parser.add_argument("--scene-id", help="Select a scene instead of using the first 3D Tiles scene")
    args = parser.parse_args(argv)
    base_url = "https://offline.invalid" if args.offline else os.environ.get("HONUA_BASE_URL")
    if not base_url:
        parser.error("Set HONUA_BASE_URL for a live deployment, or use --offline")

    if args.offline:
        print("OFFLINE: synthetic scene fixture; this is not live deployment evidence.")
    with HonuaClient(
        base_url,
        api_key=None if args.offline else os.environ.get("HONUA_API_KEY"),
        transport=offline_transport() if args.offline else None,
    ) as client:
        try:
            inspect_scene(client.scenes(), args.scene_id)
        except ValueError as error:
            parser.error(str(error))
    return 0


def inspect_scene(scenes: SceneClient, selected_id: str | None) -> None:
    """Print discovery and root metadata through the public scene client."""
    catalog = scenes.list_scenes(capabilities=[HonuaSceneCapabilities.THREE_D_TILES])
    print(f"Scenes: {len(catalog)}")
    for scene in catalog:
        print(f"  {scene.id}: {scene.name}")
    if not catalog:
        raise ValueError("The deployment returned no 3D Tiles scenes")
    scene_id = selected_id or catalog[0].id
    metadata = scenes.get_scene(scene_id)
    resolution = scenes.resolve_scene(scene_id, required_capabilities=[HonuaSceneCapabilities.THREE_D_TILES])
    if not resolution.tileset_url:
        raise ValueError("The selected scene did not resolve a tileset URL")
    # Signed URL credentials must not enter logs. Download through the SDK's
    # scene route, which uses the configured deployment authentication.
    url = urlsplit(resolution.tileset_url)
    display_url = urlunsplit((url.scheme, url.netloc.rsplit("@", 1)[-1], url.path, "", ""))
    print(f"Selected: {metadata.id}: {metadata.name}")
    print(f"Tileset URL (query/fragment omitted): {display_url}")
    tileset = scenes.get_tileset(scene_id)
    root = tileset["root"]
    print(f"Root bounding volume: {json.dumps(root['boundingVolume'], sort_keys=True)}")
    print(f"Root child count: {len(root.get('children', []))}")


if __name__ == "__main__":
    raise SystemExit(main())
