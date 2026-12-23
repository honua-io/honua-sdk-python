"""Which value marks a missing pixel in a COG window, and which pixels are missing."""

from __future__ import annotations

import math
import struct
from collections.abc import Mapping
from dataclasses import dataclass

from ._cog_models import CogMetadata
from .errors import HonuaCogError

_SAMPLE_CODES: Mapping[str, str] = {
    "uint8": "B",
    "int8": "b",
    "uint16": "H",
    "int16": "h",
    "uint32": "I",
    "int32": "i",
    "float32": "f",
    "float64": "d",
}
_FLOAT_PIXEL_TYPES = frozenset({"float32", "float64"})


@dataclass(frozen=True, slots=True)
class WindowNodata:
    """The value given to the missing pixels of a window, and whether the file declares it."""

    value: int | float
    is_declared: bool


def _as_sample(value: float, pixel_type: str) -> int | float | None:
    """Return *value* as the file stores it, or ``None`` when the pixel type cannot hold it."""
    code = f"<{_SAMPLE_CODES[pixel_type]}"
    is_float = pixel_type in _FLOAT_PIXEL_TYPES
    if not is_float and value % 1 != 0:
        return None
    try:
        packed = struct.pack(code, value if is_float else int(value))
    except (struct.error, OverflowError):
        return None
    sample: int | float = struct.unpack(code, packed)[0]
    return sample


def declared_nodata(metadata: CogMetadata) -> WindowNodata | None:
    """Return the nodata value the file declares, or ``None`` when its pixels cannot hold one."""
    if metadata.nodata is None:
        return None
    for parse in (int, float):
        try:
            value = _as_sample(parse(metadata.nodata), metadata.pixel_type)
        except ValueError:
            continue
        return None if value is None else WindowNodata(value, is_declared=True)
    return None


def _is_same_sample(left: float, right: float) -> bool:
    return left == right or (math.isnan(left) and math.isnan(right))


def check_fill_value(metadata: CogMetadata, fill_value: float | None) -> None:
    """Refuse a *fill_value* that the pixels cannot hold or that contradicts the file."""
    if fill_value is None:
        return
    fill = _as_sample(fill_value, metadata.pixel_type)
    if fill is None:
        raise ValueError(f"fill_value {fill_value!r} does not fit the {metadata.pixel_type} pixels of this COG.")
    declared = declared_nodata(metadata)
    if declared is not None and not _is_same_sample(fill, declared.value):
        raise ValueError(
            f"This COG declares nodata {metadata.nodata}, so missing pixels cannot be filled with {fill_value!r}. "
            "Leave fill_value out."
        )


def chosen_nodata(metadata: CogMetadata, fill_value: float | None) -> WindowNodata:
    """Return the caller's *fill_value* for the gaps of a file that declares no usable nodata value."""
    fill = None if fill_value is None else _as_sample(fill_value, metadata.pixel_type)
    if fill is None:
        reason = "no nodata value"
        if metadata.nodata is not None:
            reason = f"nodata {metadata.nodata}, which its {metadata.pixel_type} pixels cannot hold"
        raise HonuaCogError(
            "nodata-undeclared",
            f"The window includes pixels that this COG does not contain, and the file declares {reason}. "
            "Pass fill_value to choose the value of those pixels, or read a window inside the image.",
        )
    return WindowNodata(fill, is_declared=False)


def sample_bytes(value: float, pixel_type: str) -> bytes:
    """Encode one sample as it is laid out in a decoded tile."""
    return struct.pack(f"<{_SAMPLE_CODES[pixel_type]}", value)


def mask_nodata_samples(samples: bytes, nodata: float, pixel_type: str) -> bytes:
    """Return one byte per sample: 0 where the sample is *nodata*, 1 elsewhere."""
    code = _SAMPLE_CODES[pixel_type]
    values = struct.unpack(f"<{len(samples) // struct.calcsize(f'<{code}')}{code}", samples)
    if math.isnan(nodata):
        return bytes(not math.isnan(value) for value in values)
    return bytes(value != nodata for value in values)
