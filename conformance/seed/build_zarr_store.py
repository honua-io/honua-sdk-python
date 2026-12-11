#!/usr/bin/env python3
"""Write a small uncompressed, consolidated Zarr v2 datacube over the seeded test_service extent.

The store holds one float32 ``temperature`` variable on a CF ``lat``/``lon`` grid. Every value is
``row * 100 + column`` so a chunk read can be checked against the authored grid. Standard library only.
"""
from __future__ import annotations

import json
import struct
import sys
from pathlib import Path

ROWS, COLUMNS = 8, 8
LON_MIN, LAT_MIN, STEP = -122.5, 37.7, 0.02


def _array_meta(shape: list[int], dtype: str) -> dict[str, object]:
    return {"zarr_format": 2, "shape": shape, "chunks": shape, "dtype": dtype, "compressor": None,
            "fill_value": None, "filters": None, "order": "C"}


def _write_array(folder: Path, array: tuple[dict[str, object], dict[str, object], bytes]) -> None:
    meta, attrs, payload = array
    folder.mkdir(parents=True, exist_ok=True)
    (folder / ".zarray").write_text(json.dumps(meta), encoding="utf-8")
    (folder / ".zattrs").write_text(json.dumps(attrs), encoding="utf-8")
    dimensions = attrs["_ARRAY_DIMENSIONS"]
    if not isinstance(dimensions, list):
        raise TypeError(f"{folder.name} has no dimension list")
    (folder / ".".join("0" for _ in dimensions)).write_bytes(payload)


def build(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    lats = [LAT_MIN + STEP * (ROWS - 1 - row) + STEP / 2 for row in range(ROWS)]
    lons = [LON_MIN + STEP * column + STEP / 2 for column in range(COLUMNS)]
    grid = [float(row * 100 + column) for row in range(ROWS) for column in range(COLUMNS)]
    arrays = {
        "lat": (_array_meta([ROWS], "<f8"), {"_ARRAY_DIMENSIONS": ["lat"], "standard_name": "latitude",
                                              "units": "degrees_north"}, struct.pack(f"<{ROWS}d", *lats)),
        "lon": (_array_meta([COLUMNS], "<f8"), {"_ARRAY_DIMENSIONS": ["lon"], "standard_name": "longitude",
                                                 "units": "degrees_east"}, struct.pack(f"<{COLUMNS}d", *lons)),
        "temperature": (_array_meta([ROWS, COLUMNS], "<f4"),
                        {"_ARRAY_DIMENSIONS": ["lat", "lon"], "units": "degC", "standard_name": "air_temperature"},
                        struct.pack(f"<{ROWS * COLUMNS}f", *grid)),
    }
    group_attrs = {"Conventions": "CF-1.8", "title": "SDK certification datacube"}
    (root / ".zgroup").write_text(json.dumps({"zarr_format": 2}), encoding="utf-8")
    (root / ".zattrs").write_text(json.dumps(group_attrs), encoding="utf-8")
    consolidated: dict[str, object] = {".zgroup": {"zarr_format": 2}, ".zattrs": group_attrs}
    for name, (meta, attrs, payload) in arrays.items():
        _write_array(root / name, (meta, attrs, payload))
        consolidated[f"{name}/.zarray"] = meta
        consolidated[f"{name}/.zattrs"] = attrs
    (root / ".zmetadata").write_text(
        json.dumps({"zarr_consolidated_format": 1, "metadata": consolidated}), encoding="utf-8"
    )


if __name__ == "__main__":
    build(Path(sys.argv[1]))
