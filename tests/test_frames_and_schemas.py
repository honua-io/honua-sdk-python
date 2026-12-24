"""Data frames keep every value of a response, and an OGC schema keeps the types that it states."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from honua_sdk import HonuaClient
from honua_sdk.models import FieldType, LayerSchema

_LARGE = 2**53 + 1
_UNSIGNED = 2**64 - 1


def _response(rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {"features": [{"attributes": row, "geometry": {"x": 1.0, "y": 2.0}} for row in rows]}


def test_large_integers_beside_a_missing_value_keep_every_digit() -> None:
    pytest.importorskip("geopandas")
    from honua_sdk.geopandas import features_to_geodataframe

    frame = features_to_geodataframe(_response([{"parcel": _LARGE, "size": 1}, {"parcel": None, "size": None}, {}]))

    assert frame["parcel"].tolist()[0] == _LARGE
    assert frame["parcel"].isna().tolist() == [False, True, True]
    assert frame["size"].dtype == float


def test_an_integer_above_the_signed_range_beside_a_missing_value_keeps_every_digit() -> None:
    pytest.importorskip("geopandas")
    from honua_sdk.geopandas import features_to_geodataframe

    values = features_to_geodataframe(_response([{"v": _UNSIGNED}, {"v": None}]))["v"].tolist()

    assert values == [_UNSIGNED, None]


def test_large_integers_beside_a_decimal_keep_every_digit() -> None:
    pytest.importorskip("geopandas")
    from honua_sdk.geopandas import features_to_geodataframe

    assert features_to_geodataframe(_response([{"v": _LARGE}, {"v": 0.5}]))["v"].tolist() == [_LARGE, 0.5]


def test_a_field_called_geometry_is_kept_beside_the_geometry() -> None:
    pytest.importorskip("geopandas")
    from honua_sdk.geopandas import features_to_geodataframe, ogc_features_to_geodataframe

    collection = {
        "features": [
            {"properties": {"geometry": "square"}, "geometry": {"type": "Point", "coordinates": [1.0, 2.0]}}
        ]
    }

    for frame in (features_to_geodataframe(_response([{"geometry": "square"}])), ogc_features_to_geodataframe(collection)):
        assert frame["geometry"].tolist() == ["square"]
        assert (frame.geometry.x[0], frame.geometry.y[0]) == (1.0, 2.0)


def test_a_response_without_rows_is_an_empty_frame() -> None:
    pytest.importorskip("geopandas")
    from honua_sdk.geopandas import features_to_geodataframe

    assert features_to_geodataframe({"features": []}).geometry.empty


@pytest.mark.parametrize(
    ("spec", "field_type", "nullable"),
    [
        ({"type": "string", "format": "date-time"}, FieldType.DATE, True),
        ({"type": "string", "format": "date"}, FieldType.DATE_ONLY, True),
        ({"type": "string", "format": "time"}, FieldType.TIME_ONLY, True),
        ({"type": "string", "format": "uuid"}, FieldType.GUID, True),
        ({"type": "string", "format": "uri"}, FieldType.STRING, True),
        ({"type": ["string", "null"], "format": "date-time"}, FieldType.DATE, True),
        ({"type": ["integer", "null"]}, FieldType.INTEGER, True),
        ({"type": ["integer"]}, FieldType.INTEGER, False),
        ({"anyOf": [{"type": "number"}, {"type": "null"}]}, FieldType.DOUBLE, True),
        ({"type": "number", "nullable": False}, FieldType.DOUBLE, False),
        ({"$ref": "https://geojson.org/schema/Polygon.json"}, FieldType.GEOMETRY, True),
        ({"format": "geometry-any"}, FieldType.GEOMETRY, True),
    ],
)
def test_an_ogc_schema_keeps_the_type_of_a_field(spec: dict[str, Any], field_type: FieldType, nullable: Any) -> None:
    schema = LayerSchema.from_metadata({"name": "roads", "fields": {"value": spec}})

    assert (schema.fields[0].type, schema.fields[0].nullable) == (field_type, nullable)


@pytest.mark.parametrize(
    ("geometry", "label"),
    [
        ({"$ref": "https://geojson.org/schema/Polygon.json"}, "Polygon"),
        ({"oneOf": [{"$ref": "https://geojson.org/schema/Point.json"}, {"type": "null"}]}, "Point"),
        ({"format": "geometry-multilinestring", "x-ogc-role": "primary-geometry"}, "Polyline"),
        ({"format": "geometry-any"}, None),
    ],
)
def test_the_schema_of_a_collection_has_its_geometry_type(geometry: dict[str, Any], label: str | None) -> None:
    queryables = {"type": "object", "properties": {"name": {"type": "string", "maxLength": 80}, "shape": geometry}}
    descriptor = {"id": "roads", "protocol": "ogc-features", "locator": {"collectionId": "roads"}}
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json=queryables))

    with HonuaClient("https://gis.example.test", transport=transport) as client:
        schema = client.source(descriptor).schema()

    assert schema.geometry_type == label
    assert schema.field("shape").type is FieldType.GEOMETRY
    assert schema.field("name").length == 80
