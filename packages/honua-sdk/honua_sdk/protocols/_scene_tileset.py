"""3D Tiles traversal and path normalization helpers for scene packages."""

from __future__ import annotations

import hashlib
import json
import posixpath
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import unquote, urlsplit

from . import _scene_contracts as _sc
from ._scene_models import HonuaSceneError, HonuaSceneMetadata, HonuaScenePackageAssetTypes
from ._scene_package_models import HonuaTilesetContent
from ._scene_parse_helpers import _get_str, _get_value

_SCENE_METADATA_KEY = "scene-metadata"
_TILESET_KEY = "tileset"


def _is_external_tileset_uri(uri: str) -> bool:
    """Return ``True`` when a content URI points at a nested tileset document."""
    path = urlsplit(uri).path
    return path.lower().endswith(".json")


def _normalize_scene_relative_path(
    path: str,
    *,
    base_dir: str = "",
    original: str | None = None,
) -> str:
    """Normalize a relative scene/tileset POSIX path and reject root escapes."""
    label = original if original is not None else path
    if "\\" in path:
        raise ValueError(f"Scene path {label!r} must use POSIX '/' separators.")
    raw_segments = [seg for seg in (f"{base_dir}/{path}" if base_dir else path).split("/") if seg]
    stack: list[str] = []
    for segment in raw_segments:
        decoded = unquote(segment)
        if "\\" in decoded or "/" in decoded:
            raise ValueError(f"Scene path {label!r} contains an invalid path segment {segment!r}.")
        if decoded == ".":
            continue
        if decoded == "..":
            if not stack:
                raise ValueError(f"Scene path {label!r} resolves outside the scene root.")
            stack.pop()
            continue
        stack.append(segment)
    if not stack:
        raise ValueError(f"Scene path {label!r} resolves to an empty path.")
    return "/".join(stack)


def _resolve_tileset_relative_path(base_path: str, uri: str) -> str:
    """Resolve a content ``uri`` against the package-relative ``base_path``.

    ``base_path`` is the path of the tileset document that declared ``uri``
    (e.g. ``"tileset.json"`` or ``"sub/tileset.json"``). Absolute URLs and
    rooted paths are returned unchanged; relative URIs (and their query string)
    are normalized against the declaring document's directory using POSIX
    semantics so the result stays a stable package-local key. Relative paths
    that escape above the tileset root (e.g. leading ``..`` segments) raise
    :class:`ValueError`.
    """
    split = urlsplit(uri)
    if split.scheme or split.netloc or uri.startswith("/"):
        return uri
    directory = posixpath.dirname(base_path)
    combined = (
        _normalize_scene_relative_path(split.path, base_dir=directory, original=uri)
        if split.path
        else base_path
    )
    return f"{combined}?{split.query}" if split.query else combined


def _node_contents(node: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    contents: list[Mapping[str, Any]] = []
    single = _get_value(node, "content")
    if isinstance(single, Mapping):
        contents.append(single)
    multiple = _get_value(node, "contents")
    if isinstance(multiple, Sequence) and not isinstance(multiple, (str, bytes)):
        contents.extend(item for item in multiple if isinstance(item, Mapping))
    return contents


@dataclass
class _TilesetWalkState:
    base_path: str
    results: list[HonuaTilesetContent] = field(default_factory=list)
    seen: set[str] = field(default_factory=set)


def _walk_tileset_node(node: Any, state: _TilesetWalkState) -> None:
    if not isinstance(node, Mapping):
        return
    for content in _node_contents(node):
        uri = _get_str(content, "uri", "url")
        if uri is None:
            continue
        resolved = _resolve_tileset_relative_path(state.base_path, uri)
        if resolved in state.seen:
            continue
        state.seen.add(resolved)
        state.results.append(
            HonuaTilesetContent(
                uri=uri,
                resolved_path=resolved,
                is_tileset=_is_external_tileset_uri(uri),
            )
        )
    children = _get_value(node, "children")
    if isinstance(children, Sequence) and not isinstance(children, (str, bytes)):
        for child in children:
            _walk_tileset_node(child, state)


def enumerate_tileset_contents(
    tileset: Mapping[str, Any],
    *,
    base_path: str = "tileset.json",
) -> tuple[HonuaTilesetContent, ...]:
    """Walk a parsed ``tileset.json`` document and return its content references.

    Traverses the ``root`` node and all ``children`` recursively, collecting the
    ``content``/``contents`` ``uri`` entries. Each reference's ``resolved_path``
    is resolved against ``base_path`` (the package-relative path of this tileset
    document) so the returned keys are stable across the package. Duplicate
    resolved paths are returned once. Nested external tilesets are flagged via
    :attr:`HonuaTilesetContent.is_tileset`; this function does **not** fetch or
    recurse into them -- callers that need the full tile graph download each
    nested tileset and re-enumerate it against its own ``resolved_path``.
    """
    root = _get_value(tileset, "root")
    state = _TilesetWalkState(base_path=base_path)
    _walk_tileset_node(root, state)
    return tuple(state.results)


def _sha256_hex(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _scene_metadata_bytes(scene: HonuaSceneMetadata) -> bytes:
    document = (
        _sc._sanitize_discovery_raw(scene.raw_response)
        if scene.raw_response
        else {"id": scene.id, "name": scene.name}
    )
    return json.dumps(document, separators=(",", ":"), sort_keys=True).encode("utf-8")


def _initial_tileset_queue(tileset_bytes: bytes) -> list[HonuaTilesetContent]:
    try:
        document = json.loads(tileset_bytes.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise HonuaSceneError("Scene tileset.json was malformed.") from exc
    if not isinstance(document, Mapping):
        raise HonuaSceneError("Scene tileset.json did not contain an object.")
    return list(enumerate_tileset_contents(document, base_path="tileset.json"))


def _tile_asset_type(content: HonuaTilesetContent) -> str:
    if content.is_tileset:
        return HonuaScenePackageAssetTypes.THREE_D_TILESET
    return HonuaScenePackageAssetTypes.THREE_D_TILE_CONTENT


def _tile_asset_key(resolved_path: str) -> str:
    return urlsplit(resolved_path).path or resolved_path


def _content_type_for_path(path: str) -> str:
    lowered = urlsplit(path).path.lower()
    if lowered.endswith(".json"):
        return "application/json"
    return "application/octet-stream"
