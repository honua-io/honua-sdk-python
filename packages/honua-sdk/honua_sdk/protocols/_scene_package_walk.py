"""Collect every asset of a scene for an offline package, or refuse a scene that cannot be packaged completely."""

from __future__ import annotations

import json
import math
from collections import deque
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any

from ._scene_models import HonuaSceneBounds, HonuaSceneError, HonuaSceneMetadata
from ._scene_package_models import HonuaTilesetContent
from ._scene_parse_helpers import _get_value
from ._scene_tileset import enumerate_tileset_contents

_REGION_LENGTH = 6
_IMPLICIT_TILING_KEYS = ("implicitTiling", "implicit_tiling")
_IMPLICIT_TILING_EXTENSION = "3DTILES_implicit_tiling"


@dataclass(frozen=True, slots=True)
class PackageLimits:
    """What the caller allows a package to hold. ``None`` means any number of bytes."""

    max_tilesets: int
    max_bytes: int | None


@dataclass(slots=True)
class PackageWalk:
    """The assets that the tilesets of a scene name and that are still to be fetched, in the order they appear."""

    limits: PackageLimits
    root: Mapping[str, Any] = field(init=False, default_factory=dict)
    downloaded_bytes: int = 0
    _tileset_count: int = 0
    _seen_paths: set[str] = field(default_factory=set)
    _pending: deque[HonuaTilesetContent] = field(default_factory=deque)

    def add_root(self, scene_document: bytes, tileset: bytes) -> None:
        self._count_bytes(scene_document)
        self.root = self._add_tileset(tileset, "tileset.json")

    def pending(self) -> Iterator[HonuaTilesetContent]:
        """Yield each asset once. Give its bytes to :meth:`add` before the next step."""
        while self._pending:
            content = self._pending.popleft()
            if content.resolved_path not in self._seen_paths:
                self._seen_paths.add(content.resolved_path)
                yield content

    def add(self, content: HonuaTilesetContent, payload: bytes) -> None:
        if content.is_tileset:
            self._add_tileset(payload, content.resolved_path)
        else:
            self._count_bytes(payload)

    def _count_bytes(self, payload: bytes) -> None:
        self.downloaded_bytes += len(payload)
        if self.limits.max_bytes is not None and self.downloaded_bytes > self.limits.max_bytes:
            raise HonuaSceneError(
                f"The scene is larger than max_package_bytes={self.limits.max_bytes}. The download was stopped."
            )

    def _add_tileset(self, payload: bytes, path: str) -> Mapping[str, Any]:
        self._count_bytes(payload)
        self._tileset_count += 1
        if self._tileset_count > self.limits.max_tilesets:
            raise HonuaSceneError(
                f"The scene has more than max_tilesets={self.limits.max_tilesets} tilesets,"
                " so the package would lack tiles. Raise max_tilesets."
            )
        document = _tileset_document(payload, path)
        if _uses_implicit_tiling(_get_value(document, "root")):
            raise HonuaSceneError(
                f"Scene {path} uses implicit tiling, which offline packages do not support. Publish explicit tiles."
            )
        self._pending.extend(enumerate_tileset_contents(document, base_path=path))
        return document


def package_bounds(scene: HonuaSceneMetadata, tileset: Mapping[str, Any]) -> HonuaSceneBounds:
    """Return the bounds of *scene*, which are those of its root *tileset* when the scene states none."""
    if scene.bounds is not None:
        return scene.bounds
    region = _bounding_region(tileset)
    if region is None:
        raise HonuaSceneError(
            f"Scene {scene.id!r} states no bounds, and its tileset has no bounding region. A package needs an extent."
        )
    west, south, east, north = map(math.degrees, region[:4])
    return HonuaSceneBounds(west, south, east, north, min_height=region[4], max_height=region[5])


def _bounding_region(tileset: Mapping[str, Any]) -> list[float] | None:
    volume = _get_value(_get_value(tileset, "root"), "boundingVolume", "bounding_volume")
    region = volume.get("region") if isinstance(volume, Mapping) else None
    if not isinstance(region, list) or len(region) != _REGION_LENGTH:
        return None
    return region if all(isinstance(number, int | float) for number in region) else None


def _tileset_document(payload: bytes, path: str) -> Mapping[str, Any]:
    try:
        document = json.loads(payload.decode("utf-8"))
    except ValueError as error:
        raise HonuaSceneError(f"Scene {path} was malformed.") from error
    if not isinstance(document, Mapping):
        raise HonuaSceneError(f"Scene {path} did not contain an object.")
    return document


def _uses_implicit_tiling(node: Any) -> bool:
    if not isinstance(node, Mapping):
        return False
    extensions = _get_value(node, "extensions")
    is_extended = isinstance(extensions, Mapping) and _IMPLICIT_TILING_EXTENSION in extensions
    if is_extended or _get_value(node, *_IMPLICIT_TILING_KEYS) is not None:
        return True
    children = _get_value(node, "children")
    return isinstance(children, list) and any(map(_uses_implicit_tiling, children))


__all__ = ["PackageLimits", "PackageWalk", "package_bounds"]
