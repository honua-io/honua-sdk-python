"""The Layers of the offline server and the rows in them."""

from __future__ import annotations

import io
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import geopandas
import pyarrow
import pyarrow.ipc
from shapely.geometry import Point, Polygon, box, mapping

_ROW_COUNT = 3
_FIELD_TYPES = {str: "esriFieldTypeString", int: "esriFieldTypeInteger", float: "esriFieldTypeDouble"}


SQUARES = [box(-156.5 + row / 10, 20.8, -156.42 + row / 10, 20.88) for row in range(_ROW_COUNT)]
POINTS = [square.centroid for square in SQUARES]


@dataclass(frozen=True)
class Layer:
    """Three features, named by what their fields hold."""

    values: dict[str, tuple[Any, Any, Any]]
    object_id_field: str = "objectid"
    geometries: Sequence[Point | Polygon] = tuple(SQUARES)

    def attributes(self) -> list[dict[str, Any]]:
        columns = {self.object_id_field: tuple(range(1, _ROW_COUNT + 1)), **self.values}
        return [{name: values[row] for name, values in columns.items()} for row in range(_ROW_COUNT)]

    def fields(self) -> list[dict[str, Any]]:
        described = [{"name": name, "type": _FIELD_TYPES[type(values[0])], "alias": name} for name, values in self.values.items()]
        return [{"name": self.object_id_field, "type": "esriFieldTypeOID", "alias": self.object_id_field}, *described]

    def refused_fields(self, requested: list[str]) -> list[str]:
        known = {name.casefold() for name in self.attributes()[0]}
        return [name for name in requested if name != "*" and name.casefold() not in known]


_ZONING = Layer({"island": ("Maui",) * 3, "zone_code": ("929", "1", "2"), "cp_area": ("Kihei", "Lahaina", "Hana")})
_PARCELS = Layer(
    {
        "name": ("Parcel A", "Parcel B", "Parcel C"),
        "status": ("active",) * 3,
        "zone": ("R1", "R1", "C2"),
        "area": (1200.0, 1500.5, 1100.0),
    }
)
LAYERS: dict[tuple[str, int], Layer] = {
    ("maui-zoning", 2): _ZONING,
    ("maui-parcels", 1): Layer({"tmk_txt": ("237004006", "237004007", "237004008"), "taxacres": (1.5, 2.25, 0.75)}),
    ("parcels", 0): _PARCELS,
    ("Survey/Parcels", 0): Layer({"NAME": ("North", "East", "South"), "POP": (1200, 1900, 4100), "STATUS": ("stale",) * 3}),
    ("svc", 0): _PARCELS,
    ("transport", 0): Layer({"name": ("Harbor", "Center", "Airport")}, "OBJECTID", geometries=POINTS),
    ("transport", 1): Layer({"name": ("First St", "Main St", "Hill Rd"), "STATUS": ("OPEN",) * 3}, "OBJECTID"),
    ("stations", 0): Layer({"name": ("North", "East", "South")}),
    ("parks", 0): Layer({"name": ("Hill", "Shore", "Garden")}),
    ("test_service", 0): Layer(
        {
            "name": ("One", "Two", "Three"),
            "status": ("active",) * 3,
            "count": (12, 8, 5),
            "uid": ("u-1", "u-2", "u-3"),
            "description": ("sdk-python-smoke:1", "sdk-python-smoke:2", "sdk-python-smoke:3"),
        },
        geometries=POINTS,
    ),
    ("warehouse_parcels", 0): Layer({"parcel_id": ("w-1", "w-2", "w-3"), "assessed_value": (150000.0, 240000.0, 310000.0)}),
}


def geojson_features(layer: Layer) -> list[dict[str, Any]]:
    """The rows of *layer* as GeoJSON features."""
    return [
        {"type": "Feature", "id": row[layer.object_id_field], "geometry": mapping(square), "properties": row}
        for row, square in zip(layer.attributes(), layer.geometries, strict=True)
    ]


def _frame(layer: Layer, srid: int, rows: int) -> geopandas.GeoDataFrame:
    return geopandas.GeoDataFrame(layer.attributes(), geometry=list(layer.geometries), crs=4326).to_crs(srid).head(rows)


def arrow_stream(layer: Layer, srid: int, rows: int) -> bytes:
    """The first *rows* of *layer* as a GeoArrow IPC stream."""
    table = pyarrow.table(_frame(layer, srid, rows).to_arrow(index=False, geometry_encoding="WKB"))
    sink = io.BytesIO()
    with pyarrow.ipc.new_stream(sink, table.schema) as writer:
        writer.write_table(table)
    return sink.getvalue()


def parquet_file(layer: Layer, srid: int, rows: int) -> bytes:
    """The first *rows* of *layer* as a GeoParquet file."""
    sink = io.BytesIO()
    _frame(layer, srid, rows).to_parquet(sink, index=False)
    return sink.getvalue()
