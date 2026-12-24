from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from examples.geoprocessing_job_lifecycle import run_job
from honua_sdk import HonuaClient
from honua_sdk.errors import HonuaError


def test_focused_example_submits_polls_and_fetches_results() -> None:
    inputs = {"wkb": {"type": "Point", "coordinates": [-157.8583, 21.3069]}, "srid": 4326, "distance": 100}
    requests: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append((request.method, request.url.path))
        if request.method == "POST":
            assert json.loads(request.content) == {
                "inputs": inputs,
                "response": "document",
            }
            return httpx.Response(
                201,
                headers={"Location": "http://example.test/ogc/processes/jobs/job-1"},
                json={
                    "jobID": "job-1",
                    "processID": "geometry.buffer",
                    "status": "accepted",
                },
            )
        if request.url.path == "/ogc/processes/jobs/job-1":
            return httpx.Response(
                200,
                json={
                    "jobID": "job-1",
                    "processID": "geometry.buffer",
                    "status": "successful",
                },
            )
        if request.url.path == "/ogc/processes/jobs/job-1/results":
            return httpx.Response(
                200,
                json={"outputFeatureLayer": {"value": {"type": "FeatureCollection", "features": []}}},
            )
        raise AssertionError(f"unexpected request: {request.method} {request.url.path}")

    result = run_job(
        "http://example.test",
        "geometry.buffer",
        inputs,
        poll_interval=0.0,
        deadline_seconds=1.0,
        transport=httpx.MockTransport(handler),
    )

    assert result["outputFeatureLayer"]["value"]["type"] == "FeatureCollection"
    assert requests == [
        ("POST", "/ogc/processes/processes/geometry.buffer/execution"),
        ("GET", "/ogc/processes/jobs/job-1"),
        ("GET", "/ogc/processes/jobs/job-1/results"),
    ]


@pytest.mark.parametrize(
    "frame_case",
    [
        ({"schemaVersion": "honua.feature-crs/v1", "state": "known", "srid": 3857}, 3857),
        ({"schemaVersion": "honua.feature-crs/v1", "state": "unknown"}, None),
        ({"schemaVersion": "honua.feature-crs/v1", "state": "mixed"}, None),
        ({"schemaVersion": "honua.feature-crs/v1", "state": "known", "srid": True}, None),
        ({"schemaVersion": "honua.feature-crs/v1", "state": "known", "srid": 2147483647}, None),
        ({"wkid": 102100}, 3857),
        ({"wkid": 102100.0}, 3857),
        ({"latestWkid": 2147483647, "wkid": 3857}, 3857),
        ({"wkid": 2147483647}, None),
        ({"wkid": "0002147483647"}, None),
        ({"wkid": " +102100 "}, 3857),
        ({}, 4326),
        ({"wkid": []}, 4326),
        ({"wkt": "invalid WKT"}, None),
        (None, 4326),
    ],
)
@pytest.mark.parametrize("shape", ["FeatureCollection", "Feature"])
def test_completed_feature_artifact_retains_coordinate_frame(
    frame_case: tuple[dict[str, object] | None, int | None], shape: str, tmp_path: Path
) -> None:
    pytest.importorskip("geopandas")
    reference, epsg = frame_case
    feature = {
        "type": "Feature",
        "honua:spatialReference": reference,
        "id": 5,
        "properties": {"note": None, "label": ""},
        "geometry": {
            "type": "Polygon",
            "coordinates": [[[11000, 12500], [11020, 12500], [11000, 12520], [11000, 12500]]],
        },
    }
    payload = {
        "type": "FeatureCollection",
        "honua:spatialReference": reference,
        "features": [feature],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        if request.url.path == "/ogc/processes/jobs/completed":
            return httpx.Response(200, json={"jobID": "completed", "status": "successful"})
        assert request.url.path == "/ogc/processes/jobs/completed/results"
        return httpx.Response(200, json={"derived": {"kind": "FeatureLayer", "value": payload if shape == "FeatureCollection" else feature}})

    with HonuaClient("https://example.test", transport=httpx.MockTransport(handler)) as client:
        gp = client.geoprocessing()
        job = gp.wait_for_job("completed")
        assert job.status == "successful"
        results = gp.results(job.job_id)
        frame = gp.consume_result(results)
        path = tmp_path / "derived.geojson"
        path.write_text(json.dumps(gp.result_feature_collection({"derived": results["derived"]})))

    assert (frame.crs.to_epsg() if frame.crs is not None else None) == epsg
    assert frame.total_bounds.tolist() == [11000, 12500, 11020, 12520]
    assert frame.geometry.iloc[0].area == 200
    assert frame.loc[0, ["id", "note", "label"]].tolist() == [5, None, ""]
    assert json.loads(path.read_text()) == payload



@pytest.mark.parametrize("primary", ["single-feature", "malformed", "linked"])
@pytest.mark.parametrize("encoding", ["object", "json"])
def test_feature_collection_output_takes_precedence(primary: str, encoding: str) -> None:
    collection = {"type": "FeatureCollection", "features": [{"type": "Feature", "geometry": None}]}
    value = json.dumps(collection) if encoding == "json" else collection
    candidates = {
        "single-feature": {"value": '{"type":"Feature","geometry":null}'},
        "malformed": {"value": "{unfinished"},
        "linked": {"href": "https://example.test/diagnostic.geojson"},
    }
    outputs = {
        "diagnostic": {"kind": "FeatureLayer", **candidates[primary]},
        "rows": {"value": value},
    }
    linked_collection = {"type": "FeatureCollection", "features": []}

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/diagnostic.geojson"
        return httpx.Response(200, json=linked_collection)

    expected = linked_collection if primary == "linked" and encoding == "json" else collection
    with HonuaClient("https://example.test", transport=httpx.MockTransport(handler)) as client:
        gp = client.geoprocessing()
        if primary == "malformed":
            with pytest.raises(HonuaError, match="not valid JSON"):
                gp.result_feature_collection(outputs)
        else:
            assert gp.result_feature_collection(outputs) == expected


def test_named_feature_output_decodes_without_kind() -> None:
    feature = {"type": "Feature", "geometry": None}
    outputs = {"summary": {"value": {"count": 7}}, "derived": {"value": json.dumps(feature)}}
    with HonuaClient("https://example.test") as client:
        gp = client.geoprocessing()
        assert gp.consume_result(outputs) == {"count": 7}
        assert gp.result_feature_collection(outputs)["features"] == [feature]



def test_untyped_encoded_collection_retains_json_result() -> None:
    collection = {"type": "FeatureCollection", "features": []}
    outputs = {"rows": {"value": json.dumps(collection)}, "summary": {"value": {"count": 0}}}
    with HonuaClient("https://example.test") as client:
        gp = client.geoprocessing()
        assert gp.consume_result(outputs) == collection
        assert gp.result_feature_collection({"rows": outputs["rows"]}) == collection


def test_malformed_untyped_primary_prevents_secondary_encoded_output() -> None:
    collection = {"type": "FeatureCollection", "features": []}
    outputs = {"summary": {"value": "{unfinished"}, "derived": {"value": json.dumps(collection)}}
    with HonuaClient("https://example.test") as client:
        with pytest.raises(HonuaError, match="not valid JSON"):
            client.geoprocessing().result_feature_collection(outputs)


def test_linked_primary_output_precedes_secondary_single_feature() -> None:
    collection = {"type": "FeatureCollection", "features": []}
    outputs = {
        "rows": {"kind": "FeatureLayer", "href": "https://example.test/rows.geojson", "value": "{unfinished"},
        "diagnostic": {"kind": "FeatureLayer", "value": {"type": "Feature", "geometry": None}},
    }

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/rows.geojson"
        return httpx.Response(200, json=collection)

    pytest.importorskip("geopandas")
    with HonuaClient("https://example.test", transport=httpx.MockTransport(handler)) as client:
        gp = client.geoprocessing()
        assert gp.result_feature_collection(outputs) == collection
        assert gp.consume_result(outputs).empty



def test_non_epsg_process_artifact_uses_its_authority() -> None:
    pytest.importorskip("geopandas")
    feature = {
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [100, 200]},
        "honua:spatialReference": {"schemaVersion": "honua.feature-crs/v1", "state": "known", "srid": 54009},
    }
    with HonuaClient("https://example.test") as client:
        frame = client.geoprocessing().consume_result({"derived": {"kind": "FeatureLayer", "value": feature}})
    assert frame.crs.to_authority() == ("ESRI", "54009")


def test_legacy_artifact_uses_wkt_after_unresolvable_wkids() -> None:
    pytest.importorskip("geopandas")
    from pyproj import CRS

    collection = {
        "type": "FeatureCollection",
        "features": [],
        "honua:spatialReference": {"latestWkid": 2147483647, "wkid": 2147483646, "wkt": CRS.from_epsg(3857).to_wkt()},
    }
    with HonuaClient("https://example.test") as client:
        frame = client.geoprocessing().consume_result({"derived": {"kind": "FeatureLayer", "value": collection}})
    assert frame.crs is not None
    assert frame.crs.to_epsg() == 3857



def test_primary_link_precedes_single_feature_on_same_output() -> None:
    feature = {"type": "Feature", "id": 1, "geometry": None}
    collection = {"type": "FeatureCollection", "features": [{"type": "Feature", "id": 2, "geometry": None}]}
    outputs = {
        "derived": {"kind": "FeatureLayer", "value": feature, "href": "https://example.test/selected.geojson"},
    }

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/selected.geojson"
        return httpx.Response(200, json=collection)

    with HonuaClient("https://example.test", transport=httpx.MockTransport(handler)) as client:
        assert client.geoprocessing().result_feature_collection(outputs) == collection


@pytest.mark.parametrize(
    "frame_case",
    [
        ("EPSG:3857", {"schemaVersion": "honua.feature-crs/v1", "state": "unknown"}, 3857),
        ({}, {"wkid": 3857}, 4326),
    ],
)
def test_explicit_geojson_crs_precedes_artifact_frame(frame_case: tuple[object, dict[str, object], int]) -> None:
    pytest.importorskip("geopandas")
    crs, reference, epsg = frame_case
    collection = {
        "type": "FeatureCollection",
        "features": [],
        "crs": crs,
        "honua:spatialReference": reference,
    }
    with HonuaClient("https://example.test") as client:
        frame = client.geoprocessing().consume_result({"derived": {"kind": "FeatureLayer", "value": collection}})
    assert frame.crs.to_epsg() == epsg



def test_malformed_primary_does_not_become_successful_sink_receipt() -> None:
    outputs = {
        "processId": "sink.honua-layer",
        "committed": True,
        "derived": {"kind": "FeatureLayer", "value": "{unfinished"},
    }
    with HonuaClient("https://example.test") as client:
        with pytest.raises(HonuaError, match="not valid JSON"):
            client.geoprocessing().consume_result(outputs)


def test_explicit_feature_selector_finds_nested_typed_output() -> None:
    collection = {"type": "FeatureCollection", "features": []}
    outputs = {
        "summary": {"kind": "Scalar", "value": {"count": 0}},
        "derived": {"value": {"kind": "FeatureLayer", "value": json.dumps(collection)}},
    }
    with HonuaClient("https://example.test") as client:
        gp = client.geoprocessing()
        assert gp.consume_result(outputs) == {"count": 0}
        assert gp.result_feature_collection(outputs) == collection


@pytest.mark.parametrize("encoding", ["object", "json"])
def test_nested_typed_collection_precedes_primary_single_feature(encoding: str) -> None:
    collection = {"type": "FeatureCollection", "features": []}
    value = json.dumps(collection) if encoding == "json" else collection
    outputs = {
        "primary": {"kind": "FeatureLayer", "value": {"type": "Feature", "geometry": None}},
        "derived": {"value": {"kind": "FeatureLayer", "value": value}},
    }
    with HonuaClient("https://example.test") as client:
        assert client.geoprocessing().result_feature_collection(outputs) == collection



@pytest.mark.parametrize("encoding", ["object", "json"])
def test_nested_primary_collection_precedes_later_direct_collection(encoding: str) -> None:
    primary = {"type": "FeatureCollection", "features": [{"type": "Feature", "id": 1, "geometry": None}]}
    later = {"type": "FeatureCollection", "features": [{"type": "Feature", "id": 2, "geometry": None}]}
    value = json.dumps(primary) if encoding == "json" else primary
    outputs = {
        "primary": {"value": {"kind": "FeatureLayer", "value": value}},
        "later": {"kind": "FeatureLayer", "value": later},
    }
    with HonuaClient("https://example.test") as client:
        assert client.geoprocessing().result_feature_collection(outputs) == primary


@pytest.mark.parametrize("encoding", ["object", "json"])
def test_invalid_declared_primary_geojson_cannot_select_alternative(encoding: str) -> None:
    collection = {"type": "FeatureCollection", "features": []}
    outputs = {
        "primary": {"kind": "FeatureLayer", "mediaType": "application/geo+json", "value": "invalid"},
        "secondary": {"value": json.dumps(collection) if encoding == "json" else collection},
    }
    with HonuaClient("https://example.test") as client:
        with pytest.raises(HonuaError, match="not valid JSON"):
            client.geoprocessing().result_feature_collection(outputs)



def test_untyped_diagnostic_text_preserves_legacy_collection_routing() -> None:
    pytest.importorskip("geopandas")
    outputs = {
        "diagnostic": {"kind": None, "mediaType": "application/json", "value": "pending"},
        "rows": {"value": {"type": "FeatureCollection", "features": []}},
    }
    with HonuaClient("https://example.test") as client:
        assert client.geoprocessing().consume_result(outputs).empty
