"""Decimals, dates and times that keep every digit and the offset over gRPC."""
from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

import pytest
from google.protobuf import json_format

from honua_sdk.grpc import ApplyEditsRequest, Feature, FieldType
from honua_sdk.grpc._edits import to_proto_edits
from honua_sdk.grpc._generated.geospatial.v1 import common_pb2
from honua_sdk.grpc._generated.geospatial.v1 import feature_service_pb2 as pb2
from honua_sdk.grpc._proto_adapter import _convert_attribute, from_proto_response
from honua_sdk.models import FieldType as SchemaFieldType
from honua_sdk.models import Query, SourceDescriptor, SourceLocator, normalize_field_type

_WIDEST = "79228162514264337593543950335"


@pytest.mark.parametrize(
    ("case", "text", "value"),
    [
        ("decimal_value", "12345678901234567.1234567891", Decimal("12345678901234567.1234567891")),
        ("decimal_value", _WIDEST, Decimal(_WIDEST)),
        ("timestamp_offset_value", "2024-02-29T23:59:59.1234567+05:30", "2024-02-29T23:59:59.1234567+05:30"),
        ("date_value", "1969-12-31", "1969-12-31"),
        ("time_value", "23:59:59.5", "23:59:59.5"),
    ],
)
def test_an_exact_value_is_read_with_every_digit(case: str, text: str, value: object) -> None:
    read = _convert_attribute(common_pb2.AttributeValue(**{case: text}))
    assert read == value and type(read) is type(value)


def test_every_kind_of_value_that_the_contract_has_is_read() -> None:
    texts = {"json_value": "{}", "decimal_value": "1"}
    unread = []
    for field in common_pb2.AttributeValue.DESCRIPTOR.fields:
        attribute = common_pb2.AttributeValue()
        setattr(attribute, field.name, texts.get(field.name, field.default_value))
        if _convert_attribute(attribute) is None:
            unread.append(field.name)
    assert unread == ["null_value"]


def test_the_schema_names_every_type_that_the_contract_has() -> None:
    response = pb2.QueryFeaturesResponse()
    for number in common_pb2.FieldType.values():
        response.fields.add(name=f"field_{number}", field_type=number)
    types = [field.field_type for field in from_proto_response(response).fields]
    assert [f"FIELD_TYPE_{kind.name}" for kind in types] == common_pb2.FieldType.keys()
    assert normalize_field_type(FieldType.DECIMAL.name) is SchemaFieldType.DECIMAL
    assert normalize_field_type(FieldType.TIMESTAMP_OFFSET.name) is SchemaFieldType.TIMESTAMP_OFFSET


@pytest.mark.parametrize("text", ["0.10", "-12345678901234567.1234567891", "1E+5"])
def test_a_decimal_is_written_as_the_same_number(text: str) -> None:
    edits = ApplyEditsRequest(updates=[Feature(id=1, attributes={"amount": Decimal(text)})])
    written = to_proto_edits(edits).updates[0].attributes["amount"]
    assert written.WhichOneof("value") == "decimal_value"
    assert Decimal(written.decimal_value) == Decimal(text) and "E" not in written.decimal_value


def test_a_decimal_that_is_not_a_number_is_not_written() -> None:
    with pytest.raises(ValueError, match="cannot write the decimal NaN"):
        to_proto_edits(ApplyEditsRequest(adds=[Feature(attributes={"amount": Decimal("NaN")})]))


def _page(amounts: list[str | None]) -> Any:
    from honua_sdk._source_grpc import _result_from_grpc_response

    fields = [{"name": "amount", "fieldType": "FIELD_TYPE_DECIMAL"}]
    values = [{"nullValue": "NULL_VALUE"} if amount is None else {"decimalValue": amount} for amount in amounts]
    features = [{"id": str(index), "attributes": {"amount": value}} for index, value in enumerate(values, 1)]
    message = json_format.ParseDict({"fields": fields, "features": features}, pb2.QueryFeaturesResponse())
    descriptor = SourceDescriptor(id="layer", protocol="grpc", locator=SourceLocator(service_id="parks", layer_id=0))
    return _result_from_grpc_response(from_proto_response(message), descriptor, Query())


def test_arrow_batches_keep_the_digits_and_the_type_of_a_decimal_column() -> None:
    pytest.importorskip("pyarrow")
    from honua_sdk._declared_arrow import DeclaredColumns

    columns = DeclaredColumns()
    tables = [columns.table(_page(amounts)) for amounts in (["0.1", _WIDEST], [None], ["-0.0000000000000000000000000001"])]
    assert len({table.schema.field("amount").type for table in tables}) == 1
    values = [value for table in tables for value in table["amount"].to_pylist()]
    assert values == [Decimal("0.1"), Decimal(_WIDEST), None, Decimal("-1E-28")]


def test_a_decimal_column_is_written_to_geojson_as_numbers() -> None:
    geopandas = pytest.importorskip("geopandas")
    from honua_sdk.geopandas import geodataframe_to_geojson

    amounts = [Decimal("0.5"), Decimal(_WIDEST), None]
    frame = geopandas.GeoDataFrame({"amount": amounts}, geometry=[None] * 3, crs="EPSG:4326")
    document = json.loads(json.dumps(geodataframe_to_geojson(frame)))
    assert [feature["properties"]["amount"] for feature in document["features"]] == [0.5, int(_WIDEST), None]
