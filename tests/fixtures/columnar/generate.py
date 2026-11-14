"""Regenerate the synthetic IPC/GeoParquet fixtures with the GeoPandas test extra."""
from __future__ import annotations

import json
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
from pyproj import CRS


def generate(destination: Path) -> None:
    crs = CRS.from_epsg(3857).to_json_dict()
    field = pa.field("shape", pa.binary(), metadata={
        b"ARROW:extension:name": b"geoarrow.wkb",
        b"ARROW:extension:metadata": json.dumps({"crs": crs}).encode(),
    })
    geo = {"version": "1.1.0", "primary_column": "shape", "columns": {
        "shape": {"encoding": "WKB", "geometry_types": ["Point"], "crs": crs}}}
    schema = pa.schema([pa.field("id", pa.int64()), field],
                       metadata={b"geo": json.dumps(geo).encode()})
    table = pa.Table.from_arrays([
        pa.array([1, 2]),
        pa.array([bytes.fromhex("0101000000000000000000f03f0000000000000040"), None]),
    ], schema=schema)
    destination.mkdir(parents=True, exist_ok=True)
    with pa.OSFile(str(destination / "points.arrow"), "wb") as sink:
        with pa.ipc.new_stream(sink, schema) as writer:
            writer.write_table(table)
    pq.write_table(table, destination / "points.parquet")


if __name__ == "__main__":
    generate(Path(__file__).parent)
