"""Write scenarios W01 to W04 and W09 on the layer the server lets a caller edit."""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Callable
from typing import Any

from honua_sdk import HonuaClient, HonuaError
from honua_sdk.errors import HonuaTransportError

from . import replica
from .environment import ScenarioRun
from .reads import parsed_json
from .sources import (
    EDIT_REQUEST_PATH,
    GRPC,
    OGC,
    ODATA,
    REPLICA,
    open_client,
    open_layer,
    server_rows,
)

MISSING_ID = 726999999
DELETED_ID = 726000002
QUEUED_IDS = [726000001, 726000002, 726000003, 726000004]
BATCH_DELETED_IDS = [726000010, 726000011, 726000012]
POINT = {"x": -157.9, "y": 21.3}
GEOJSON_POINT = {"type": "Point", "coordinates": [-157.9, 21.3]}
ADDED_DETAILS = {"a": [1, None, ""]}


def _added_row(name: str) -> dict[str, Any]:
    return {
        "globalid": str(uuid.uuid4()),
        "name": name,
        "status": "open",
        "priority": 1,
        "amount": 0.1,
        "details": ADDED_DETAILS,
    }


def _updated_id(run: ScenarioRun) -> int:
    return int(run.answer("layers.editable.firstRow.id"))


def _batch_outcomes(client: HonuaClient, run: ScenarioRun, name: str) -> list[tuple[bool, int | None]]:
    result = open_layer(client, run, run.environment.layer_id("editable")).apply_edits(
        adds=[{"attributes": _added_row(name), "geometry": POINT}],
        updates=[{"attributes": {"objectid": key, "status": "closed"}} for key in (_updated_id(run), MISSING_ID)],
        deletes=[DELETED_ID],
        rollback_on_failure=False,
    )
    if result.error is not None:
        run.notes.append(f"batch error: {result.error}")
    outcomes = (*result.add_results, *result.update_results, *result.delete_results)
    return [(outcome.success, outcome.object_id) for outcome in outcomes]


def _single_row_calls(client: HonuaClient, run: ScenarioRun, name: str) -> list[tuple[int | None, Callable[[], Any]]]:
    layer_id = run.environment.layer_id("editable")
    updated_id = _updated_id(run)
    if run.transport == OGC:
        features = client.ogc_features().collection(str(layer_id))
        added = {"type": "Feature", "geometry": GEOJSON_POINT, "properties": _added_row(name)}
        return [
            (None, lambda: features.create_item(added)),
            (updated_id, lambda: features.patch_item(updated_id, {"properties": {"status": "closed"}})),
            (DELETED_ID, lambda: features.delete_item(DELETED_ID)),
            (MISSING_ID, lambda: features.patch_item(MISSING_ID, {"properties": {"status": "closed"}})),
        ]
    entities = client.odata()
    added = {**_added_row(name), "Geometry": GEOJSON_POINT}
    return [
        (None, lambda: entities.create_entity(added, layer_id=layer_id)),
        (updated_id, lambda: entities.patch_entity(layer_id, updated_id, {"status": "closed"})),
        (DELETED_ID, lambda: entities.delete_entity(layer_id, DELETED_ID)),
        (MISSING_ID, lambda: entities.patch_entity(layer_id, MISSING_ID, {"status": "closed"})),
    ]


def _single_row_outcomes(client: HonuaClient, run: ScenarioRun, name: str) -> list[tuple[bool, int | None]]:
    run.notes.append("The transport has no batch edit. Each edit is one call, and a typed error is its failed outcome.")
    outcomes = []
    for object_id, call in _single_row_calls(client, run, name):
        try:
            call()
            outcomes.append((True, object_id))
        except HonuaError as error:
            run.notes.append(f"{object_id or 'add'}: {type(error).__name__}: {error}")
            outcomes.append((False, object_id))
    return outcomes


def edit_receipts(run: ScenarioRun) -> None:
    updated_id = _updated_id(run)
    name = f"added {uuid.uuid4().hex}"
    apply = _single_row_outcomes if run.transport in (OGC, ODATA) else _batch_outcomes
    with open_client(run) as client:
        outcomes = apply(client, run, name)
    failed = [object_id for success, object_id in outcomes if not success]
    run.observations.update(
        outcomeCount=len(outcomes), succeededCount=sum(success for success, _ in outcomes)
    )
    if failed and failed[0] is not None:
        run.observations["failedId"] = failed[0]
    rows = {row["objectid"]: row for row in server_rows(run, "editable")}
    updated = rows[updated_id]
    run.observations.update(
        rowCount=len(rows),
        updatedStatus=updated["status"],
        updatedName=updated["name"],
        updatedPriority=updated["priority"],
        updatedAmount=updated["amount"],
        updatedDetails=parsed_json(updated["details"]),
        deletedRowCount=int(DELETED_ID in rows),
    )
    added = [row for row in rows.values() if row["name"] == name]
    if added:
        run.observations.update(addedAmount=added[0]["amount"], addedDetails=parsed_json(added[0]["details"]))


def _refuse_grpc(run: ScenarioRun) -> None:
    if run.transport == GRPC:
        raise RuntimeError("the fault proxy does not carry gRPC over HTTP/2")


def _add_through_lost_reply(run: ScenarioRun, name: str) -> str:
    key = {"idempotency_key": uuid.uuid4().hex} if run.parameters["key"] == "supplied" else {}
    run.environment.proxy.clear_log()
    run.environment.proxy.arm("drop-response", match={"method": "POST", "path": EDIT_REQUEST_PATH})
    with open_client(run) as client:
        source = open_layer(client, run, run.environment.layer_id("editable"))
        try:
            result = source.apply_edits(adds=[{"attributes": _added_row(name), "geometry": POINT}], **key)
        except HonuaTransportError as error:
            run.notes.append(f"{type(error).__name__}: {error}")
            return "unknown"
        except HonuaError as error:
            run.notes.append(f"{type(error).__name__}: {error}")
            return "failed"
    return "applied" if result.all_succeeded else "failed"


def lost_response(run: ScenarioRun) -> None:
    _refuse_grpc(run)
    name = f"lost {uuid.uuid4().hex}"
    push = replica.lost_response if run.transport == REPLICA else _add_through_lost_reply
    outcome = push(run, name)
    requests = run.environment.proxy.requests(method="POST", path=EDIT_REQUEST_PATH)
    keys = {entry["headerSha256"].get("idempotency-key") for entry in requests} - {None}
    layer = "replica" if run.transport == REPLICA else "editable"
    run.observations.update(
        newRowCount=len(server_rows(run, layer, f"name = '{name}'")),
        requestCount=len(requests),
        distinctKeyCount=len(keys),
        outcome=outcome,
    )


def _send_updates_in_order(run: ScenarioRun, object_id: int) -> int:
    """Send two updates in order with the SDK's own retries. The SDK has no edit queue for a live layer."""
    run.notes.append("The SDK has no edit queue on this transport. The runner sends the edits in order.")
    run.environment.proxy.arm("respond", match={"method": "POST", "path": EDIT_REQUEST_PATH}, status=503, body="")
    waiting = ["first", "second"]
    with open_client(run) as client:
        source = open_layer(client, run, run.environment.layer_id("editable"))
        for _ in range(replica.LARGEST_DRAIN_COUNT):
            if not waiting:
                break
            try:
                source.apply_edits(
                    updates=[{"attributes": {"objectid": object_id, "status": waiting[0]}}],
                    idempotency_key=uuid.uuid4().hex,
                )
                waiting.pop(0)
            except HonuaError as error:
                run.notes.append(f"{type(error).__name__}: {error}")
    return len(waiting)


def retry_keeps_order(run: ScenarioRun) -> None:
    _refuse_grpc(run)
    object_id = run.answer("layers.editable.firstRow.id")
    drain = replica.drain_two_updates if run.transport == REPLICA else _send_updates_in_order
    run.observations["pendingCount"] = drain(run, object_id)
    run.observations["finalStatus"] = server_rows(run, "editable", f"objectid = {object_id}")[0]["status"]


def _apply_batch_with_one_bad_edit(run: ScenarioRun, updated_ids: list[int], deleted_ids: list[int]) -> list[int]:
    run.notes.append("The SDK has no edit queue on this transport. The runner sends one batch without rollback.")
    with open_client(run) as client:
        result = open_layer(client, run, run.environment.layer_id("editable")).apply_edits(
            updates=[{"attributes": {"objectid": key, "status": "queued"}} for key in updated_ids],
            deletes=deleted_ids,
            rollback_on_failure=False,
        )
    outcomes = (*result.update_results, *result.delete_results)
    return sorted(outcome.object_id for outcome in outcomes if not outcome.success)


def one_bad_edit(run: ScenarioRun) -> None:
    drain = replica.drain_with_one_bad_edit if run.transport == REPLICA else _apply_batch_with_one_bad_edit
    run.observations["rejectedIds"] = drain(run, [*QUEUED_IDS, MISSING_ID], BATCH_DELETED_IDS)
    rows = {row["objectid"]: row for row in server_rows(run, "editable")}
    run.observations.update(
        appliedIds=sorted(key for key, row in rows.items() if row["status"] == "queued"),
        rowCount=len(rows),
        deletedRowCount=sum(key in rows for key in BATCH_DELETED_IDS),
    )


def attachments(run: ScenarioRun) -> None:
    object_id = 726000003
    layer_id = run.environment.layer_id("editable")
    upload = run.work_directory / "payload.txt"
    upload.write_bytes(b"0123456789abcdef" * 16384)
    download = run.work_directory / "download.txt"
    refused_download = run.work_directory / "refused.txt"
    with open_client(run) as client:
        service = client.feature_server(run.environment.service)
        added = service.add_attachment(layer_id, object_id, upload, content_type="text/plain")
        attachment_id = added.object_id
        download.write_bytes(service.download_attachment(layer_id, object_id, attachment_id).content)
    run.observations.update(
        downloadSha256=hashlib.sha256(download.read_bytes()).hexdigest(), downloadSize=download.stat().st_size
    )
    with open_client(run, bearer_token="not-a-valid-token") as client:
        service = client.feature_server(run.environment.service)
        try:
            refused_download.write_bytes(service.download_attachment(layer_id, object_id, attachment_id).content)
            run.observations["badTokenTypedError"] = False
        except HonuaError:
            run.observations["badTokenTypedError"] = True
    run.observations["badTokenFileCount"] = int(refused_download.exists())
