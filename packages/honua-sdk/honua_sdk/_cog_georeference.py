"""Read the coordinate system and the position of a GeoTIFF from its tags."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass

_TAG_MODEL_PIXEL_SCALE = 33550
_TAG_MODEL_TIEPOINT = 33922
_TAG_MODEL_TRANSFORMATION = 34264
_TAG_GEO_KEY_DIRECTORY = 34735
_GEOKEY_MODEL_TYPE = 1024
_GEOKEY_RASTER_TYPE = 1025
_GEOKEY_GEOGRAPHIC_TYPE = 2048
_GEOKEY_PROJECTED_CS_TYPE = 3072
_USER_DEFINED = 32767
_MODEL_IS_PROJECTED = 1
_MODEL_IS_GEOGRAPHIC = 2
_MODEL_IS_GEOCENTRIC = 3
_RASTER_PIXEL_IS_POINT = 2
_MIN_GEOKEY_ENTRIES = 4
_TRANSFORMATION_MATRIX_SIZE = 16
_PIXEL_SCALE_MIN_VALUES = 2
_TIEPOINT_MIN_VALUES = 6


@dataclass(frozen=True, slots=True)
class GeoReference:
    """Where the image lies. ``None`` is what the file does not state."""

    srid: int | None
    geo_transform: tuple[float, float, float, float, float, float] | None
    bounds: tuple[float, float, float, float] | None


def georeference(tags: Mapping[int, tuple[object, ...]], size: tuple[int, int]) -> GeoReference:
    """Return the reference of an image of *size* columns and rows."""
    geo_keys = _inline_geo_keys(tags)
    geo_transform = _parse_geo_transform(tags, geo_keys)
    return GeoReference(_declared_srid(geo_keys), geo_transform, _compute_bounds(geo_transform, *size))


def int_tuple(tags: Mapping[int, tuple[object, ...]], tag: int) -> tuple[int, ...]:
    values = tags.get(tag)
    if not values:
        return ()
    return tuple(
        int(v)
        for v in values
        if isinstance(v, (int, float)) and not isinstance(v, bool) and (isinstance(v, int) or math.isfinite(v))
    )


def _inline_geo_keys(tags: Mapping[int, tuple[object, ...]]) -> dict[int, int]:
    """Return the GeoKeys whose value is stored in the key directory itself."""
    keys = int_tuple(tags, _TAG_GEO_KEY_DIRECTORY)
    if len(keys) < _MIN_GEOKEY_ENTRIES:
        return {}
    inline: dict[int, int] = {}
    for idx in range(keys[3]):
        base = _MIN_GEOKEY_ENTRIES + idx * _MIN_GEOKEY_ENTRIES
        if base + 3 >= len(keys):
            break
        key_id, tag_loc, _, val_offset = keys[base : base + 4]
        if tag_loc == 0:
            inline[key_id] = val_offset
    return inline


def _declared_srid(geo_keys: Mapping[int, int]) -> int | None:
    """Return the code of the system of the pixels. A projected system without one is not its geographic base."""
    model = geo_keys.get(_GEOKEY_MODEL_TYPE)
    if model == _MODEL_IS_GEOCENTRIC:
        return None
    names_projected = _GEOKEY_PROJECTED_CS_TYPE in geo_keys and model != _MODEL_IS_GEOGRAPHIC
    is_projected = names_projected or model == _MODEL_IS_PROJECTED
    code = geo_keys.get(_GEOKEY_PROJECTED_CS_TYPE if is_projected else _GEOKEY_GEOGRAPHIC_TYPE)
    return None if code in (0, _USER_DEFINED) else code


def _parse_geo_transform(
    tags: Mapping[int, tuple[object, ...]], geo_keys: Mapping[int, int]
) -> tuple[float, float, float, float, float, float] | None:
    """Return the transform from the top left corner of a pixel, also for a file that states it from the centre."""
    stated = _stated_geo_transform(tags)
    if stated is None or geo_keys.get(_GEOKEY_RASTER_TYPE) != _RASTER_PIXEL_IS_POINT:
        return stated
    ox, px, rot_x, oy, rot_y, py = stated
    return (ox - (px + rot_x) / 2, px, rot_x, oy - (rot_y + py) / 2, rot_y, py)


def _stated_geo_transform(
    tags: Mapping[int, tuple[object, ...]],
) -> tuple[float, float, float, float, float, float] | None:
    matrix = tags.get(_TAG_MODEL_TRANSFORMATION)
    if matrix and len(matrix) >= _TRANSFORMATION_MATRIX_SIZE:
        nums = [float(v) for v in matrix[:_TRANSFORMATION_MATRIX_SIZE] if isinstance(v, (int, float))]
        if len(nums) == _TRANSFORMATION_MATRIX_SIZE:
            return (nums[3], nums[0], nums[1], nums[7], nums[4], nums[5])
    scale = tags.get(_TAG_MODEL_PIXEL_SCALE)
    tie = tags.get(_TAG_MODEL_TIEPOINT)
    if scale and tie and len(scale) >= _PIXEL_SCALE_MIN_VALUES and len(tie) >= _TIEPOINT_MIN_VALUES:
        sx = float(scale[0]) if isinstance(scale[0], (int, float)) else 0.0
        sy = float(scale[1]) if isinstance(scale[1], (int, float)) else 0.0
        px = float(tie[0]) if isinstance(tie[0], (int, float)) else 0.0
        py = float(tie[1]) if isinstance(tie[1], (int, float)) else 0.0
        gx = float(tie[3]) if isinstance(tie[3], (int, float)) else 0.0
        gy = float(tie[4]) if isinstance(tie[4], (int, float)) else 0.0
        if sx > 0 and sy > 0:
            return (gx - px * sx, sx, 0.0, gy + py * sy, 0.0, -sy)
    return None


def _compute_bounds(
    geo_transform: tuple[float, float, float, float, float, float] | None,
    width: int,
    height: int,
) -> tuple[float, float, float, float] | None:
    if geo_transform is None or width <= 0 or height <= 0:
        return None
    ox, px, rot_x, oy, rot_y, py = geo_transform
    corners = [(col, row) for col in (0, width) for row in (0, height)]
    xs = [ox + px * col + rot_x * row for col, row in corners]
    ys = [oy + rot_y * col + py * row for col, row in corners]
    return (min(xs), min(ys), max(xs), max(ys))


__all__ = ["GeoReference", "georeference", "int_tuple"]
