"""Regression tests for Wave 4 (1.0 breaking SemVer cleanup)."""

from __future__ import annotations

import asyncio
from dataclasses import FrozenInstanceError
from typing import Any

import httpx
import pytest

import honua_sdk
from honua_sdk import (
    AsyncHonuaClient,
    Field,
    FieldType,
    HonuaCapabilityNotSupportedError,
    HonuaClient,
    LayerSchema,
    Query,
    async_connect,
    connect,
    normalize_field_type,
)
from honua_sdk import compat as sdk_compat
from honua_sdk import protocols as sdk_protocols
from honua_sdk.async_portal import AsyncHonuaPortalClient as DirectAsyncPortalClient
from honua_sdk.grpc import (
    ApplyEditsResponse,
    EditError,
    EditResult,
    Extent,
    Feature,
    FeaturePage,
    FieldDefinition,
    QueryFeaturesRequest,
    QueryFeaturesResponse,
    SpatialReference,
)
from honua_sdk.grpc import FieldType as GrpcFieldType
from honua_sdk.grpc._proto_adapter import to_proto_request
from honua_sdk.portal import HonuaPortalClient as DirectPortalClient


def test_field_type_normalizes_geoservices_grpc_and_json_schema_tokens() -> None:
    assert normalize_field_type("esriFieldTypeOID") is FieldType.OID
    assert normalize_field_type("esriFieldTypeString") is FieldType.STRING
    assert normalize_field_type("esriFieldTypeSmallInteger") is FieldType.SMALL_INTEGER
    assert normalize_field_type("esriFieldTypeBigInteger") is FieldType.BIG_INTEGER
    assert normalize_field_type("esriFieldTypeSingle") is FieldType.SINGLE
    assert normalize_field_type("esriFieldTypeDouble") is FieldType.DOUBLE
    assert normalize_field_type("esriFieldTypeDateOnly") is FieldType.DATE_ONLY
    assert normalize_field_type("esriFieldTypeTimeOnly") is FieldType.TIME_ONLY
    assert normalize_field_type("esriFieldTypeTimestampOffset") is FieldType.TIMESTAMP_OFFSET
    assert normalize_field_type("esriFieldTypeGlobalID") is FieldType.GLOBAL_ID
    assert normalize_field_type("esriFieldTypeGUID") is FieldType.GUID
    assert normalize_field_type("esriFieldTypeBlob") is FieldType.BLOB
    assert normalize_field_type("esriFieldTypeXML") is FieldType.XML
    assert normalize_field_type("DATE_TIME") is FieldType.DATE
    assert normalize_field_type("BINARY") is FieldType.BLOB
    assert normalize_field_type("UUID") is FieldType.GUID
    assert normalize_field_type("FLOAT") is FieldType.SINGLE
    assert normalize_field_type("boolean") is FieldType.BOOLEAN
    assert normalize_field_type("number") is FieldType.DOUBLE
    assert normalize_field_type("object") is FieldType.JSON
    assert normalize_field_type("customVendorType") is FieldType.UNKNOWN


def test_field_from_dict_sets_canonical_type_and_preserves_raw_type() -> None:
    schema = LayerSchema.from_metadata(
        {
            "name": "Parcels",
            "geometryType": "esriGeometryPolygon",
            "fields": [
                {"name": "OBJECTID", "type": "esriFieldTypeOID"},
                {"name": "NAME", "type": "esriFieldTypeString", "length": 128},
                {"name": "CUSTOM", "type": "esriFieldTypeVendorCustom"},
            ],
        }
    )
    assert schema.geometry_type == "Polygon"
    oid = schema.field("OBJECTID")
    name = schema.field("NAME")
    custom = schema.field("CUSTOM")
    assert oid is not None and oid.type is FieldType.OID and oid.raw_type == "esriFieldTypeOID"
    assert name is not None and name.type is FieldType.STRING and name.raw_type == "esriFieldTypeString"
    assert custom is not None and custom.type is FieldType.UNKNOWN and custom.raw_type == "esriFieldTypeVendorCustom"


def test_direct_field_construction_normalizes_wire_string() -> None:
    fld = Field(name="score", type="esriFieldTypeDouble")  # type: ignore[arg-type]
    assert fld.type is FieldType.DOUBLE
    assert fld.raw_type == "esriFieldTypeDouble"


def test_native_query_and_grpc_request_reject_removed_esri_kwargs() -> None:
    q = Query(fields=["name"], include_geometry=False, crs=4326, ids=[1, 2])
    assert q.fields == ["name"]
    assert q.include_geometry is False
    assert q.crs == 4326
    assert q.ids == (1, 2)

    for removed in ("out_fields", "return_geometry", "out_sr"):
        with pytest.raises(TypeError):
            Query(**{removed: None})  # type: ignore[arg-type]

    grpc_req = QueryFeaturesRequest(
        service_id="parcels",
        layer_id=0,
        fields=["name"],
        include_geometry=False,
        crs=SpatialReference(wkid=4326),
        ids=[10, 20],
        offset=5,
        limit=25,
    )
    proto = to_proto_request(grpc_req)
    assert list(proto.out_fields) == ["name"]
    assert proto.return_geometry is False
    assert proto.out_sr.wkid == 4326
    assert list(proto.object_ids) == [10, 20]
    assert proto.result_offset_long == 5
    assert proto.result_record_count_long == 25

    for removed in ("out_fields", "return_geometry", "out_sr", "object_ids", "result_offset", "result_record_count"):
        with pytest.raises(TypeError):
            QueryFeaturesRequest(**{removed: None})  # type: ignore[arg-type]

    with HonuaClient("https://gis.example.com", transport=httpx.MockTransport(lambda _: httpx.Response(200))) as client:
        src = client.layer("parcels", 0)
        for removed in ("out_fields", "return_geometry", "out_sr", "filter"):
            with pytest.raises(TypeError):
                src.query(**{removed: None})  # type: ignore[arg-type]


def test_layer_defaults_to_grpc_when_connect_discovers_grpc() -> None:
    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/capabilities":
            return httpx.Response(
                200,
                json={"protocols": ["geoservices", "grpc"], "grpcTarget": "gis.example.com:8081"},
            )
        return httpx.Response(404)

    with connect("https://gis.example.com", transport=httpx.MockTransport(_handler)) as client:
        default_src = client.layer("parcels", 0)
        assert default_src.protocol_id == "grpc"
        assert default_src.descriptor.raw.get("grpc_target") == "gis.example.com:8081"

        explicit_src = client.layer("parcels", 0, protocol="geoservices-feature-service")
        assert explicit_src.protocol_id == "geoservices-feature-service"


def test_layer_falls_back_to_feature_service_when_unprobed_or_no_grpc() -> None:
    def _rest_only(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/capabilities":
            return httpx.Response(200, json={"protocols": ["geoservices"]})
        return httpx.Response(404)

    with HonuaClient("https://gis.example.com", transport=httpx.MockTransport(lambda _: httpx.Response(200))) as unprobed:
        assert unprobed.layer("parcels", 0).protocol_id == "geoservices-feature-service"

    with connect("https://gis.example.com", transport=httpx.MockTransport(_rest_only)) as rest_client:
        assert rest_client.layer("parcels", 0).protocol_id == "geoservices-feature-service"


def test_async_layer_defaults_to_grpc_when_async_connect_discovers_grpc() -> None:
    async def _run() -> None:
        def _handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/api/v1/capabilities":
                return httpx.Response(200, json={"protocols": ["grpc"], "grpcTarget": "gis.example.com:8081"})
            return httpx.Response(404)

        async with async_connect("https://gis.example.com", transport=httpx.MockTransport(_handler)) as client:
            src = client.layer("parcels", 1)
            assert src.protocol_id == "grpc"
            assert src.descriptor.raw.get("grpc_target") == "gis.example.com:8081"
            assert client.layer("parcels", 1, protocol="geoservices-feature-service").protocol_id == (
                "geoservices-feature-service"
            )

        async with AsyncHonuaClient(
            "https://gis.example.com", transport=httpx.MockTransport(lambda _: httpx.Response(200))
        ) as unprobed:
            assert unprobed.layer("parcels", 1).protocol_id == "geoservices-feature-service"

    asyncio.run(_run())


def test_portal_client_moved_from_root_to_compat_and_protocols() -> None:
    assert "HonuaPortalClient" not in honua_sdk.__all__
    assert "AsyncHonuaPortalClient" not in honua_sdk.__all__
    assert not hasattr(honua_sdk, "HonuaPortalClient")
    assert not hasattr(honua_sdk, "AsyncHonuaPortalClient")

    assert sdk_compat.HonuaPortalClient is DirectPortalClient
    assert sdk_compat.AsyncHonuaPortalClient is DirectAsyncPortalClient
    assert sdk_protocols.HonuaPortalClient is DirectPortalClient
    assert sdk_protocols.AsyncHonuaPortalClient is DirectAsyncPortalClient


def test_grpc_response_and_value_dataclasses_are_frozen() -> None:
    instances: list[tuple[Any, str, Any]] = [
        (SpatialReference(wkid=4326), "wkid", 3857),
        (Extent(xmin=0.0, ymin=0.0, xmax=1.0, ymax=1.0), "xmin", 2.0),
        (FieldDefinition(name="id", field_type=GrpcFieldType.INTEGER), "name", "other"),
        (Feature(id=1, attributes={"a": 1}), "id", 2),
        (QueryFeaturesResponse(object_id_field_name="OBJECTID"), "count", 5),
        (FeaturePage(is_last_page=True), "is_last_page", False),
        (EditError(code=400, message="bad"), "code", 500),
        (EditResult(object_id=1, success=True), "success", False),
        (ApplyEditsResponse(), "error", EditError(code=500)),
    ]
    for obj, attr, value in instances:
        with pytest.raises(FrozenInstanceError):
            setattr(obj, attr, value)


def test_ids_filter_fails_closed_on_unsupported_protocols() -> None:
    called = False

    def _handler(_request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(200, json={"type": "FeatureCollection", "features": []})

    with HonuaClient("https://gis.example.com", transport=httpx.MockTransport(_handler)) as client:
        for proto in ("ogc-features", "stac"):
            with pytest.raises(HonuaCapabilityNotSupportedError, match="ids filtering"):
                client.collection("parcels", protocol=proto).query(ids=[1, 2])
    assert called is False


def test_honua_gp_search_cursor_works_with_real_source_1_0_kwargs() -> None:
    import honua_gp

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/query"):
            assert request.url.params.get("outFields") == "OBJECTID,NAME"
            assert request.url.params.get("returnGeometry") == "false"
            assert request.url.params.get("outSR") == "4326"
            return httpx.Response(
                200,
                json={"features": [{"attributes": {"OBJECTID": 1, "NAME": "A"}}], "exceededTransferLimit": False},
            )
        return httpx.Response(200, json={"id": 0, "name": "parcels", "objectIdField": "OBJECTID", "fields": []})

    with HonuaClient("https://gis.example.com", transport=httpx.MockTransport(_handler)) as client:
        honua_gp.configure(client=client)
        try:
            with honua_gp.da.SearchCursor(
                "honua://services/parcels/0", ["OBJECTID", "NAME"], spatial_reference=4326
            ) as cursor:
                assert list(cursor) == [(1, "A")]
        finally:
            honua_gp.reset()
