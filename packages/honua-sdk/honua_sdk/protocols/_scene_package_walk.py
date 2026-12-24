"""Collect every asset of a scene for an offline package, or refuse a scene that cannot be packaged completely."""

from __future__ import annotations

import json
import math
from codecs import BOM_UTF8
from collections import deque
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field, replace
from typing import Any
from urllib.parse import urlsplit

from honua_sdk._masked_printing import print_without_credentials

from ._scene_models import HonuaSceneBounds, HonuaSceneError, HonuaSceneMetadata
from ._scene_package_models import HonuaTilesetContent
from ._scene_package_validation import is_valid_extent
from ._scene_parse_helpers import _get_str, _get_value
from ._scene_tileset import enumerate_tileset_contents

_REGION_LENGTH = 6
#: Regions are in radians. Rounding takes away what the conversion adds to 180 degrees.
_DEGREE_DECIMALS = 9
_IMPLICIT_TILING_KEYS = ("implicitTiling", "implicit_tiling")
_IMPLICIT_TILING_EXTENSION = "3DTILES_implicit_tiling"


@dataclass(frozen=True, slots=True)
class PackageLimits:
    """What the caller allows a package to hold. ``None`` means any number of bytes."""

    max_tilesets: int
    max_bytes: int | None


@print_without_credentials
@dataclass(slots=True)
class PackageWalk:
    """The assets that the tilesets of a scene name and that are still to be fetched, in the order they appear."""

    limits: PackageLimits
    root: Mapping[str, Any] = field(init=False, default_factory=dict)
    downloaded_bytes: int = 0
    _tileset_count: int = 0
    _seen_paths: set[str] = field(default_factory=set)
    _pending: deque[HonuaTilesetContent] = field(default_factory=deque)

    def add_scene(self, scene_document: bytes) -> None:
        self._count_bytes(scene_document)

    def add_root(self, tileset: bytes) -> None:
        self._seen_paths.add("tileset.json")
        self.root = self._add_tileset(tileset, "tileset.json")

    def pending(self) -> Iterator[HonuaTilesetContent]:
        """Yield each asset once. Give its bytes to :meth:`add` before the next step."""
        while self._pending:
            content = self._pending.popleft()
            if content.resolved_path not in self._seen_paths:
                self._seen_paths.add(content.resolved_path)
                yield content

    @property
    def remaining_bytes(self) -> int | None:
        """How many more bytes the package may hold. ``None`` means any number."""
        return None if self.limits.max_bytes is None else self.limits.max_bytes - self.downloaded_bytes

    def add(self, content: HonuaTilesetContent, payload: bytes) -> HonuaTilesetContent:
        """Count the *payload* of *content*, and return *content* as what the payload turns out to be."""
        document = _json_object(payload)
        if content.is_tileset or "root" in document:
            self._add_tileset(payload, content.resolved_path)
            return replace(content, is_tileset=True)
        if any(map(_is_external, _named_files(document))):
            raise HonuaSceneError(
                f"Scene {content.resolved_path} names files of its own, which offline packages do not support."
                " Publish it as one binary file."
            )
        self._count_bytes(payload)
        return content

    def too_large(self) -> HonuaSceneError:
        return HonuaSceneError(
            f"The scene is larger than max_package_bytes={self.limits.max_bytes}. The download was stopped."
        )

    def _count_bytes(self, payload: bytes) -> None:
        self.downloaded_bytes += len(payload)
        if self.limits.max_bytes is not None and self.downloaded_bytes > self.limits.max_bytes:
            raise self.too_large()

    def _add_tileset(self, payload: bytes, path: str) -> Mapping[str, Any]:
        self._count_bytes(payload)
        self._tileset_count += 1
        if self._tileset_count > self.limits.max_tilesets:
            raise HonuaSceneError(
                f"The scene has more than max_tilesets={self.limits.max_tilesets} tilesets,"
                " so the package would lack tiles. Raise max_tilesets."
            )
        try:
            document = _tileset_document(payload, path)
            _check_node(_get_value(document, "root"), path)
            contents = enumerate_tileset_contents(document, base_path=path)
        except RecursionError as error:
            raise HonuaSceneError(f"Scene {path} is nested too deeply.") from error
        except ValueError as error:
            raise HonuaSceneError(f"Scene {path} names a tile that cannot be fetched: {error}") from error
        self._pending.extend(contents)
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
    west, south, east, north = (round(math.degrees(angle), _DEGREE_DECIMALS) for angle in region[:4])
    bounds = HonuaSceneBounds(west, south, east, north, min_height=region[4], max_height=region[5])
    if not is_valid_extent(bounds):
        raise HonuaSceneError(
            f"Scene {scene.id!r} states no bounds, and the bounding region of its tileset is not a valid extent"
            " or crosses the antimeridian."
        )
    return bounds


def _bounding_region(tileset: Mapping[str, Any]) -> list[float] | None:
    volume = _get_value(_get_value(tileset, "root"), "boundingVolume", "bounding_volume")
    region = volume.get("region") if isinstance(volume, Mapping) else None
    if not isinstance(region, list) or len(region) != _REGION_LENGTH:
        return None
    try:
        return [float(number) for number in region] if all(type(number) in (int, float) for number in region) else None
    except OverflowError:
        return None


def _tileset_document(payload: bytes, path: str) -> Mapping[str, Any]:
    try:
        document = json.loads(payload.decode("utf-8-sig"))
    except ValueError as error:
        raise HonuaSceneError(f"Scene {path} was malformed.") from error
    if not isinstance(document, Mapping):
        raise HonuaSceneError(f"Scene {path} did not contain an object.")
    return document


def _json_object(payload: bytes) -> Mapping[str, Any]:
    """Return the JSON object that *payload* holds, or an empty one for a binary tile."""
    text = payload.removeprefix(BOM_UTF8)
    if not text.lstrip().startswith(b"{"):
        return {}
    try:
        document = json.loads(text)
    except ValueError:
        return {}
    except RecursionError as error:
        raise HonuaSceneError("A JSON tile of the scene is nested too deeply.") from error
    return document if isinstance(document, Mapping) else {}


def _named_files(gltf: Mapping[str, Any]) -> Iterator[Any]:
    for member in ("buffers", "images", "shaders"):
        entries = gltf.get(member)
        if isinstance(entries, Mapping):  # glTF 1.0
            entries = list(entries.values())
        if isinstance(entries, list):
            yield from (entry.get("uri") for entry in entries if isinstance(entry, Mapping))


def _is_external(uri: Any) -> bool:
    return isinstance(uri, str) and not uri.startswith("data:")


def _check_node(node: Any, path: str) -> None:
    """Refuse a tile that does not name each of its contents and children, because the package would lack them."""
    if not isinstance(node, Mapping):
        raise HonuaSceneError(f"Scene {path} has a tile that is not an object.")
    extensions = _get_value(node, "extensions")
    is_extended = isinstance(extensions, Mapping) and _IMPLICIT_TILING_EXTENSION in extensions
    if is_extended or _get_value(node, *_IMPLICIT_TILING_KEYS) is not None:
        raise HonuaSceneError(
            f"Scene {path} uses implicit tiling, which offline packages do not support. Publish explicit tiles."
        )
    single = _get_value(node, "content")
    for content in (*([] if single is None else [single]), *_list_of(node, "contents", path)):
        uri = _get_str(content, "uri", "url") if isinstance(content, Mapping) else None
        if not uri or uri.startswith("/") or urlsplit(uri).scheme or urlsplit(uri).netloc:
            raise HonuaSceneError(f"Scene {path} has tile content without a relative URI: {str(content)[:80]}.")
    for child in _list_of(node, "children", path):
        _check_node(child, path)


def _list_of(node: Mapping[str, Any], member: str, path: str) -> list[Any]:
    value = _get_value(node, member)
    if value is not None and not isinstance(value, list):
        raise HonuaSceneError(f"The {member} of a tile in scene {path} are not a list.")
    return value or []


__all__ = ["PackageLimits", "PackageWalk", "package_bounds"]
