"""How queued offline edits become upload requests whose outcome is tracked."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace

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
_BODY_TOO_LARGE_STATUS = 413
_STATED_EDIT_LIMIT = re.compile(r"exceed the maximum of (\d+) (?:edits per transaction|features per operation)")
_FAILED_EDIT = re.compile(r"edits failed to apply.*\b(?:add #\d+|(?:update|delete) objectId -?\d+): ", re.DOTALL)
#: The refusals that the server gives only after it has found no earlier upload under the same key.
_REFUSED_AFTER_KEY_LOOKUP = re.compile(r"Uploaded replica edits (?:failed to apply|exceed the maximum of \d+ )")
#: The number of features that a server accepts in one operation unless it is configured otherwise.
DEFAULT_EDITS_PER_UPLOAD = 500
#: The server remembers a key for 24 hours. The last hour is left for a request that is still on its way.
_KEY_REUSE_WINDOW_MS = 23 * 60 * 60 * 1000


@dataclass(frozen=True, slots=True)
class QueueWindow:
    """The edits of a queue that one request may hold: at most ``max_edits``, none queued after ``last_edit_id``."""

    last_edit_id: int | None = None
    max_edits: int = DEFAULT_EDITS_PER_UPLOAD


WHOLE_QUEUE = QueueWindow()


@dataclass(frozen=True, slots=True)
class QueuedUpload:
    """One stored upload request. Every attempt sends the same ``form`` under the same ``upload_key``.

    ``sent_before`` says that an earlier attempt may have reached the server.
    """

    upload_key: str
    replica_id: str
    form: Mapping[str, str]
    edit_count: int
    sent_before: bool = False


def next_upload_edits(
    pending: Sequence[PendingLocalEdit], max_edits: int = DEFAULT_EDITS_PER_UPLOAD
) -> tuple[PendingLocalEdit, ...]:
    """Return at most *max_edits* edits for the next request from *pending*, which is in queue order.

    A request holds one layer, so the server applies it completely or not at all.
    It holds one edit per feature, because the server applies all adds, then all
    updates, then all deletes of a request.
    """
    if isinstance(max_edits, bool) or not isinstance(max_edits, int) or max_edits < 1:
        raise ValueError("max_edits must be a positive integer.")
    batch: list[PendingLocalEdit] = []
    touched: set[int] = set()
    for edit in pending:
        if len(batch) == max_edits:
            break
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


def build_upload_form(options: SynchronizeReplicaOptions) -> dict[str, str]:
    """Build the ``synchronizeReplica`` form that uploads the edits in *options*."""
    return build_synchronize_form(replace(options, sync_direction="upload", return_ids_for_adds=True))


def proves_nothing_applied(error: HonuaHttpError, upload: QueuedUpload) -> bool:
    """Whether *error* proves that the server made none of the changes in *upload*.

    A refusal speaks for the attempt that it answers. When an earlier attempt may have been
    applied, only a refusal that depends on the content of the request speaks for that one too:
    a refused sign-in, for example, comes before the server looks for the earlier attempt.
    """
    if error.status_code not in _REFUSAL_STATUSES or error.status_code in _UNDECIDED_STATUSES:
        return False
    if not upload.sent_before and error.retries == 0:
        return True
    return error.status_code == _BODY_TOO_LARGE_STATUS or _REFUSED_AFTER_KEY_LOOKUP.search(str(error)) is not None


def may_repeat_upload(first_sent_at: int, now: int) -> bool:
    """Whether the server still recognises an upload that was first sent at *first_sent_at*.

    A first attempt that lies in the future means that the clock is wrong, so its age is not known.
    """
    return 0 <= now - first_sent_at < _KEY_REUSE_WINDOW_MS


def accepted_edit_count(error: HonuaHttpError, upload: QueuedUpload) -> int | None:
    """Return how many edits to send instead when *error* refuses *upload* for its size.

    ``None`` means that a smaller request would not help.
    """
    sent = upload.edit_count
    if sent <= 1 or not proves_nothing_applied(error, upload):
        return None
    if error.status_code == _BODY_TOO_LARGE_STATUS:
        return sent // 2
    stated = _STATED_EDIT_LIMIT.search(str(error))
    return max(1, min(int(stated[1]), sent - 1)) if stated is not None else None


def has_failed_edit(error: HonuaHttpError, upload: QueuedUpload) -> bool:
    """Whether *error* undid all of *upload* and names an edit of it that could not be applied."""
    return proves_nothing_applied(error, upload) and _FAILED_EDIT.search(str(error)) is not None


def merge_upload_results(
    replica_id: str, results: Sequence[SynchronizeReplicaResult], still_queued: Sequence[PendingLocalEdit]
) -> SynchronizeReplicaResult:
    """Combine the replies to the requests of one push into a single result.

    An edit that waits for a decision keeps the push from being a success.
    """
    rejected = tuple(edit for edit in still_queued if edit.rejection is not None)
    return SynchronizeReplicaResult(
        success=all(result.success for result in results) and not rejected,
        replica_id=replica_id,
        sync_direction="upload",
        server_gen=results[-1].server_gen if results else None,
        layer_server_gens=results[-1].layer_server_gens if results else (),
        applied_adds=sum(result.applied_adds or 0 for result in results),
        applied_updates=sum(result.applied_updates or 0 for result in results),
        applied_deletes=sum(result.applied_deletes or 0 for result in results),
        edit_results=tuple(item for result in results for item in result.edit_results),
        conflicts=tuple(item for result in results for item in result.conflicts),
        rejected_edits=rejected,
    )
