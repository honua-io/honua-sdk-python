"""Scenarios R11 to R14: errors, discovery, credentials and path prefixes."""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping
from typing import Any

from honua_sdk import HonuaClient, HonuaError
from honua_sdk.models import ServiceAddress, SourceDescriptor, SourceLocator

from .environment import Attempt, ScenarioRun, id_hash
from .sources import (
    GEOSERVICES,
    GRPC,
    ODATA,
    OGC,
    open_client,
    open_layer,
    read_all,
    row_ids,
    where,
)

INVALID_TOKEN = "not-a-valid-token"
MISSING_LAYER_ID = 79999
MISSING_FIELD_CONDITION = "no_such_field = 1"
PROXY_ERROR_MESSAGE = "The conformance proxy refused this read"
DATA_REQUEST_PATHS = {
    GEOSERVICES: r"/query$",
    OGC: r"/items$",
    ODATA: r"/Features$",
    GRPC: r"/geospatial\.v1\.FeatureService/QueryFeatures",
}


def _data_url(run: ScenarioRun, layer_id: int, options: Mapping[str, str]) -> str:
    condition = next(iter(options.values()), "")
    query = {
        GEOSERVICES: {"f": "json", "where": condition or "1=1"},
        OGC: {"filter": condition, "filter-lang": "cql2-text"} if condition else {},
        ODATA: {"$filter": condition} if condition else {},
    }[run.transport]
    path = {
        GEOSERVICES: f"/rest/services/{run.environment.service}/FeatureServer/{layer_id}/query",
        OGC: f"/ogc/features/collections/{layer_id}/items",
        ODATA: f"/odata/Layers({layer_id})/Features",
    }[run.transport]
    return f"{run.environment.values['serverUrl']}{path}?{urllib.parse.urlencode(query)}"


def _message_the_server_sends(url: str, headers: Mapping[str, str]) -> str:
    """Read the error text with plain HTTP, so that it does not depend on the SDK."""
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=dict(headers)), timeout=30) as response:
            body = response.read()
    except urllib.error.HTTPError as error:
        body = error.read()
    payload = json.loads(body)
    error = payload.get("error", {})
    return str(payload.get("detail") or (error.get("message") if isinstance(error, dict) else error) or "")


def _message_behind(error: BaseException | None, expected: str) -> str:
    """The text the server sent: read over HTTP beforehand, or the status details of the gRPC call."""
    details = getattr(getattr(error, "__cause__", None), "details", None)
    return expected or (str(details()) if callable(details) else "")


def _arm_success_with_error_body(run: ScenarioRun) -> None:
    answer: dict[str, Any] = {
        "body": {"error": {"code": 500, "message": PROXY_ERROR_MESSAGE, "details": []}},
        "headers": {"Content-Type": "application/json"},
    }
    if run.transport == GRPC:
        status = {"grpc-status": "13", "grpc-message": PROXY_ERROR_MESSAGE}
        answer = {"headers": {"Content-Type": "application/grpc", **status}}
    run.environment.proxy.arm(
        "respond", times="until-cleared", match={"path": DATA_REQUEST_PATHS[run.transport]}, status=200, **answer
    )


def errors_are_loud(run: ScenarioRun) -> None:
    import pyarrow.parquet as pq

    failure = run.parameters["failure"]
    layer_id = MISSING_LAYER_ID if failure == "missing-layer" else run.environment.layer_id("points_50k")
    options = where(run.transport, MISSING_FIELD_CONDITION) if failure == "wrong-field" else {}
    credentials = {"bearer_token": INVALID_TOKEN} if failure == "bad-token" else {}
    message = PROXY_ERROR_MESSAGE
    if failure == "success-status-with-error-body":
        _arm_success_with_error_body(run)
    elif run.transport == GRPC:
        message = ""
    else:
        headers = {"Authorization": f"Bearer {INVALID_TOKEN}"} if credentials else {}
        message = _message_the_server_sends(_data_url(run, layer_id, options), headers)

    download = run.work_directory / "download.parquet"

    def read(client: HonuaClient) -> int:
        return len(read_all(open_layer(client, run, layer_id), **options))

    def write_file(client: HonuaClient) -> int:
        if run.transport == GEOSERVICES:
            content = client.query_parquet(run.environment.service, layer_id, as_table=False, **options)
            download.write_bytes(content)
        else:
            pq.write_table(open_layer(client, run, layer_id).to_arrow(**options), download)
        return 0

    row_count = 0
    outcomes = []
    with open_client(run, **credentials) as client:
        for action in (read, write_file):
            with Attempt() as attempt:
                row_count += action(client)
            if attempt.error is None:
                outcomes.append((False, False))
                continue
            expected = _message_behind(attempt.error, message)
            run.notes.append(f"{type(attempt.error).__name__}: {attempt.error}")
            outcomes.append(
                (isinstance(attempt.error, HonuaError), bool(expected) and expected in str(attempt.error))
            )
    run.observations.update(
        typedError=all(typed for typed, _ in outcomes),
        serverMessageIncluded=all(included for _, included in outcomes),
        rowCount=row_count,
        fileCount=len(list(run.work_directory.iterdir())),
    )


def _listed_layers(client: HonuaClient, run: ScenarioRun) -> list[tuple[Any, Any]]:
    if run.transport == OGC:
        return [(item["id"], item["title"]) for item in client.ogc_features().collections()["collections"]]
    if run.transport == ODATA:
        return [(item["Id"], item["Name"]) for item in client.odata().iter_layers()]
    if run.transport == GRPC:
        raise RuntimeError("the SDK has no gRPC call that lists the layers of a service")
    return [(layer["id"], layer["name"]) for layer in client.feature_server(run.environment.service).metadata()["layers"]]


def discovery_without_admin_rights(run: ScenarioRun) -> None:
    with open_client(run) as client:
        try:
            read_all(open_layer(client, run, "no_such_layer"))
            run.observations["missingLayerTypedError"] = False
        except HonuaError:
            run.observations["missingLayerTypedError"] = True
        except (TypeError, ValueError) as error:
            run.observations["missingLayerTypedError"] = False
            run.notes.append(f"{type(error).__name__}: {error}")
        listed = _listed_layers(client, run)
    run.observations["layers"] = sorted(
        ({"id": int(layer_id), "name": name} for layer_id, name in listed), key=lambda layer: layer["id"]
    )


def _layer_at_second_origin(client: HonuaClient, run: ScenarioRun, layer_id: int) -> Any:
    origin = run.environment.values["secondOriginUrl"]
    service = run.environment.service
    if run.transport == GEOSERVICES:
        address = ServiceAddress(f"{origin}/rest/services/{service}/FeatureServer")
        return client.layer(address, layer_id, protocol="geoservices-feature-service")
    if run.transport == GRPC:
        target = urllib.parse.urlsplit(origin).netloc
        return client.layer(service, layer_id, protocol="grpc", grpc_target=target)
    if run.transport == OGC:
        locator = SourceLocator(collection_id=str(layer_id), url=f"{origin}/ogc/features/collections/{layer_id}")
    else:
        locator = SourceLocator(layer_id=layer_id, url=f"{origin}/odata")
    return client.source(SourceDescriptor(id=str(layer_id), protocol=run.transport, locator=locator))


def credentials_stay_on_origin(run: ScenarioRun) -> None:
    environment, route = run.environment, run.parameters["route"]
    layer_id = environment.layer_id("points_50k")
    refused = False
    environment.proxy.clear_log()
    environment.second_origin.clear_log()
    with open_client(run, api_key=environment.values["apiKey"]) as client:
        first = open_layer(client, run, layer_id)
        first.query(limit=1)
        if route != "opened-address":
            environment.proxy.arm(route)
        try:
            if route == "opened-address":
                read_all(_layer_at_second_origin(client, run, layer_id), limit=1)
            else:
                read_all(first, page_size=1, limit=3)
        except HonuaError as error:
            refused = True
            run.notes.append(f"{type(error).__name__}: {error}")
    arrived = environment.second_origin.requests()
    run.observations.update(
        firstOriginCredentialCount=sum(bool(entry["credentialIn"]) for entry in environment.proxy.requests()),
        secondOriginRequestCount=len(arrived),
        refusedWithTypedError=refused,
        credentialCount=sum(bool(entry["credentialIn"]) for entry in arrived),
    )


def server_under_path_prefix(run: ScenarioRun) -> None:
    run.environment.proxy.clear_log()
    with open_client(run, run.environment.values["prefixedUrl"]) as client:
        ids = row_ids(read_all(open_layer(client, run, run.environment.layer_id("points_50k"))))
    run.observations.update(
        rowCount=len(ids),
        idsSha256=id_hash(ids),
        outsidePrefixCount=sum(
            not entry["path"].startswith("/gis/") for entry in run.environment.proxy.requests()
        ),
    )
