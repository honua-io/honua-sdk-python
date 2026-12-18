"""Write and job cases: OGC API Features CRUD, OData CRUD, WFS-T, OGC API Processes jobs, gRPC edits.

Every write creates its own marker-tagged scratch feature on the seeded test layer and deletes it,
so reruns and other cases never see leftovers.
"""
from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
import re
from typing import TYPE_CHECKING, Any
import uuid

from scripts._conformance_cases_ows import wfs_test_type
from scripts._conformance_surfaces import build_cases, SurfaceCase, items, mapping, require

if TYPE_CHECKING:
    from honua_sdk import HonuaClient
    from scripts._conformance import ConformanceTarget, FixtureBundle

_COLLECTION = "0"
_SCRATCH_POINT = [-122.45, 37.75]
_PROCESS_ID = "honua-geoprocessing"
_BUFFER_PLAN = {"inputs": {"plan": {"planId": "sdk-certification", "steps": [{
    "stepId": "s1", "kind": "geoprocess", "processId": "geometry.buffer",
    "inputs": {"wkb": "AQEAAAAAAAAAAAAAAAAAAAAAAAAA", "srid": "4326", "distance": "100"},
}]}}}
_WFS_NAMESPACES = ('xmlns:wfs="http://www.opengis.net/wfs/2.0" xmlns:fes="http://www.opengis.net/fes/2.0" '
                   'xmlns:gml="http://www.opengis.net/gml/3.2" xmlns:honua="http://honua.io/wfs"')
_HTTP_NOT_FOUND = 404
_HTTP_CONFLICT = 409
_COMPLETE_PROGRESS = 100
_DISMISS_POLL_ATTEMPTS = 20
_DISMISS_POLL_INTERVAL_SECONDS = 0.25


def _marker() -> str:
    return f"sdk-certification-{uuid.uuid4().hex}"


def _scratch_feature(marker: str) -> dict[str, Any]:
    return {"type": "Feature", "geometry": {"type": "Point", "coordinates": list(_SCRATCH_POINT)},
            "properties": {"name": marker, "status": "active"}}


@contextmanager
def _ogc_item(client: HonuaClient) -> Iterator[tuple[Any, str]]:
    marker = _marker()
    created = mapping(client.ogc_features().create_item(_COLLECTION, _scratch_feature(marker)), "create not an object")
    require(created.get("id") is not None, "create_item returned no feature id")
    try:
        yield created["id"], marker
    finally:
        client.ogc_features().delete_item(_COLLECTION, created["id"])


def _properties(client: HonuaClient, feature_id: Any) -> Mapping[str, Any]:
    feature = mapping(client.ogc_features().item(_COLLECTION, feature_id), "item is not an object")
    return mapping(feature.get("properties"), "item has no properties")


def _ogc_create(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    with _ogc_item(client) as (feature_id, marker):
        require(_properties(client, feature_id).get("name") == marker, "created item does not read back")
        return {"feature_id": feature_id}


def _ogc_replace(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    with _ogc_item(client) as (feature_id, marker):
        replacement = _scratch_feature(marker + "-replaced")
        client.ogc_features().replace_item(_COLLECTION, feature_id, replacement)
        require(_properties(client, feature_id).get("name") == marker + "-replaced", "replace did not persist")
        return {"feature_id": feature_id}


def _ogc_patch(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    with _ogc_item(client) as (feature_id, marker):
        client.ogc_features().patch_item(_COLLECTION, feature_id, {"properties": {"status": "retired"}})
        properties = _properties(client, feature_id)
        require(properties.get("status") == "retired" and properties.get("name") == marker, "patch lost fields")
        return {"feature_id": feature_id}


def _ogc_delete(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    from honua_sdk.errors import HonuaHttpError

    marker = _marker()
    created = mapping(client.ogc_features().create_item(_COLLECTION, _scratch_feature(marker)), "create failed")
    client.ogc_features().delete_item(_COLLECTION, created["id"])
    try:
        client.ogc_features().item(_COLLECTION, created["id"])
    except HonuaHttpError as error:
        require(error.status_code == _HTTP_NOT_FOUND, f"deleted item answered {error.status_code}")
        return {"feature_id": created["id"], "readback_status": _HTTP_NOT_FOUND}
    raise AssertionError("deleted item still reads back")


def _odata_entity(marker: str) -> dict[str, Any]:
    return {"name": marker, "Geometry": {"type": "Point", "coordinates": list(_SCRATCH_POINT)}}


def _odata_row(client: HonuaClient, object_id: int) -> list[Any]:
    response = mapping(client.odata().features(layer_id=0, filter=f"ObjectId eq {object_id}"), "features failed")
    rows = response.get("value")
    require(isinstance(rows, list), "OData features has no value array")
    assert isinstance(rows, list)
    return rows


def _odata_create(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    marker = _marker()
    created = mapping(client.odata().create_entity(_odata_entity(marker), layer_id=0), "create not an object")
    try:
        rows = _odata_row(client, created["ObjectId"])
        require(len(rows) == 1 and rows[0].get("name") == marker, "created entity does not read back")
        return {"object_id": created["ObjectId"], "etag": bool(created.get("@odata.etag"))}
    finally:
        client.odata().delete_entity(0, created["ObjectId"])


def _odata_update(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    marker = _marker()
    created = mapping(client.odata().create_entity(_odata_entity(marker), layer_id=0), "create not an object")
    try:
        client.odata().update_entity(0, created["ObjectId"], _odata_entity(marker + "-updated"))
        rows = _odata_row(client, created["ObjectId"])
        require(rows and rows[0].get("name") == marker + "-updated", "update did not persist")
        return {"object_id": created["ObjectId"]}
    finally:
        client.odata().delete_entity(0, created["ObjectId"])


def _odata_delete(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    created = mapping(client.odata().create_entity(_odata_entity(_marker()), layer_id=0), "create not an object")
    client.odata().delete_entity(0, created["ObjectId"])
    require(not _odata_row(client, created["ObjectId"]), "deleted entity still reads back")
    return {"object_id": created["ObjectId"]}


def _wfs_total(response: object, name: str) -> int:
    text = response.decode() if isinstance(response, (bytes, bytearray)) else str(response)
    match = re.search(rf"<wfs:{name}>(\d+)</wfs:{name}>", text)
    return int(match.group(1)) if match else 0


def _wfs_transaction(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    type_name = wfs_test_type(client)
    element = type_name.split(":")[-1]
    insert = (f'<wfs:Transaction service="WFS" version="2.0.0" {_WFS_NAMESPACES}><wfs:Insert><honua:{element}>'
              f"<honua:name>{_marker()}</honua:name><honua:geometry><gml:Point srsName=\"urn:ogc:def:crs:EPSG::4326\">"
              f"<gml:pos>{_SCRATCH_POINT[1]} {_SCRATCH_POINT[0]}</gml:pos></gml:Point></honua:geometry>"
              f"</honua:{element}></wfs:Insert></wfs:Transaction>")
    inserted = client.wfs().transaction(insert)
    require(_wfs_total(inserted, "totalInserted") == 1, "WFS-T insert did not report one feature")
    text = inserted.decode() if isinstance(inserted, (bytes, bytearray)) else str(inserted)
    rid = items(re.findall(r'ResourceId rid="([^"]+)"', text), "WFS-T insert returned no resource id")[0]
    delete = (f'<wfs:Transaction service="WFS" version="2.0.0" {_WFS_NAMESPACES}><wfs:Delete typeName="{type_name}">'
              f'<fes:Filter><fes:ResourceId rid="{rid}"/></fes:Filter></wfs:Delete></wfs:Transaction>')
    require(_wfs_total(client.wfs().transaction(delete), "totalDeleted") == 1, "WFS-T delete did not remove it")
    return {"type_name": type_name, "resource_id": rid}


def _job_id(document: Mapping[str, Any]) -> str:
    job_id = document.get("jobID") or document.get("jobId")
    require(isinstance(job_id, str) and job_id, "process execution returned no job id")
    return str(job_id)


def _finished_job(client: HonuaClient) -> str:
    import time

    job_id = _job_id(mapping(client.ogc_processes().execute(_PROCESS_ID, _BUFFER_PLAN), "execute not an object"))
    for _ in range(60):
        status = mapping(client.ogc_processes().job(job_id), "job status not an object").get("status")
        if status in {"successful", "failed", "dismissed"}:
            require(status == "successful", f"buffer job ended {status}")
            return job_id
        time.sleep(1)
    raise AssertionError("buffer job did not finish within 60 seconds")


def _process_execute(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    accepted = mapping(client.ogc_processes().execute(_PROCESS_ID, _BUFFER_PLAN), "execute not an object")
    require(accepted.get("status") in {"accepted", "running", "successful"}, f"execute answered {accepted}")
    return {"job_id": _job_id(accepted), "status": accepted.get("status")}


def _process_job(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    job_id = _finished_job(client)
    status = mapping(client.ogc_processes().job(job_id), "job not an object")
    require(status.get("processID") == _PROCESS_ID and status.get("progress") == _COMPLETE_PROGRESS, "job status differs")
    return {"job_id": job_id}


def _process_results(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    results = mapping(client.ogc_processes().job_results(_finished_job(client)), "results not an object")
    layer = mapping(results.get("featureLayer1"), "buffer job produced no feature layer")
    require(str(layer.get("href", "")).startswith("data:application/geo+json"), "buffer output is not GeoJSON")
    return {"outputs": sorted(results)}


def _process_jobs(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    job_id = _finished_job(client)
    jobs = items(mapping(client.ogc_processes().jobs(), "jobs not an object").get("jobs"), "job list is empty")
    require(job_id in {job.get("jobID") for job in jobs}, "job list omits the job just run")
    return {"job_count": len(jobs)}


def _wait_terminal_status(client: HonuaClient, job_id: str) -> object:
    import time

    status: object = None
    for _ in range(_DISMISS_POLL_ATTEMPTS):
        status = mapping(client.ogc_processes().job(job_id), "job not an object").get("status")
        if status not in {"accepted", "running"}:
            return status
        time.sleep(_DISMISS_POLL_INTERVAL_SECONDS)
    return status


def _process_dismiss(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    from honua_sdk.errors import HonuaHttpError

    for _ in range(3):
        job_id = _job_id(mapping(client.ogc_processes().execute(_PROCESS_ID, _BUFFER_PLAN), "execute failed"))
        try:
            client.ogc_processes().dismiss_job(job_id)
        except HonuaHttpError as error:
            require(error.status_code == _HTTP_CONFLICT, f"dismiss answered {error.status_code}")
            continue
        status = _wait_terminal_status(client, job_id)
        if status == "dismissed":
            return {"job_id": job_id}
        require(status == "successful", f"dismissed job reports {status}")
    raise AssertionError("every buffer job finished before it could be dismissed")


def _grpc_apply_edits(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    from honua_sdk.grpc import ApplyEditsRequest, Feature

    require(target.grpc_target, "HONUA_GRPC_TARGET must identify the pinned candidate's gRPC listener")
    marker = _marker()
    service_id, layer_id = target.service_id, target.layer_id
    with client.grpc(target=target.grpc_target) as connection:
        added = connection.apply_edits(ApplyEditsRequest(service_id, layer_id, adds=[
            Feature(attributes={"name": marker}, geometry={"x": _SCRATCH_POINT[0], "y": _SCRATCH_POINT[1]})]))
        require(added.error is None and len(added.add_results) == 1 and added.add_results[0].success, "add failed")
        object_id = added.add_results[0].object_id
        try:
            updated = connection.apply_edits(ApplyEditsRequest(service_id, layer_id, updates=[
                Feature(id=object_id, attributes={"name": marker + "-updated"})]))
            require(updated.error is None and updated.update_results[0].success, "gRPC update failed")
            rows = client.query_features(target.service_id, target.layer_id, where=f"objectid = {object_id}")
            names = [row["attributes"]["name"] for row in rows["features"]]
            require(names == [marker + "-updated"], f"gRPC edit readback returned {names}")
        finally:
            deleted = connection.apply_edits(ApplyEditsRequest(service_id, layer_id, deletes=[object_id]))
            require(deleted.error is None and deleted.delete_results[0].success, "gRPC delete failed")
    return {"object_id": object_id, "operations": ["add", "update", "delete"]}


_ITEMS = "/ogc/features/collections/{collection}/items"
_EDITS = "feature_apply_edits"
_JOBS = "/ogc/processes/jobs"
CASES: tuple[SurfaceCase, ...] = build_cases("media", (
    ("ogc-api-features", "create-item", _ogc_create, "ogc_features().create_item", _ITEMS, _EDITS),
    ("ogc-api-features", "replace-item", _ogc_replace, "ogc_features().replace_item", _ITEMS, _EDITS),
    ("ogc-api-features", "patch-item", _ogc_patch, "ogc_features().patch_item", _ITEMS, _EDITS),
    ("ogc-api-features", "delete-item", _ogc_delete, "ogc_features().delete_item", _ITEMS, _EDITS),
    ("odata", "create-entity", _odata_create, "odata().create_entity", "/odata/Features", _EDITS),
    ("odata", "update-entity", _odata_update, "odata().update_entity", "/odata/Features", _EDITS),
    ("odata", "delete-entity", _odata_delete, "odata().delete_entity", "/odata/Features", _EDITS),
    ("wfs", "transaction", _wfs_transaction, "wfs().transaction", "/wfs", _EDITS),
    ("ogc-api-processes", "execute", _process_execute,
     "ogc_processes().execute", "/ogc/processes/processes/honua-geoprocessing/execution", "process_submit_job"),
    ("ogc-api-processes", "job", _process_job, "ogc_processes().job", _JOBS, "process_get_job"),
    ("ogc-api-processes", "job-results", _process_results, "ogc_processes().job_results", _JOBS, "process_get_job"),
    ("ogc-api-processes", "jobs", _process_jobs, "ogc_processes().jobs", _JOBS, "process_get_job"),
    ("ogc-api-processes", "dismiss-job", _process_dismiss, "ogc_processes().dismiss_job", _JOBS, "process_cancel_job"),
    ("grpc-feature-service", "apply-edits", _grpc_apply_edits,
     "grpc(...).apply_edits", "/geospatial.v1.FeatureService/ApplyEdits", _EDITS),
))
