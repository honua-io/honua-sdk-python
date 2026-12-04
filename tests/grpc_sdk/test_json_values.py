"""JSON field values read and written through the geospatial-grpc 1.7.0 json_value case."""
from __future__ import annotations

import json

from google.protobuf import json_format

from honua_sdk.grpc import ApplyEditsRequest, Feature
from honua_sdk.grpc._edits import to_proto_edits
from honua_sdk.grpc._generated.geospatial.v1 import feature_service_pb2 as pb2
from honua_sdk.grpc._proto_adapter import from_proto_response

# The geospatial-grpc 1.7.0 conformance fixture feature_json_values_query_response.json.
CONTRACT_JSON_VALUES = ['{"a":1,"b":[true,null]}', "[]", '"[]"', "1.10", "false", "null"]
FIXTURE = {
    "objectIdFieldName": "id",
    "fields": [{"name": "doc", "fieldType": "FIELD_TYPE_JSON", "nullable": True}],
    "features": [
        *({"id": str(index + 1), "attributes": {"doc": {"jsonValue": text}}} for index, text in enumerate(CONTRACT_JSON_VALUES)),
        {"id": "7", "attributes": {"doc": {"nullValue": "NULL_VALUE"}}},
    ],
}


def read_fixture() -> list[object]:
    response = json_format.ParseDict(FIXTURE, pb2.QueryFeaturesResponse())
    return [feature.attributes["doc"] for feature in from_proto_response(response).features]


def test_contract_json_values_read_as_parsed_values() -> None:
    assert read_fixture() == [{"a": 1, "b": [True, None]}, [], "[]", 1.1, False, None, None]


def test_contract_objects_and_arrays_written_back_as_the_same_json_values() -> None:
    containers = [value for value in read_fixture() if isinstance(value, (dict, list))]

    wire = to_proto_edits(ApplyEditsRequest(
        service_id="fixture",
        layer_id=0,
        updates=[Feature(id=index + 1, attributes={"doc": value}) for index, value in enumerate(containers)],
    ))

    written = [feature.attributes["doc"] for feature in wire.updates]
    assert [value.WhichOneof("value") for value in written] == ["json_value", "json_value"]
    assert [value.json_value for value in written] == CONTRACT_JSON_VALUES[:2]
    assert [json.loads(value.json_value) for value in written] == containers
