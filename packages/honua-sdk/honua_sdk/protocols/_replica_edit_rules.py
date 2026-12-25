"""Which offline edits can be queued and sent, and which of them the server applied."""

from __future__ import annotations

import json
from collections.abc import Callable, Container, Iterator, Mapping, Sequence
from dataclasses import replace
from typing import Any

from honua_sdk.models._edits import _object_id_field

from ._replica_sync_models import (
    HonuaReplicaSyncError,
    LocalEditDraft,
    LocalEditOperation,
    PendingLocalEdit,
    ReplicaConflictRecord,
    ReplicaLayerEdits,
    SynchronizeReplicaResult,
)

_OPERATIONS_IN_SERVER_ORDER: tuple[LocalEditOperation, ...] = ("add", "update", "delete")
_FEATURE_KEYS = frozenset({"attributes", "geometry"})
_UNMATCHED_FAILURE = (
    "The server reported a failed edit that does not match one of the uploaded edits."
    " Check the layer before you queue this edit again."
)
DEPENDS_ON_REJECTED_EDIT = "An earlier edit to this feature was not applied."
DEPENDS_ON_UNKNOWN_OUTCOME = "It is not known whether an earlier edit to this feature was applied."
OUTCOME_UNKNOWN = (
    "The edit was sent but the reply was lost, and the server no longer recognises a repeat."
    " Check the layer, then discard the edit or requeue it by its edit_id."
)


def _is_object_id(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_server_id(value: Any) -> bool:
    return _is_object_id(value) and value >= 0


def payload_object_id(payload: Mapping[str, Any] | None, object_id_field: str) -> int | None:
    """Return the integer object ID in the attributes of *payload*, if it has one."""
    attributes = payload.get("attributes") if payload is not None else None
    if not isinstance(attributes, Mapping):
        return None
    key = _object_id_field(attributes, object_id_field)
    value = attributes[key] if key is not None else None
    return value if _is_object_id(value) else None


def _attributes_without_object_id(payload: Mapping[str, Any], object_id_field: str | None) -> dict[str, Any]:
    attributes = dict(payload.get("attributes") or {})
    key = _object_id_field(attributes, object_id_field) if object_id_field is not None else None
    if key is not None:
        del attributes[key]
    return attributes


def _check_payload(edit: LocalEditDraft, object_id_field: str | None) -> None:
    payload = edit.payload
    if not isinstance(payload, Mapping):
        raise HonuaReplicaSyncError(f"An offline {edit.operation} needs a payload with attributes or a geometry.")
    unknown = sorted(str(key) for key in payload if key not in _FEATURE_KEYS)
    if unknown:
        raise HonuaReplicaSyncError(
            f"An offline {edit.operation} payload holds 'attributes' and 'geometry', not {', '.join(unknown)}."
        )
    for key in _FEATURE_KEYS:
        if payload.get(key) is not None and not isinstance(payload[key], Mapping):
            raise HonuaReplicaSyncError(f"The {key} of an offline {edit.operation} must be a mapping.")
    removes_geometry = edit.operation == "update" and "geometry" in payload
    has_geometry = payload.get("geometry") is not None or removes_geometry
    if not has_geometry and not _attributes_without_object_id(payload, object_id_field):
        raise HonuaReplicaSyncError(f"An offline {edit.operation} needs at least one attribute or a geometry.")
    try:
        json.dumps(payload, allow_nan=False)
    except (TypeError, ValueError) as error:
        raise HonuaReplicaSyncError(f"An offline {edit.operation} payload must be plain JSON: {error}.") from error


def _draft_object_id(edit: LocalEditDraft, object_id_field: str | None) -> int | None:
    in_payload = None
    if edit.operation == "update" and object_id_field is not None:
        in_payload = payload_object_id(edit.payload, object_id_field)
    if edit.object_id is None:
        return in_payload
    if not _is_object_id(edit.object_id):
        raise HonuaReplicaSyncError(f"object_id must be an integer, not {edit.object_id!r}.")
    if in_payload is not None and in_payload != edit.object_id:
        raise HonuaReplicaSyncError(
            f"The payload names feature {in_payload} but object_id names feature {edit.object_id}."
        )
    return edit.object_id


def checked_draft(
    edit: LocalEditDraft, names_queued_add: Callable[[int], bool], object_id_field: str | None
) -> LocalEditDraft:
    """Return *edit* with its object ID resolved, or raise when it could never be applied.

    An add may carry a negative ``object_id`` of the caller's choice. Later edits use it
    to name the new feature until the server has given it an object ID.
    """
    if edit.operation not in _OPERATIONS_IN_SERVER_ORDER:
        raise HonuaReplicaSyncError(f"Unsupported local edit operation: {edit.operation!r}.")
    if edit.operation != "delete":
        _check_payload(edit, object_id_field)
    object_id = _draft_object_id(edit, object_id_field)
    is_local_id = object_id is not None and object_id < 0
    is_queued_add = object_id is not None and object_id < 0 and names_queued_add(object_id)
    if edit.operation == "add":
        if object_id is not None and not is_local_id:
            raise HonuaReplicaSyncError("The object_id of an offline add is a local ID and must be negative.")
        if is_local_id and is_queued_add:
            raise HonuaReplicaSyncError(f"Local ID {object_id} already names a queued add.")
    elif object_id is None:
        raise HonuaReplicaSyncError(f"An offline {edit.operation} needs the object_id of the feature.")
    elif is_local_id and not is_queued_add:
        raise HonuaReplicaSyncError(f"Local ID {object_id} does not name a queued add.")
    return replace(edit, object_id=object_id)


def feature_to_upload(edit: PendingLocalEdit, object_id_field: str) -> dict[str, Any]:
    """Return the wire feature of an add or update, with the object ID only where the server needs it."""
    payload = dict(edit.payload or {})
    attributes = _attributes_without_object_id(payload, object_id_field)
    if edit.operation == "update":
        attributes[object_id_field] = edit.object_id
    return {**payload, "attributes": attributes}


def unsendable_edits(pending: Sequence[PendingLocalEdit], refused: Mapping[int, str]) -> dict[int, str]:
    """Return a reason for each edit in *pending* that cannot be sent, keyed by edit ID.

    These are the *refused* ones, the later edits of the same features, and edits that name no feature.
    """
    reasons = dict(refused)
    refused_features: dict[tuple[int, int | None], int] = {
        (edit.layer_id, edit.object_id): edit.edit_id  # The first refused edit of a feature is written last.
        for edit in reversed(pending)
        if edit.edit_id in refused and edit.object_id is not None
    }
    created: set[tuple[int, int]] = set()
    for edit in pending:
        if edit.edit_id in refused:
            continue
        first_refused = refused_features.get((edit.layer_id, edit.object_id), edit.edit_id)
        if first_refused < edit.edit_id:
            reasons[edit.edit_id] = DEPENDS_ON_REJECTED_EDIT
        elif edit.operation != "delete" and edit.payload is None:
            reasons[edit.edit_id] = "The edit has no attributes or geometry."
        elif edit.operation == "add":
            if edit.object_id is not None:
                created.add((edit.layer_id, edit.object_id))
        elif edit.object_id is None:
            reasons[edit.edit_id] = "The edit does not name a feature."
        elif edit.object_id < 0 and (edit.layer_id, edit.object_id) not in created:
            reasons[edit.edit_id] = "The object ID of the feature that this edit changes is not known."
    return reasons


def edits_behind_unknown_outcomes(edits: Sequence[PendingLocalEdit]) -> dict[int, str]:
    """Return a reason for each of *edits* that has to wait for an earlier one to the same feature, keyed by edit ID."""
    first_undecided: dict[tuple[int, int], int] = {}
    for edit in edits:
        if edit.outcome_unknown and edit.object_id is not None:
            first_undecided.setdefault((edit.layer_id, edit.object_id), edit.edit_id)
    return {
        edit.edit_id: DEPENDS_ON_UNKNOWN_OUTCOME
        for edit in edits
        if edit.rejection is None
        and edit.object_id is not None
        and first_undecided.get((edit.layer_id, edit.object_id), edit.edit_id) < edit.edit_id
    }


def _of_operation(edits: Sequence[PendingLocalEdit], operation: LocalEditOperation) -> list[PendingLocalEdit]:
    return [edit for edit in edits if edit.operation == operation]


def _operation_results(
    result: SynchronizeReplicaResult, layer_id: int, operation: LocalEditOperation
) -> Iterator[Mapping[str, Any]]:
    for group in result.edit_results:
        if group.get("id", layer_id) == layer_id:
            yield from (item for item in group.get(f"{operation}Results") or () if isinstance(item, Mapping))


def _edit_named(edits: Sequence[PendingLocalEdit], object_id: Any) -> PendingLocalEdit | None:
    """Return the edit of the feature *object_id*. The server never sees the local ID of an add."""
    return next(
        (edit for edit in edits if edit.operation != "add" and object_id is not None and edit.object_id == object_id),
        None,
    )


def _edit_of_result(
    edits: Sequence[PendingLocalEdit], results: Sequence[Mapping[str, Any]], position: int
) -> PendingLocalEdit | None:
    by_position = edits[position] if len(edits) == len(results) else None
    return _edit_named(edits, results[position].get("objectId")) or by_position


def _failure_message(item: Mapping[str, Any]) -> str:
    error = item.get("error")
    detail = error.get("description") or error.get("message") if isinstance(error, Mapping) else None
    return f"The server rejected the edit: {detail}" if detail else "The server rejected the edit."


def conflicting_edit(edits: Sequence[PendingLocalEdit], conflict: ReplicaConflictRecord) -> PendingLocalEdit | None:
    """Return the one of the uploaded *edits* that *conflict* is about."""
    named = _edit_named(edits, conflict.object_id)
    if named is not None or conflict.object_id > 0:
        return named
    in_server_order = [edit for operation in _OPERATIONS_IN_SERVER_ORDER for edit in _of_operation(edits, operation)]
    return next(iter(in_server_order[conflict.edit_index : conflict.edit_index + 1]), None)


def with_queued_edits(
    conflicts: Sequence[ReplicaConflictRecord], edits: Sequence[PendingLocalEdit]
) -> tuple[ReplicaConflictRecord, ...]:
    """Return *conflicts* with the edit of the queue that each of them is about."""
    return tuple(_with_client_edit(conflict, conflicting_edit(edits, conflict)) for conflict in conflicts)


def _with_client_edit(conflict: ReplicaConflictRecord, edit: PendingLocalEdit | None) -> ReplicaConflictRecord:
    if edit is None:
        return conflict
    return replace(conflict, client_edit=LocalEditDraft(edit.layer_id, edit.operation, edit.object_id, edit.payload))


def with_sent_edits(
    conflicts: Sequence[ReplicaConflictRecord], layers: Sequence[ReplicaLayerEdits]
) -> tuple[ReplicaConflictRecord, ...]:
    """Return *conflicts* with the edit of the request that each of them is about, which its ``edit_index`` names."""
    edits_of_layer = {layer.layer_id: layer for layer in layers}
    return tuple(_with_sent_edit(conflict, edits_of_layer.get(conflict.layer_id)) for conflict in conflicts)


def _with_sent_edit(conflict: ReplicaConflictRecord, layer: ReplicaLayerEdits | None) -> ReplicaConflictRecord:
    if layer is None:
        return conflict
    drafts = [
        *(LocalEditDraft(layer.layer_id, "add", None, feature) for feature in layer.adds),
        *(LocalEditDraft(layer.layer_id, "update", conflict.object_id, feature) for feature in layer.updates),
        *(LocalEditDraft(layer.layer_id, "delete", object_id) for object_id in layer.delete_ids),
    ]
    named = drafts[conflict.edit_index : conflict.edit_index + 1] if conflict.edit_index >= 0 else []
    return replace(conflict, client_edit=named[0]) if named else conflict


def rejected_edits(edits: Sequence[PendingLocalEdit], result: SynchronizeReplicaResult) -> dict[int, str]:
    """Return a reason for each of the uploaded *edits* that *result* does not confirm, keyed by edit ID."""
    reasons: dict[int, str] = {}
    failures: list[tuple[PendingLocalEdit | None, str]] = []
    for conflict in result.conflicts:
        if not conflict.applied:
            reason = f"The server kept its own version of the feature (conflict type {conflict.conflict_type})."
            failures.append((conflicting_edit(edits, conflict), reason))
    for operation in _OPERATIONS_IN_SERVER_ORDER:
        of_operation = _of_operation(edits, operation)
        results = list(_operation_results(result, edits[0].layer_id, operation))
        failures.extend(
            (_edit_of_result(of_operation, results, position), _failure_message(item))
            for position, item in enumerate(results)
            if item.get("success") is False
        )
    for edit, reason in failures:
        if edit is not None:
            reasons.setdefault(edit.edit_id, reason)
    if any(edit is None for edit, _ in failures):
        return {edit.edit_id: reasons.get(edit.edit_id, _UNMATCHED_FAILURE) for edit in edits}

    applied_counts = (result.applied_adds, result.applied_updates, result.applied_deletes)
    for operation, applied in zip(_OPERATIONS_IN_SERVER_ORDER, applied_counts, strict=True):
        expected = [edit for edit in _of_operation(edits, operation) if edit.edit_id not in reasons]
        if applied is not None and applied < len(expected):
            message = f"The server applied {applied} of {len(expected)} {operation} edits and did not say which."
            reasons.update({edit.edit_id: message for edit in expected})
    return reasons


def with_success_only_if_all_applied(
    edits: Sequence[ReplicaLayerEdits], result: SynchronizeReplicaResult
) -> SynchronizeReplicaResult:
    """Return *result* as a success only when the server applied every one of *edits*."""
    return replace(result, success=_applied_all(edits, result))


def _applied_all(edits: Sequence[ReplicaLayerEdits], result: SynchronizeReplicaResult) -> bool:
    """Return whether *result* says that the server applied every one of *edits*."""
    if not result.success or any(not conflict.applied for conflict in result.conflicts):
        return False
    failed = any(
        item.get("success") is False
        for layer in edits
        for operation in _OPERATIONS_IN_SERVER_ORDER
        for item in _operation_results(result, layer.layer_id, operation)
    )
    sent_and_applied = (
        (sum(len(layer.adds) for layer in edits), result.applied_adds),
        (sum(len(layer.updates) for layer in edits), result.applied_updates),
        (sum(len(layer.delete_ids) for layer in edits), result.applied_deletes),
    )
    return not failed and all(applied is None or applied >= sent for sent, applied in sent_and_applied)


def _matched_add_results(
    edits: Sequence[PendingLocalEdit], result: SynchronizeReplicaResult, rejected: Container[int]
) -> list[tuple[PendingLocalEdit, Mapping[str, Any]]]:
    adds = _of_operation(edits, "add")
    results = list(_operation_results(result, edits[0].layer_id, "add"))
    if len(results) != len(adds):
        return []
    return [
        (edit, item)
        for edit, item in zip(adds, results, strict=True)
        if edit.edit_id not in rejected and _is_server_id(item.get("objectId"))
    ]


def _reply_global_id(item: Mapping[str, Any]) -> str | None:
    for key, value in item.items():
        if key.casefold() == "globalid" and isinstance(value, str) and value:
            return value
    return None


def object_ids_of_adds(
    edits: Sequence[PendingLocalEdit], result: SynchronizeReplicaResult, rejected: Container[int]
) -> dict[int, int]:
    """Map the edit ID of each applied add to the object ID that the server gave the feature."""
    return {edit.edit_id: item["objectId"] for edit, item in _matched_add_results(edits, result, rejected)}


def global_ids_of_adds(
    edits: Sequence[PendingLocalEdit], result: SynchronizeReplicaResult, rejected: Container[int]
) -> dict[int, str]:
    """Map the edit ID of each applied add to the Global ID that the server gave the feature."""
    assigned: dict[int, str] = {}
    for edit, item in _matched_add_results(edits, result, rejected):
        global_id = _reply_global_id(item)
        if global_id is not None:
            assigned[edit.edit_id] = global_id
    return assigned
