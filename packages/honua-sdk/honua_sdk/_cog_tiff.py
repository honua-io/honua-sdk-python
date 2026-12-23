"""Pure-Python TIFF/BigTIFF/GeoTIFF IFD and GeoKey parser for COG Range probes."""

from __future__ import annotations

import struct
from collections.abc import Mapping
from dataclasses import dataclass, replace

from ._cog_models import CogMask, CogMetadata, CogOverviewLevel
from .errors import HonuaCogError

_TIFF_MAGIC_CLASSIC = 42
_TIFF_MAGIC_BIG = 43
_CLASSIC_HEADER_BYTES = 8
_BIGTIFF_HEADER_BYTES = 16

_TAG_NEW_SUBFILE_TYPE = 254
_TAG_IMAGE_WIDTH = 256
_TAG_IMAGE_LENGTH = 257
_TAG_BITS_PER_SAMPLE = 258
_TAG_COMPRESSION = 259
_TAG_PHOTOMETRIC = 262
_TAG_SAMPLES_PER_PIXEL = 277
_TAG_PLANAR_CONFIGURATION = 284
_TAG_PREDICTOR = 317
_TAG_TILE_WIDTH = 322
_TAG_TILE_LENGTH = 323
_TAG_TILE_OFFSETS = 324
_TAG_TILE_BYTE_COUNTS = 325
_TAG_SAMPLE_FORMAT = 339
_TAG_JPEG_TABLES = 347
_TAG_MODEL_PIXEL_SCALE = 33550
_TAG_MODEL_TIEPOINT = 33922
_TAG_MODEL_TRANSFORMATION = 34264
_TAG_GEO_KEY_DIRECTORY = 34735
_TAG_GDAL_NODATA = 42113

_GEOKEY_RASTER_TYPE = 1025
_GEOKEY_GEOGRAPHIC_TYPE = 2048
_GEOKEY_PROJECTED_CS_TYPE = 3072
_USER_DEFINED_EPSG = 32767
_RASTER_PIXEL_IS_POINT = 2
_MASK_SUBFILE_BIT = 4
_BITS_PER_BYTE = 8
_MIN_GEOKEY_ENTRIES = 4
_TRANSFORMATION_MATRIX_SIZE = 16
_PIXEL_SCALE_MIN_VALUES = 2
_TIEPOINT_MIN_VALUES = 6

_TYPE_INFO: Mapping[int, tuple[int, str]] = {
    1: (1, "B"),
    2: (1, "s"),
    3: (2, "H"),
    4: (4, "I"),
    5: (8, "II"),
    6: (1, "b"),
    7: (1, "B"),
    8: (2, "h"),
    9: (4, "i"),
    10: (8, "ii"),
    11: (4, "f"),
    12: (8, "d"),
    16: (8, "Q"),
    17: (8, "q"),
    18: (8, "Q"),
}

_COMPRESSION_NAMES: Mapping[int, str] = {
    1: "NONE",
    5: "LZW",
    6: "JPEG",
    7: "JPEG",
    8: "DEFLATE",
    32946: "DEFLATE",
    50000: "ZSTD",
    50001: "WEBP",
}

_PIXEL_TYPE_MAP: Mapping[tuple[int, int], str] = {
    (1, 8): "uint8",
    (2, 8): "int8",
    (1, 16): "uint16",
    (2, 16): "int16",
    (1, 32): "uint32",
    (2, 32): "int32",
    (3, 32): "float32",
    (3, 64): "float64",
}


@dataclass(frozen=True, slots=True)
class TiffHeader:
    """Parsed TIFF or BigTIFF preamble."""

    byte_order: str
    is_bigtiff: bool
    first_ifd_offset: int


def parse_tiff_header(buf: bytes) -> TiffHeader:
    """Parse classic TIFF or BigTIFF magic bytes and initial IFD offset."""
    if len(buf) < _CLASSIC_HEADER_BYTES:
        raise HonuaCogError("invalid-metadata", "COG header buffer is shorter than 8 bytes.")
    marker = buf[:2]
    if marker == b"II":
        byte_order = "<"
    elif marker == b"MM":
        byte_order = ">"
    else:
        raise HonuaCogError("unsupported-format", "Asset is not a valid TIFF/GeoTIFF file.")
    magic = struct.unpack(f"{byte_order}H", buf[2:4])[0]
    if magic == _TIFF_MAGIC_CLASSIC:
        first_ifd = struct.unpack(f"{byte_order}I", buf[4:8])[0]
        return TiffHeader(byte_order=byte_order, is_bigtiff=False, first_ifd_offset=first_ifd)
    if magic == _TIFF_MAGIC_BIG:
        if len(buf) < _BIGTIFF_HEADER_BYTES:
            raise HonuaCogError("invalid-metadata", "BigTIFF header buffer is shorter than 16 bytes.")
        first_ifd = struct.unpack(f"{byte_order}Q", buf[8:16])[0]
        return TiffHeader(byte_order=byte_order, is_bigtiff=True, first_ifd_offset=first_ifd)
    raise HonuaCogError("unsupported-format", f"Unsupported TIFF magic number: {magic}.")


def _read_tag_values(buf: bytes, header: TiffHeader, entry: tuple[int, int, bytes]) -> tuple[object, ...] | None:
    field_type, count, raw_value = entry
    info = _TYPE_INFO.get(field_type)
    if info is None or count <= 0:
        return ()
    unit_size, fmt_char = info
    total_bytes = unit_size * count
    inline_cap = 8 if header.is_bigtiff else 4
    if total_bytes <= inline_cap:
        data = raw_value[:total_bytes]
    else:
        offset_fmt = f"{header.byte_order}Q" if header.is_bigtiff else f"{header.byte_order}I"
        value_offset = struct.unpack(offset_fmt, raw_value)[0]
        if value_offset + total_bytes > len(buf):
            return None
        data = buf[value_offset : value_offset + total_bytes]
    if fmt_char == "s":
        return (data.rstrip(b"\x00").decode("utf-8", errors="replace"),)
    if len(fmt_char) == 1:
        return struct.unpack(f"{header.byte_order}{count}{fmt_char}", data)
    return struct.unpack(f"{header.byte_order}{fmt_char * count}", data)


def _decode_ifd_entry(
    buf: bytes,
    header: TiffHeader,
    pos: int,
) -> tuple[int, int, int, bytes]:
    if header.is_bigtiff:
        tag, field_type, count = struct.unpack(f"{header.byte_order}HHQ", buf[pos : pos + 12])
        return (tag, field_type, count, buf[pos + 12 : pos + 20])
    tag, field_type, count = struct.unpack(f"{header.byte_order}HHI", buf[pos : pos + 8])
    return (tag, field_type, count, buf[pos + 8 : pos + 12])


def _parse_single_ifd(
    buf: bytes,
    header: TiffHeader,
    offset: int,
) -> tuple[dict[int, tuple[object, ...]], int, int | None]:
    count_size = 8 if header.is_bigtiff else 2
    entry_size = 20 if header.is_bigtiff else 12
    next_size = 8 if header.is_bigtiff else 4
    if offset + count_size > len(buf):
        return ({}, 0, offset + count_size + 4096)
    count_fmt = f"{header.byte_order}Q" if header.is_bigtiff else f"{header.byte_order}H"
    entry_count = struct.unpack(count_fmt, buf[offset : offset + count_size])[0]
    ifd_end = offset + count_size + entry_count * entry_size + next_size
    if ifd_end > len(buf):
        return ({}, 0, ifd_end)
    tags: dict[int, tuple[object, ...]] = {}
    max_needed: int | None = None
    pos = offset + count_size
    for _ in range(entry_count):
        tag, field_type, count, raw_val = _decode_ifd_entry(buf, header, pos)
        pos += entry_size
        values = _read_tag_values(buf, header, (field_type, count, raw_val))
        if values is None:
            info = _TYPE_INFO.get(field_type)
            if info is not None:
                offset_fmt = f"{header.byte_order}Q" if header.is_bigtiff else f"{header.byte_order}I"
                needed = struct.unpack(offset_fmt, raw_val)[0] + info[0] * count
                max_needed = needed if max_needed is None else max(max_needed, needed)
        else:
            tags[tag] = values
    next_fmt = f"{header.byte_order}Q" if header.is_bigtiff else f"{header.byte_order}I"
    return (tags, struct.unpack(next_fmt, buf[pos : pos + next_size])[0], max_needed)


def required_header_extent(buf: bytes) -> int | None:
    """Return the byte length required to cover all IFDs and tag arrays, or ``None`` if complete."""
    header = parse_tiff_header(buf)
    offset = header.first_ifd_offset
    seen: set[int] = set()
    max_needed: int | None = None
    while offset and offset not in seen:
        seen.add(offset)
        _, next_ifd, needed = _parse_single_ifd(buf, header, offset)
        if needed is not None:
            max_needed = needed if max_needed is None else max(max_needed, needed)
        if next_ifd > len(buf):
            needed_next = next_ifd + 4096
            max_needed = needed_next if max_needed is None else max(max_needed, needed_next)
            break
        offset = next_ifd
    return max_needed


def _first_int(tags: Mapping[int, tuple[object, ...]], tag: int, default: int = 0) -> int:
    values = tags.get(tag)
    if not values:
        return default
    first = values[0]
    return int(first) if isinstance(first, (int, float)) else default


def _int_tuple(tags: Mapping[int, tuple[object, ...]], tag: int) -> tuple[int, ...]:
    values = tags.get(tag)
    if not values:
        return ()
    return tuple(int(v) for v in values if isinstance(v, (int, float)))


def _inline_geo_keys(tags: Mapping[int, tuple[object, ...]]) -> dict[int, int]:
    """Return the GeoKeys whose value is stored in the key directory itself."""
    keys = _int_tuple(tags, _TAG_GEO_KEY_DIRECTORY)
    if len(keys) < _MIN_GEOKEY_ENTRIES:
        return {}
    inline: dict[int, int] = {}
    for idx in range(keys[3]):
        base = _MIN_GEOKEY_ENTRIES + idx * _MIN_GEOKEY_ENTRIES
        if base + 3 >= len(keys):
            break
        key_id, tag_loc, _, val_offset = keys[base : base + 4]
        if tag_loc == 0 and val_offset != _USER_DEFINED_EPSG:
            inline[key_id] = val_offset
    return inline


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


def _build_overviews(ifds: list[dict[int, tuple[object, ...]]]) -> tuple[CogOverviewLevel, ...]:
    levels: list[CogOverviewLevel] = []
    masks: dict[tuple[int, int], CogMask] = {}
    for idx, tags in enumerate(ifds):
        if _first_int(tags, _TAG_NEW_SUBFILE_TYPE) & _MASK_SUBFILE_BIT:
            masks[(_first_int(tags, _TAG_IMAGE_WIDTH), _first_int(tags, _TAG_IMAGE_LENGTH))] = _build_mask(tags)
            continue
        lvl_tw = _first_int(tags, _TAG_TILE_WIDTH)
        lvl_th = _first_int(tags, _TAG_TILE_LENGTH)
        if lvl_tw <= 0 or lvl_th <= 0:
            continue
        levels.append(
            CogOverviewLevel(
                index=idx,
                width=_first_int(tags, _TAG_IMAGE_WIDTH),
                height=_first_int(tags, _TAG_IMAGE_LENGTH),
                tile_width=lvl_tw,
                tile_height=lvl_th,
                tile_offsets=_int_tuple(tags, _TAG_TILE_OFFSETS),
                tile_byte_counts=_int_tuple(tags, _TAG_TILE_BYTE_COUNTS),
                jpeg_tables=bytes(_int_tuple(tags, _TAG_JPEG_TABLES)),
            )
        )
    return tuple(replace(level, mask=masks.get((level.width, level.height))) for level in levels)


def _build_mask(tags: Mapping[int, tuple[object, ...]]) -> CogMask:
    return CogMask(
        tile_width=_first_int(tags, _TAG_TILE_WIDTH),
        tile_height=_first_int(tags, _TAG_TILE_LENGTH),
        tile_offsets=_int_tuple(tags, _TAG_TILE_OFFSETS),
        tile_byte_counts=_int_tuple(tags, _TAG_TILE_BYTE_COUNTS),
        compression=_compression_name(tags),
        bits_per_sample=_first_int(tags, _TAG_BITS_PER_SAMPLE, 1),
    )


def _compression_name(tags: Mapping[int, tuple[object, ...]]) -> str:
    code = _first_int(tags, _TAG_COMPRESSION, 1)
    return _COMPRESSION_NAMES.get(code, f"UNKNOWN({code})")


def _collect_ifds(buf: bytes) -> tuple[TiffHeader, list[dict[int, tuple[object, ...]]]]:
    header = parse_tiff_header(buf)
    offset = header.first_ifd_offset
    seen: set[int] = set()
    ifds: list[dict[int, tuple[object, ...]]] = []
    while offset and offset not in seen:
        seen.add(offset)
        tags, next_ifd, needed = _parse_single_ifd(buf, header, offset)
        if needed is not None:
            raise HonuaCogError("invalid-metadata", "COG IFD extends beyond the fetched header buffer.")
        ifds.append(tags)
        offset = next_ifd
    if not ifds:
        raise HonuaCogError("invalid-metadata", "COG contains no TIFF Image File Directories.")
    return (header, ifds)


def _resolve_pixel_type(header: TiffHeader, primary: Mapping[int, tuple[object, ...]]) -> tuple[int, int, str]:
    bits = _first_int(primary, _TAG_BITS_PER_SAMPLE, _BITS_PER_BYTE)
    sample_format = _first_int(primary, _TAG_SAMPLE_FORMAT, 1)
    pixel_type = _PIXEL_TYPE_MAP.get((sample_format, bits))
    if pixel_type is None:
        raise HonuaCogError(
            "unsupported-sample-type",
            f"Unsupported TIFF sample layout (sampleFormat={sample_format}, bitsPerSample={bits}).",
        )
    if header.byte_order == ">" and bits > _BITS_PER_BYTE:
        raise HonuaCogError(
            "unsupported-format",
            "Big-endian multi-byte COG samples are not supported for direct client-side decoding.",
        )
    return (bits, sample_format, pixel_type)


def parse_ifd_chain(buf: bytes, *, size_bytes: int | None = None, etag: str | None = None) -> CogMetadata:
    """Parse all IFDs in *buf* into a validated :class:`CogMetadata` record."""
    header, ifds = _collect_ifds(buf)
    primary = ifds[0]
    width, height = _first_int(primary, _TAG_IMAGE_WIDTH), _first_int(primary, _TAG_IMAGE_LENGTH)
    tile_width, tile_height = _first_int(primary, _TAG_TILE_WIDTH), _first_int(primary, _TAG_TILE_LENGTH)
    if width <= 0 or height <= 0 or tile_width <= 0 or tile_height <= 0:
        raise HonuaCogError("unsupported-format", "Source GeoTIFF is not internally tiled (missing tile dimensions).")
    bits, sample_format, pixel_type = _resolve_pixel_type(header, primary)
    geo_keys = _inline_geo_keys(primary)
    geo_transform = _parse_geo_transform(primary, geo_keys)
    nodata_vals = primary.get(_TAG_GDAL_NODATA)
    return CogMetadata(
        width=width,
        height=height,
        tile_width=tile_width,
        tile_height=tile_height,
        band_count=max(1, _first_int(primary, _TAG_SAMPLES_PER_PIXEL, 1)),
        bits_per_sample=bits,
        sample_format=sample_format,
        pixel_type=pixel_type,
        compression=_compression_name(primary),
        predictor=_first_int(primary, _TAG_PREDICTOR, 1),
        photometric=_first_int(primary, _TAG_PHOTOMETRIC, 1),
        planar_configuration=_first_int(primary, _TAG_PLANAR_CONFIGURATION, 1),
        srid=geo_keys.get(_GEOKEY_PROJECTED_CS_TYPE) or geo_keys.get(_GEOKEY_GEOGRAPHIC_TYPE),
        geo_transform=geo_transform,
        bounds=_compute_bounds(geo_transform, width, height),
        nodata=str(nodata_vals[0]) if nodata_vals else None,
        overviews=_build_overviews(ifds),
        etag=etag,
        size_bytes=size_bytes,
        byte_order=header.byte_order,
    )
