"""Unit tests for typed geoprocessing input, selection, CRS, artifact, and destination handles."""

from __future__ import annotations

import base64
import json
from collections.abc import Mapping
from typing import Any

import pytest

from honua_sdk import HonuaClient
from honua_sdk.errors import HonuaError
from honua_sdk.geoprocessing import (
    ArtifactReference,
    CommittedSinkReceipt,
    CrsReference,
    LayerDestination,
    LayerReference,
    LayerSelection,
    encode_geojson_data_uri,
    StorageLayerId,
)


def _decode_data_uri_json(uri: str) -> Any:
    prefix = ";base64,"
    assert prefix in uri
    return json.loads(base64.b64decode(uri.split(prefix, 1)[1]).decode("utf-8"))


def _encode_sink_receipt_uri(payload: Mapping[str, Any]) -> str:
    encoded = base64.b64encode(json.dumps(payload).encode("utf-8")).decode("ascii")
    return f"data:application/json;base64,{encoded}"


def test_crs_reference_epsg_and_code_validation() -> None:
    metric = CrsReference.from_epsg(3857)
    assert metric.srid == 3857
    assert metric.code == "EPSG:3857"
    assert metric.to_srid_str() == "3857"
    assert CrsReference(srid=3857).code == "EPSG:3857"

    parsed = CrsReference.from_code("epsg:26910")
    assert parsed.srid == 26910
    assert parsed.code == "EPSG:26910"

    crs84 = CrsReference.from_code("OGC:CRS84")
    assert crs84.srid is None
    assert crs84.code == "OGC:CRS84"
    with pytest.raises(ValueError, match="integer SRID"):
        crs84.to_srid_str()

    with pytest.raises(ValueError, match="requires either"):
        CrsReference()
    with pytest.raises(ValueError, match="positive integer SRID"):
        CrsReference.from_epsg(0)
    with pytest.raises(ValueError, match="conflicts"):
        CrsReference(srid=4326, authority_code="EPSG:3857")
    with pytest.raises(ValueError, match="must not be blank"):
        CrsReference.from_code("   ")
    with pytest.raises(ValueError, match="must not be blank"):
        CrsReference(srid=3857, authority_code="   ")


def test_layer_selection_to_inputs_and_validation() -> None:
    sel = LayerSelection(
        where="status = 'active'",
        object_ids=[1, 2, 3],
        geometry={"xmin": 0, "ymin": 0, "xmax": 100, "ymax": 100},
        geometry_type="esriGeometryEnvelope",
        in_sr=CrsReference.from_epsg(3857),
        spatial_rel="esriSpatialRelIntersects",
        time="2026-01-01T00:00:00Z/2026-12-31T23:59:59Z",
        time_relation="esriTimeRelationOverlaps",
    )
    inputs = sel.to_inputs()
    assert inputs["where"] == "status = 'active'"
    assert inputs["objectIds"] == "1,2,3"
    assert json.loads(inputs["geometry"]) == {"xmin": 0, "ymin": 0, "xmax": 100, "ymax": 100}
    assert inputs["geometryType"] == "esriGeometryEnvelope"
    assert inputs["inSR"] == "3857"
    assert inputs["spatialRel"] == "esriSpatialRelIntersects"
    assert inputs["time"] == "2026-01-01T00:00:00Z/2026-12-31T23:59:59Z"
    assert inputs["timeRelation"] == "esriTimeRelationOverlaps"

    bbox_sel = LayerSelection(bbox=[0, 0, 1000, 1000], in_sr=3857, spatial_rel="esriSpatialRelContains")
    assert bbox_sel.to_inputs() == {
        "geometry": "0,0,1000,1000",
        "geometryType": "esriGeometryEnvelope",
        "inSR": "3857",
        "spatialRel": "esriSpatialRelContains",
    }
    assert LayerSelection(bbox="0,0,10,10", object_ids="10, 20").to_inputs() == {
        "objectIds": "10,20",
        "geometry": "0,0,10,10",
        "geometryType": "esriGeometryEnvelope",
        "inSR": "4326",
    }


def test_layer_selection_validation_errors() -> None:
    with pytest.raises(ValueError, match="in_sr and spatial_rel apply only with"):
        LayerSelection(where="1=1", in_sr=3857)
    with pytest.raises(ValueError, match="geometry_type applies only with"):
        LayerSelection(bbox=[0, 0, 1, 1], geometry_type="esriGeometryPolygon")
    with pytest.raises(ValueError, match="time_relation applies only with"):
        LayerSelection(time_relation="esriTimeRelationOverlaps")
    with pytest.raises(ValueError, match="not both"):
        LayerSelection(bbox=[0, 0, 1, 1], geometry="{}")
    with pytest.raises(ValueError, match="integers"):
        LayerSelection(object_ids=[True])  # type: ignore[list-item]
    with pytest.raises(ValueError, match="at least one integer"):
        LayerSelection(object_ids="  ")
    with pytest.raises(ValueError, match="not an integer"):
        LayerSelection(object_ids="1,abc")
    with pytest.raises(ValueError, match="at least one integer"):
        LayerSelection(object_ids=[])
    with pytest.raises(ValueError, match="4 values.*6 values"):
        LayerSelection(bbox=[0.0, 1.0])
    with pytest.raises(ValueError, match="finite"):
        LayerSelection(bbox=[0.0, 0.0, float("nan"), 1.0])
    with pytest.raises(ValueError, match="must not be empty"):
        LayerSelection(bbox="   ")


def test_layer_reference_catalog_artifact_and_result_handles() -> None:
    catalog_ref = LayerReference.from_catalog_layer(
        StorageLayerId(7),
        selection=LayerSelection(where="active = 1", object_ids=[1, 2]),
    )
    assert catalog_ref.to_inputs() == {
        "layerId": "7",
        "where": "active = 1",
        "objectIds": "1,2",
    }

    with pytest.raises(ValueError, match=r"Run it as gp\.chain"):
        LayerReference.from_catalog_layer(StorageLayerId(7), output_crs=CrsReference.from_epsg(3857)).to_inputs()

    geojson_with_crs = LayerReference.from_geojson(
        {"type": "FeatureCollection", "features": []},
        crs=CrsReference.from_epsg(3857),
    )
    assert _decode_data_uri_json(geojson_with_crs.to_inputs()["input"]) == {
        "type": "FeatureCollection",
        "features": [],
        "honua:spatialReference": {"schemaVersion": "honua.feature-crs/v1", "state": "known", "srid": 3857},
    }

    stream_uri = "honua-feature-stream:v1;ndjson;path=/var/lib/honua/s1.ndjson;count=500;bytes=2048000"
    stream_ref = LayerReference.from_result(
        {"outputFeatureLayer": {"id": "a1", "kind": "FeatureLayer", "href": stream_uri}}
    )
    assert stream_ref.artifact_ref is not None
    assert stream_ref.artifact_ref.is_feature_stream is True
    assert stream_ref.to_inputs() == {"input": stream_uri}
    stream_with_crs = LayerReference.from_artifact(stream_uri, crs=CrsReference.from_epsg(3857))
    with pytest.raises(ValueError, match="leave crs out"):
        stream_with_crs.to_inputs()
    assert stream_with_crs.to_managed_inputs(process_id="analytics.buffer-aggregate-managed") == {
        "input": stream_uri,
        "sourceCrs": "EPSG:3857",
    }

    inline_results = {"outputFeatureLayer": {"value": {"type": "FeatureCollection", "features": []}}}
    inline_ref = LayerReference.from_result(inline_results, output_id="outputFeatureLayer")
    assert inline_ref.artifact_ref is not None
    assert inline_ref.artifact_ref.is_data_uri is True
    assert _decode_data_uri_json(inline_ref.to_inputs()["input"]) == {
        "type": "FeatureCollection",
        "features": [],
    }


def test_layer_reference_and_artifact_validation_errors() -> None:
    with pytest.raises(ValueError, match="FeatureCollection"):
        encode_geojson_data_uri({"type": "Point"})
    with pytest.raises(ValueError, match="non-negative integer"):
        LayerReference.from_catalog_layer(StorageLayerId(-1))
    with pytest.raises(ValueError, match="non-empty"):
        LayerReference.from_artifact("data:application/geo+json;base64,e30=", input_key="  ")
    with pytest.raises(TypeError, match="storage ID"):
        LayerReference(kind="catalogLayer")
    with pytest.raises(ValueError, match="ArtifactReference"):
        LayerReference(kind="artifactRef").to_inputs()
    with pytest.raises(ValueError, match="non-empty uri"):
        ArtifactReference(uri="  ")

    bare_fc = {"type": "FeatureCollection", "features": []}
    assert ArtifactReference.from_results(bare_fc).is_data_uri is True
    assert ArtifactReference.from_results({"out": {"value": "data:application/geo+json;base64,e30="}}).is_data_uri
    assert ArtifactReference.from_results({"out": {"value": {"href": "https://a.test/x"}}}).uri == "https://a.test/x"
    with pytest.raises(HonuaError, match="was not found"):
        ArtifactReference.from_results({"out": bare_fc}, output_id="missing")
    with pytest.raises(HonuaError, match="no usable output"):
        ArtifactReference.from_results({})
    with pytest.raises(HonuaError, match="neither an href nor an encodable"):
        ArtifactReference.from_results({"out": {"value": 42}})


def test_layer_destination_inputs_and_validation() -> None:
    dest = LayerDestination(
        layer="buffered_zones",
        target_srid=3857,
        load_mode="upsert",
        key_fields=("zone_id", "batch_tag"),
        schema="analytics",
        geometry_column="wkb_geom",
        batch_id="batch-42",
    )
    assert dest.to_inputs() == {
        "layer": "buffered_zones",
        "targetSrid": "3857",
        "loadMode": "upsert",
        "schema": "analytics",
        "geometryColumn": "wkb_geom",
        "keyFields": "zone_id,batch_tag",
        "batchId": "batch-42",
    }

    with pytest.raises(ValueError, match="layer must match"):
        LayerDestination(layer="bad-layer;drop", target_srid=3857)
    with pytest.raises(ValueError, match="positive integer SRID"):
        LayerDestination(layer="ok_layer", target_srid=0)
    with pytest.raises(ValueError, match="upsert"):
        LayerDestination(layer="ok_layer", target_srid=3857, load_mode="upsert")
    with pytest.raises(ValueError, match="load_mode"):
        LayerDestination(layer="ok", target_srid=3857, load_mode="merge")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="key_fields"):
        LayerDestination(layer="ok", target_srid=3857, load_mode="upsert", key_fields=("  ",))


def test_committed_sink_receipt_parsing_and_consume_result() -> None:
    with pytest.raises(HonuaError, match="committed sink receipt"):
        CommittedSinkReceipt.from_payload({"processId": "sink.honua-layer"})

    receipt_doc = {
        "output": {
            "id": "sink-1",
            "kind": "FeatureLayer",
            "type": "application/json",
            "href": _encode_sink_receipt_uri(
                {
                    "processId": "sink.honua-layer",
                    "schema": "analytics",
                    "layer": "buffered_zones",
                    "loadMode": "Replace",
                    "batchId": "op-99",
                    "committed": True,
                    "featuresWritten": 2,
                    "featuresRejected": 0,
                }
            ),
        }
    }
    with HonuaClient("http://example.test") as client:
        consumed = client.geoprocessing().consume_result(receipt_doc)
        parsed = client.geoprocessing().result_committed_sink(receipt_doc)

    assert isinstance(consumed, CommittedSinkReceipt)
    assert consumed == parsed
    assert parsed.committed is True
    assert parsed.features_written == 2
    assert parsed.layer == "buffered_zones"
