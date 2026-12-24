"""Unusual, unknown and hostile names of a coordinate system."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import pytest

from honua_sdk import HonuaError
from honua_sdk._geojson_crs import crs_from_geojson
from honua_sdk.geopandas import to_geodataframe
from honua_sdk.io import CsvWriteOptions, write_csv_features, write_flatgeobuf
from honua_sdk.models import FeatureSet, QueryFeature

from _reference_readers import ask_source


@pytest.mark.parametrize(
    "name",
    ["EPSG:" + ":" * 40 + "x", "a:" * 400 + "x", "EPSG:" + "1." * 400 + "x", "EPSG:" * 20_000 + "x", "9" * 5_000],
    ids=["colons", "letters", "numbers", "authorities", "digits"],
)
def test_a_strange_name_of_a_system_is_read_quickly(name: str) -> None:
    point = {"type": "Point", "coordinates": [1.0, 2.0]}
    rows = [{"type": "Feature", "id": number, "properties": {}, "geometry": point} for number in range(100)]
    crs = {"type": "name", "properties": {"name": name}}
    page = {"type": "FeatureCollection", "crs": crs, "numberMatched": 100, "features": rows}
    started = time.perf_counter()
    assert crs_from_geojson(page) == name
    assert ask_source("ogc-features", page, {}).features[-1].spatial_reference == {"wkt": name}
    assert time.perf_counter() - started < 10


@pytest.mark.parametrize("wkid", [2_000_000, "9" * 5_000], ids=["unregistered", "digits"])
def test_a_file_is_not_written_in_a_system_that_no_registry_knows(wkid: Any, tmp_path: Path) -> None:
    point = {"type": "Point", "coordinates": [1.0, 2.0]}
    reference = {"wkid": wkid} if isinstance(wkid, int) else {"wkt": wkid}
    features = [QueryFeature(id=1, properties={}, geometry=point, spatial_reference=reference)]

    with pytest.raises(HonuaError, match="FlatGeobufWriteOptions"):
        write_flatgeobuf(features, tmp_path / "out.fgb")
    with pytest.raises(ValueError, match="not latitude and longitude"):
        write_csv_features(features, tmp_path / "out.csv", options=CsvWriteOptions(geometry_mode="latlon"))


def test_a_code_with_thousands_of_digits_names_no_system() -> None:
    row = {"attributes": {}, "geometry": {"x": 1.0, "y": 2.0}}
    feature_set = FeatureSet.from_dict({"features": [row], "spatialReference": {"wkid": "9" * 5_000}})
    assert to_geodataframe(feature_set).crs is None


@pytest.mark.parametrize("reference", [{"wkid": 32610.0}, {"wkid": "32610"}, {"wkid": 32610, "wkt": "\ud800"}])
def test_unusual_forms_of_a_reference_are_read(reference: dict[str, Any]) -> None:
    row = {"attributes": {}, "geometry": {"x": 1.0, "y": 2.0}}
    assert to_geodataframe(FeatureSet.from_dict({"features": [row], "spatialReference": reference})).crs == "EPSG:32610"


def test_text_that_cannot_be_encoded_names_no_system() -> None:
    row = {"attributes": {}, "geometry": {"x": 1.0, "y": 2.0}}
    feature_set = FeatureSet.from_dict({"features": [row], "spatialReference": {"wkt": "\ud800"}})
    with pytest.raises(HonuaError, match="crs argument"):
        to_geodataframe(feature_set)
