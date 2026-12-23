"""How a push walks the edit queue of a replica."""

from __future__ import annotations

from dataclasses import replace

from honua_sdk.errors import HonuaHttpError

from ._replica_store import LocalReplicaStore
from ._replica_sync_models import ReplicaConflictHandling, SynchronizeReplicaResult
from ._replica_uploads import (
    DEFAULT_EDITS_PER_UPLOAD,
    QueuedUpload,
    QueueWindow,
    accepted_edit_count,
    has_failed_edit,
    merge_upload_results,
    proves_nothing_applied,
)


def record_refusal(upload: QueuedUpload, error: HonuaHttpError, store: LocalReplicaStore) -> None:
    """Return the edits of *upload* to the queue after *error*, or reject the one edit that caused it."""
    if has_failed_edit(error, upload) and upload.edit_count == 1:
        store.reject_upload(upload, str(error))
    elif proves_nothing_applied(error, upload):
        store.release_upload(upload)


class QueuePush:
    """The uploads of one push: the edits that were in the queue when it started."""

    def __init__(
        self, replica_id: str, store: LocalReplicaStore, conflict_handling: ReplicaConflictHandling
    ) -> None:
        queued = store.list_pending_edits(replica_id)
        self.layer_ids = tuple(dict.fromkeys(edit.layer_id for edit in queued))
        self._replica_id = replica_id
        self._store = store
        self._conflict_handling = conflict_handling
        self._last_edit_id = max((edit.edit_id for edit in queued), default=0)
        self._largest_upload = DEFAULT_EDITS_PER_UPLOAD
        self._max_edits = DEFAULT_EDITS_PER_UPLOAD
        self._rejected_edit = False
        self._replies: list[SynchronizeReplicaResult] = []

    def next_upload(self) -> QueuedUpload | None:
        """Return the next request, or ``None`` when the queue is done or the last request failed."""
        if self._replies and not self._replies[-1].success:
            return None
        return self._store.next_upload(
            self._replica_id,
            queued=QueueWindow(self._last_edit_id, self._max_edits),
            conflict_handling=self._conflict_handling,
        )

    def add(self, reply: SynchronizeReplicaResult) -> None:
        """Take the server's answer to the upload that :meth:`next_upload` returned."""
        self._replies.append(reply)
        self._max_edits = min(self._max_edits * 2, self._largest_upload)

    def continue_after(self, upload: QueuedUpload, error: HonuaHttpError) -> bool:
        """Return whether the push can go on after *error*: with smaller requests, or past one rejected edit."""
        if has_failed_edit(error, upload):
            self._rejected_edit = self._rejected_edit or upload.edit_count == 1
            self._max_edits = max(1, upload.edit_count // 2)
            return True
        accepted = accepted_edit_count(error, upload)
        if accepted is None:
            return False
        self._max_edits = self._largest_upload = accepted
        return True

    def merged(self) -> SynchronizeReplicaResult:
        """Combine the replies. An edit that waits for a decision keeps the push from being a success."""
        merged = merge_upload_results(self._replica_id, self._replies, self._store.list_pending_edits(self._replica_id))
        return replace(merged, success=merged.success and not self._rejected_edit)
