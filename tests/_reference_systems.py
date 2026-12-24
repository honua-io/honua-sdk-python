"""Places in coordinate systems of every kind, and files that GDAL and Arrow write and read without the SDK."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

pyproj = pytest.importorskip("pyproj")
shapely = pytest.importorskip("shapely")
pytest.importorskip("geopandas")

_LOCAL_EQUAL_AREA = "+proj=laea +lat_0=40 +lon_0=-120 +x_0=1000 +y_0=2000 +datum=NAD83 +units=m +no_defs"


@dataclass(frozen=True)
class Place:
    """One position, as longitude and latitude and as x, y in ``crs``."""

    crs: str
    longitude: float
    latitude: float

    @property
    def system(self) -> Any:
        return pyproj.CRS.from_user_input(self.crs)

    @property
    def xy(self) -> tuple[float, float]:
        to_system = pyproj.Transformer.from_crs(self.system.geodetic_crs, self.system, always_xy=True)
        x, y = to_system.transform(self.longitude, self.latitude)
        return round(x, 6), round(y, 6)

    @property
    def spatial_reference(self) -> dict[str, Any]:
        """The GeoServices name of the system: its WKID, or its definition when it has none."""
        authority = self.system.to_authority()
        return {"wkid": int(authority[1])} if authority else {"wkt": self.system.to_wkt("WKT1_ESRI")}

    def is_system_of(self, crs: Any) -> bool:
        return crs is not None and pyproj.CRS.from_user_input(crs).equals(self.system, ignore_axis_order=True)

    def assert_is_at(self, crs: Any, geometry: Any) -> None:
        """Check the label and the coordinates."""
        assert self.is_system_of(crs), f"{crs} is not {self.crs}"
        assert (geometry.x, geometry.y) == pytest.approx(self.xy, abs=1e-5)


PLACES = {
    "geographic": Place("EPSG:4326", -122.5, 37.75),
    "web-mercator": Place("EPSG:3857", -122.5, 37.75),
    "false-easting": Place("EPSG:32610", -122.5, 37.75),
    "north-first": Place("EPSG:2193", 174.78, -41.29),
    "esri-only": Place("ESRI:102008", -122.5, 37.75),
    "custom": Place(_LOCAL_EQUAL_AREA, -122.5, 37.75),
}
every_place = pytest.mark.parametrize("place", PLACES.values(), ids=PLACES.keys())


def write_flatgeobuf_with_gdal(path: Path, place: Place | None) -> Path:
    """Write one point. Without a *place*, the file states no coordinate system."""
    raw = pytest.importorskip("pyogrio.raw")
    numpy = pytest.importorskip("numpy")
    point = shapely.to_wkb(shapely.Point(*(place.xy if place else (500_000.0, 4_200_000.0))))
    raw.write(
        path,
        geometry=numpy.array([point], dtype=object),
        field_data=[numpy.array(["a"], dtype=object)],
        fields=["name"],
        geometry_type="Point",
        crs=place.system.to_wkt() if place else None,
        driver="FlatGeobuf",
    )
    return path


def read_with_gdal(path: Path) -> tuple[str | None, Any]:
    """Return the coordinate system that GDAL finds in the file, and its first geometry."""
    raw = pytest.importorskip("pyogrio.raw")
    meta, _, geometries, _ = raw.read(path)
    return meta["crs"], shapely.from_wkb(geometries[0])


def write_geoparquet_with_arrow(path: Path, place: Place | None) -> Path:
    """Write one point. Without a *place*, the file says that its coordinate system is unknown."""
    pa = pytest.importorskip("pyarrow")
    pq = pytest.importorskip("pyarrow.parquet")
    point = shapely.to_wkb(shapely.Point(*(place.xy if place else (500_000.0, 4_200_000.0))))
    column = {"encoding": "WKB", "geometry_types": ["Point"], "crs": place.system.to_json_dict() if place else None}
    geo = {"version": "1.1.0", "primary_column": "geometry", "columns": {"geometry": column}}
    table = pa.table({"name": ["a"], "geometry": pa.array([point], pa.binary())})
    pq.write_table(table.replace_schema_metadata({"geo": json.dumps(geo)}), path)
    return path
