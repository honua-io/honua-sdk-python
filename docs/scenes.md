---
type: guide
title: "Inspect 3D scenes with SceneClient"
description: "List catalog scenes, fetch scene metadata, resolve tileset URLs, inspect 3D Tiles tileset.json roots, and fetch optional I3S SceneServer layer descriptors."
resource: "honua://capability/scene.catalog"
tags: [scenes, 3d-tiles, i3s, examples]
---
# 3D Scenes

> **Native application path:** [gRPC for live data and edits; PMTiles, GeoParquet and COG through the CDN](native-data-paths.md). Start there for native Python gRPC setup, signed private URLs and regeneration after changes. OGC API and GeoServices REST examples below are compatibility workflows.

`SceneClient` (reached through `client.scenes()`) is a data-access client for
Honua's 3D scene catalog (`scene.catalog`) and 3D Tiles serving
(`serve.3d-tiles-scene`). It discovers scene metadata, resolves render-ready
tileset and terrain URLs, fetches `tileset.json` documents, and downloads tile
assets. It does not perform 3D rendering.

## Runnable example

The checked-in
[`examples/scene_catalog.py`](https://github.com/honua-io/honua-sdk-python/blob/trunk/examples/scene_catalog.py)
script walks the catalog end to end:

1. Lists available scenes with `client.scenes().list_scenes()`.
2. Fetches one scene's metadata with `get_scene(scene_id)`.
3. Resolves render-ready endpoints with `resolve_scene(scene_id)`.
4. Downloads `tileset.json` with `get_tileset(scene_id)` and prints the root
   bounding volume and child count.
5. With `--i3s`, fetches and prints the I3S `SceneServer/layers/0` descriptor
   through `fetch_tile(scene_id, "SceneServer/layers/0")`.

Run it offline against the recorded fixture (no network required):

```bash
python examples/scene_catalog.py --offline
python examples/scene_catalog.py --offline --i3s
```

Run it against a live Honua server (defaults to `https://demo.honua.io` when
`HONUA_BASE_URL` is unset):

```bash
HONUA_BASE_URL=https://demo.honua.io python examples/scene_catalog.py
```

Verify the offline smoke test from the repository root:

```bash
pytest tests/examples/test_scene_catalog_example.py
```

## Minimal Python snippet

Use `open_scene()` for ergonomic resolution, optional scoped access-session
management, and typed tileset parsing (`TilesetDocument`) with automatic
session cleanup:

```python
from honua_sdk import HonuaClient

with HonuaClient("https://demo.honua.io") as client:
    scenes = client.scenes()
    scene_id = scenes.list_scenes()[0].id

    with scenes.open_scene(scene_id) as scene:
        tileset = scene.fetch_tileset()
        print(scene.scene_id, scene.resolution.tileset_url)
        print("Bounding volume:", tileset.root_bounding_volume)
        print("Root children:", tileset.child_count)
        print("Content references:", len(tileset.contents))
        if tileset.contents:
            first_tile = scene.fetch_asset(tileset.contents[0].uri)
            print("First tile bytes:", len(first_tile.content))
```

For direct root tileset fetches without resolving endpoints, call
`scenes.get_tileset_document(scene_id)` to get a typed `TilesetDocument`
(with `.raw` for the full JSON dictionary and `_repr_html_()` for notebooks).

`open_scene()` opens the 3D Tiles endpoint when the scene has one, whatever the server lists first. Choose
another with `OpenSceneOptions(endpoint_kind=...)` or `endpoint_format=...`. Asset requests have the timeout
of the client, unless `SceneAccessFetchOptions(timeout=...)` sets one.

`scenes.build_offline_package(scene_id)` downloads the tileset, its nested tilesets and every tile. It raises
`HonuaSceneError` instead of returning a package with gaps: when the scene has more than `max_tilesets` tilesets
or `max_package_bytes` bytes, uses implicit tiling, has a malformed tileset, or has a `.gltf` tile with files of
its own. The scene needs bounds, or a root tile with a bounding region that does not cross the antimeridian. The
SDK does not look inside binary tiles: publish `.glb` and `.b3dm` tiles with their buffers and images embedded. A
metadata schema that the tileset names with `schemaUri` is not in the package.

## Optional I3S SceneServer layer document

When a server enables I3S serving (`serve.i3s-scene`), `fetch_tile()` can read
the layer descriptor at `SceneServer/layers/0`:

```python
import json
from honua_sdk import HonuaClient

with HonuaClient("https://your-honua-server.com") as client:
    response = client.scenes().fetch_tile("downtown-honolulu", "SceneServer/layers/0")
    layer_doc = json.loads(response.content.decode("utf-8"))
    print(layer_doc["layerType"], layer_doc["version"])
```

I3S serving is Enterprise-gated on Honua Server; servers without that
entitlement return HTTP `402` or omit I3S endpoints.
