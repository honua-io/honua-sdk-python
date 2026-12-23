"""How a push walks the edit queue of a replica."""

from __future__ import annotations

from honua_sdk.errors import HonuaHttpError

from ._replica_store import LocalReplicaStore
from ._replica_sync_models import SynchronizeReplicaResult
from ._replica_uploads import DEFAULT_EDITS_PER_UPLOAD, QueuedUpload, accepted_edit_count, merge_upload_results


class QueuePush:
    """The uploads of one push: the edits that were in the queue when it started."""

    def __init__(self, replica_id: str, store: LocalReplicaStore) -> None:
        queued = store.list_pending_edits(replica_id)
        self.layer_ids = tuple(dict.fromkeys(edit.layer_id for edit in queued))
        self._replica_id = replica_id
        self._store = store
        self._last_edit_id = max((edit.edit_id for edit in queued), default=0)
        self._max_edits = DEFAULT_EDITS_PER_UPLOAD
        self._replies: list[SynchronizeReplicaResult] = []

    def next_upload(self) -> QueuedUpload | None:
        """Return the next request, or ``None`` when the queue is done or the last request failed."""
        if self._replies and not self._replies[-1].success:
            return None
        return self._store.next_upload(self._replica_id, last_edit_id=self._last_edit_id, max_edits=self._max_edits)

    def add(self, reply: SynchronizeReplicaResult) -> None:
        """Take the server's answer to the upload that :meth:`next_upload` returned."""
        self._replies.append(reply)

    def retry_smaller(self, upload: QueuedUpload, error: HonuaHttpError) -> bool:
        """Make the next requests smaller. Return whether that can get past *error*."""
        accepted = accepted_edit_count(error, upload.edit_count)
        if accepted is None:
            return False
        self._max_edits = accepted
        return True

    def merged(self) -> SynchronizeReplicaResult:
        """Combine the replies. An edit that waits for a decision keeps the push from being a success."""
        return merge_upload_results(self._replica_id, self._replies, self._store.list_pending_edits(self._replica_id))
