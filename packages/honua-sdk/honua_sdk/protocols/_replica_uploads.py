"""How queued offline edits become upload requests whose outcome is tracked."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from honua_sdk.errors import HonuaHttpError

from ._replica_edit_rules import feature_to_upload
from ._replica_sync_codec import build_synchronize_form
from ._replica_sync_models import (
    PendingLocalEdit,
    ReplicaLayerEdits,
    SynchronizeReplicaOptions,
    SynchronizeReplicaResult,
)

_REFUSAL_STATUSES = range(400, 500)
#: Timeout, conflict with a request in flight, too early and rate limited: the write may still have been made.
_UNDECIDED_STATUSES = frozenset({408, 409, 425, 429})


@dataclass(frozen=True, slots=True)
class QueuedUpload:
    """One stored upload request. Every attempt sends the same ``form`` under the same ``upload_key``."""

    upload_key: str
    replica_id: str
    form: Mapping[str, str]


def next_upload_edits(pending: Sequence[PendingLocalEdit]) -> tuple[PendingLocalEdit, ...]:
    """Return the edits of the next request from *pending*, which is in the order the edits were queued.

    A request holds one layer, so the server applies it completely or not at all.
    It holds one edit per feature, because the server applies all adds, then all
    updates, then all deletes of a request.
    """
    batch: list[PendingLocalEdit] = []
    touched: set[int] = set()
    for edit in pending:
        if edit.layer_id != pending[0].layer_id:
            continue
        if edit.object_id is not None:
            if edit.object_id in touched:
                break
            touched.add(edit.object_id)
        batch.append(edit)
    return tuple(batch)


def build_layer_edits(edits: Sequence[PendingLocalEdit], object_id_field: str) -> ReplicaLayerEdits:
    """Build the layer entry that carries *edits*, which all belong to one layer."""
    return ReplicaLayerEdits(
        layer_id=edits[0].layer_id,
        adds=tuple(feature_to_upload(edit, object_id_field) for edit in edits if edit.operation == "add"),
        updates=tuple(feature_to_upload(edit, object_id_field) for edit in edits if edit.operation == "update"),
        delete_ids=tuple(edit.object_id for edit in edits if edit.operation == "delete" and edit.object_id is not None),
    )


def build_upload_form(replica_id: str, edits: ReplicaLayerEdits, replica_server_gen: int | None) -> dict[str, str]:
    """Build the ``synchronizeReplica`` form that uploads *edits*."""
    return build_synchronize_form(
        SynchronizeReplicaOptions(
            replica_id=replica_id,
            sync_direction="upload",
            edits=(edits,),
            replica_server_gen=replica_server_gen,
            return_ids_for_adds=True,
        )
    )


def is_refusal(error: HonuaHttpError) -> bool:
    """Whether *error* proves that the server made none of the changes in the request."""
    return error.status_code in _REFUSAL_STATUSES and error.status_code not in _UNDECIDED_STATUSES


def merge_upload_results(replica_id: str, results: Sequence[SynchronizeReplicaResult]) -> SynchronizeReplicaResult:
    """Combine the replies to the requests of one push into a single result."""
    return SynchronizeReplicaResult(
        success=all(result.success for result in results),
        replica_id=replica_id,
        sync_direction="upload",
        server_gen=results[-1].server_gen if results else None,
        layer_server_gens=results[-1].layer_server_gens if results else (),
        applied_adds=sum(result.applied_adds or 0 for result in results),
        applied_updates=sum(result.applied_updates or 0 for result in results),
        applied_deletes=sum(result.applied_deletes or 0 for result in results),
        edit_results=tuple(item for result in results for item in result.edit_results),
        conflicts=tuple(item for result in results for item in result.conflicts),
    )
