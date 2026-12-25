"""Zero-dependency SQLite-backed offline replica store."""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any

from ._replica_applied_edits import feature_after, state_at_most, with_server_ids
from ._replica_change_codec import validate_layer_changes
from ._replica_conflicts import ConflictTable
from ._replica_downloads import DownloadMarks, download_position, is_complete_copy, moves_position, state_after
from ._replica_edit_rules import (
    DEPENDS_ON_REJECTED_EDIT,
    OUTCOME_UNKNOWN,
    checked_draft,
    edits_behind_unknown_outcomes,
    global_ids_of_adds,
    object_ids_of_adds,
    payload_object_id,
    rejected_edits,
    unsendable_edits,
    with_queued_edits,
)
from ._replica_reference import located_features, located_geometry, located_payload, replica_reference, unlocated_edits
from ._replica_store_schema import (
    INSERT_PENDING_EDIT_SQL,
    UPSERT_FEATURE_SQL,
    UPSERT_OBJECT_ID_FIELD_SQL,
    UPSERT_REPLICA_SQL,
    dumps_json,
    extract_feature_parts,
    now_ms,
    open_database,
    replica_params,
    row_to_feature,
    row_to_pending_edit,
    row_to_replica_state,
)
from ._replica_sync_codec import require_conflict_handling
from ._replica_sync_models import (
    CreateReplicaResult,
    HonuaReplicaSyncError,
    LocalConflictResolution,
    LocalConflictStatus,
    LocalEditDraft,
    LocalFeatureRecord,
    LocalReplicaState,
    PendingLocalEdit,
    ReplicaConflictHandling,
    ReplicaConflictRecord,
    ReplicaLayerEdits,
    ReplicaPageResponse,
    SynchronizeReplicaOptions,
    SynchronizeReplicaResult,
)
from ._replica_uploads import (
    WHOLE_QUEUE,
    QueuedUpload,
    QueueWindow,
    build_layer_edits,
    build_upload_form,
    may_repeat_upload,
    next_upload_edits,
)


def _feature_rows(
    replica_layer: tuple[str, int], features: Sequence[Mapping[str, Any]], object_id_field: str
) -> list[tuple[Any, ...]]:
    return [
        (
            *replica_layer,
            oid,
            global_id,
            dumps_json(attrs),
            dumps_json(geom) if geom is not None else None,
        )
        for oid, attrs, geom, global_id in (
            extract_feature_parts(feature, object_id_field) for feature in features
        )
    ]


def _features_of_pages(layer_id: int, pages: Iterable[ReplicaPageResponse]) -> set[tuple[int, int]]:
    changed = {(layer_id, feature.object_id) for page in pages for feature in page.upserts}
    return changed | {(layer_id, int(object_id)) for page in pages for object_id in page.deleted_object_ids}


class LocalReplicaStore:
    """SQLite-backed offline store for replica features, pending edits, conflicts, and sync tokens."""

    def __init__(self, path: str | Path = ":memory:") -> None:
        self._path = str(path)
        self._conn = open_database(self._path)
        self._conflicts = ConflictTable(self._conn)
        self._downloads = DownloadMarks(self._conn)

    def close(self) -> None:
        """Close the underlying SQLite connection."""
        self._conn.close()

    def __enter__(self) -> LocalReplicaStore:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def save_replica(self, state: LocalReplicaState) -> LocalReplicaState:
        """Insert or update a replica metadata and token record."""
        with self._conn:
            self._conn.execute(UPSERT_REPLICA_SQL, replica_params(state))
        return self.get_replica(state.replica_id) or state

    def get_replica(self, replica_id: str) -> LocalReplicaState | None:
        """Fetch persisted metadata and sync tokens for a replica."""
        row = self._conn.execute("SELECT * FROM replicas WHERE replica_id = ?", (replica_id,)).fetchone()
        return row_to_replica_state(row) if row is not None else None

    def list_replicas(self) -> tuple[LocalReplicaState, ...]:
        """List all persisted offline replicas."""
        rows = self._conn.execute("SELECT * FROM replicas ORDER BY updated_at DESC").fetchall()
        return tuple(row_to_replica_state(row) for row in rows)

    def delete_replica(self, replica_id: str) -> None:
        """Remove a replica along with its cached features, pending edits, and conflicts."""
        with self._conn:
            self._conn.execute("DELETE FROM features WHERE replica_id = ?", (replica_id,))
            self._conn.execute("DELETE FROM replica_layers WHERE replica_id = ?", (replica_id,))
            self._conn.execute("DELETE FROM pending_edits WHERE replica_id = ?", (replica_id,))
            self._conn.execute("DELETE FROM pending_uploads WHERE replica_id = ?", (replica_id,))
            self._conn.execute("DELETE FROM conflicts WHERE replica_id = ?", (replica_id,))
            self._conn.execute("DELETE FROM replicas WHERE replica_id = ?", (replica_id,))

    def set_object_id_fields(self, replica_id: str, object_id_fields: Mapping[int, str]) -> None:
        """Store the object ID field of each layer, as its ``objectIdField`` metadata names it."""
        with self._conn:
            self._write_object_id_fields(replica_id, object_id_fields)

    def _write_object_id_fields(self, replica_id: str, object_id_fields: Mapping[int, str]) -> None:
        self._conn.executemany(
            UPSERT_OBJECT_ID_FIELD_SQL,
            [(replica_id, layer_id, field_name) for layer_id, field_name in object_id_fields.items()],
        )

    def object_id_field(self, replica_id: str, layer_id: int) -> str | None:
        """Return the stored object ID field of a replica layer, or ``None`` when it is not known yet."""
        row = self._conn.execute(
            "SELECT object_id_field FROM replica_layers WHERE replica_id = ? AND layer_id = ?", (replica_id, layer_id)
        ).fetchone()
        return str(row["object_id_field"]) if row is not None else None

    def _require_object_id_field(self, replica_id: str, layer_id: int) -> str:
        field_name = self.object_id_field(replica_id, layer_id)
        if field_name is None:
            raise HonuaReplicaSyncError(
                f"The object ID field of layer {layer_id} is not known. Store it with set_object_id_fields()."
            )
        return field_name

    def upsert_features(self, replica_id: str, layer_id: int, features: Sequence[Mapping[str, Any]]) -> int:
        """Insert or replace cached features for a replica layer."""
        if not features:
            return 0
        rows = _feature_rows((replica_id, layer_id), features, self._require_object_id_field(replica_id, layer_id))
        with self._conn:
            self._conn.executemany(UPSERT_FEATURE_SQL, rows)
        return len(rows)

    def delete_features(self, replica_id: str, layer_id: int, object_ids: Sequence[int]) -> int:
        """Delete cached features by object ID from a replica layer."""
        if not object_ids:
            return 0
        with self._conn:
            cursor = self._conn.executemany(
                "DELETE FROM features WHERE replica_id = ? AND layer_id = ? AND object_id = ?",
                [(replica_id, layer_id, int(oid)) for oid in object_ids],
            )
        return cursor.rowcount

    def list_features(self, replica_id: str, layer_id: int) -> tuple[LocalFeatureRecord, ...]:
        """Read all cached features for a replica layer ordered by object ID."""
        rows = self._conn.execute(
            "SELECT * FROM features WHERE replica_id = ? AND layer_id = ? ORDER BY object_id ASC",
            (replica_id, layer_id),
        ).fetchall()
        return tuple(row_to_feature(row) for row in rows)

    def get_feature(self, replica_id: str, layer_id: int, object_id: int) -> LocalFeatureRecord | None:
        """Read one cached feature by layer and object ID."""
        row = self._conn.execute(
            "SELECT * FROM features WHERE replica_id = ? AND layer_id = ? AND object_id = ?",
            (replica_id, layer_id, object_id),
        ).fetchone()
        return row_to_feature(row) if row is not None else None

    def queue_edit(self, replica_id: str, edit: LocalEditDraft) -> PendingLocalEdit:
        """Enqueue a local offline add, update, or delete for the next upload sync.

        An edit of a feature with an undecided conflict waits, as a rejected edit, for
        :meth:`resolve_conflict`.

        Raises:
            HonuaReplicaSyncError: The edit names no feature or has no content, so the
                server could never apply it.
        """
        draft = checked_draft(
            edit,
            lambda local_id: self._is_queued_add(replica_id, edit.layer_id, local_id),
            self.object_id_field(replica_id, edit.layer_id),
        )
        payload = self._payload_to_send(replica_id, draft)
        created_at = now_ms()
        with self._conn:
            waits = draft.object_id is not None and self._conflicts.is_undecided(
                (replica_id, draft.layer_id, draft.object_id)
            )
            rejection = DEPENDS_ON_REJECTED_EDIT if waits else None
            cursor = self._conn.execute(
                INSERT_PENDING_EDIT_SQL,
                (
                    replica_id,
                    draft.layer_id,
                    draft.operation,
                    draft.object_id,
                    dumps_json(payload) if payload is not None else None,
                    created_at,
                    rejection,
                ),
            )
        return PendingLocalEdit(
            edit_id=int(cursor.lastrowid or 0),
            replica_id=replica_id,
            layer_id=draft.layer_id,
            operation=draft.operation,
            object_id=draft.object_id,
            payload=payload,
            created_at=created_at,
            rejection=rejection,
        )

    def _payload_to_send(self, replica_id: str, draft: LocalEditDraft) -> dict[str, Any] | None:
        if draft.payload is None:
            return None
        stored = (
            self.get_feature(replica_id, draft.layer_id, draft.object_id) if draft.object_id is not None else None
        )
        return located_payload(draft.payload, stored, replica_reference(self.get_replica(replica_id)))

    def _is_queued_add(self, replica_id: str, layer_id: int, local_id: int) -> bool:
        found = self._conn.execute(
            "SELECT 1 FROM pending_edits"
            " WHERE replica_id = ? AND layer_id = ? AND object_id = ? AND operation = 'add' LIMIT 1",
            (replica_id, layer_id, local_id),
        ).fetchone()
        return found is not None

    def list_pending_edits(self, replica_id: str) -> tuple[PendingLocalEdit, ...]:
        """List the offline edits that the server has not applied, in the order they were queued.

        An edit with a ``rejection`` was refused, or has an ``outcome_unknown``. Discard it with
        :meth:`clear_pending_edits` or send it again with :meth:`requeue_edits`.
        """
        rows = self._conn.execute(
            "SELECT * FROM pending_edits WHERE replica_id = ? ORDER BY edit_id ASC",
            (replica_id,),
        ).fetchall()
        return tuple(row_to_pending_edit(row) for row in rows)

    def build_pending_layer_edits(self, replica_id: str) -> tuple[ReplicaLayerEdits, ...]:
        """Group the edits that the next push sends into its requests, in the order they are sent.

        An edit that the push would keep back is not in them: see its ``rejection`` in
        :meth:`list_pending_edits` after the push. A push with ``manualReview`` also keeps back
        the edits of a feature that a download has changed, which are in the requests here.
        """
        in_flight, forgotten = self._edits_of_stored_uploads(replica_id)
        edits = [
            replace(edit, rejection=OUTCOME_UNKNOWN, outcome_unknown=True) if edit.edit_id in forgotten else edit
            for edit in map(self._with_object_id, self.list_pending_edits(replica_id))
        ]
        kept_back = edits_behind_unknown_outcomes(edits)
        waiting = [edit for edit in edits if edit.rejection is None and edit.edit_id not in kept_back]
        unsendable = self._unsendable_edits(replica_id, waiting)
        repeated = [edit for edit in waiting if edit.edit_id in in_flight]
        requests = [self._layer_edits(replica_id, repeated)] if repeated else []
        remaining = [edit for edit in waiting if edit.edit_id not in in_flight and edit.edit_id not in unsendable]
        while batch := next_upload_edits(remaining):
            requests.append(self._layer_edits(replica_id, batch))
            sent = {edit.edit_id for edit in batch}
            remaining = [edit for edit in remaining if edit.edit_id not in sent]
        return tuple(requests)

    def _unsendable_edits(self, replica_id: str, waiting: Sequence[PendingLocalEdit]) -> dict[int, str]:
        reference = replica_reference(self.get_replica(replica_id))
        return unsendable_edits(waiting, unlocated_edits(waiting, reference))

    def _layer_edits(self, replica_id: str, edits: Sequence[PendingLocalEdit]) -> ReplicaLayerEdits:
        return build_layer_edits(edits, self._require_object_id_field(replica_id, edits[0].layer_id))

    def _edits_of_stored_uploads(self, replica_id: str) -> tuple[set[int], set[int]]:
        """Return the IDs of the edits whose upload will be repeated, and of those whose upload is too old for that."""
        in_flight: set[int] = set()
        forgotten: set[int] = set()
        for row in self._conn.execute(
            "SELECT edit_id, pending_uploads.created_at AS sent_at FROM pending_edits"
            " JOIN pending_uploads USING (upload_key) WHERE pending_uploads.replica_id = ?",
            (replica_id,),
        ).fetchall():
            (in_flight if may_repeat_upload(int(row["sent_at"]), now_ms()) else forgotten).add(int(row["edit_id"]))
        return in_flight, forgotten

    def _waiting_edits(self, replica_id: str) -> list[PendingLocalEdit]:
        return [self._with_object_id(edit) for edit in self.list_pending_edits(replica_id) if edit.rejection is None]

    def _reject(self, reasons: Mapping[int, str]) -> None:
        self._write_rejections((reason, 0, edit_id) for edit_id, reason in reasons.items())

    def _leave_undecided(self, reasons: Mapping[int, str]) -> None:
        self._write_rejections((reason, 1, edit_id) for edit_id, reason in reasons.items())

    def _write_rejections(self, reason_unknown_and_id: Iterable[tuple[str, int, int]]) -> None:
        self._conn.executemany(
            "UPDATE pending_edits SET rejection = ?, outcome_unknown = ?, upload_key = NULL WHERE edit_id = ?",
            reason_unknown_and_id,
        )

    def _with_object_id(self, edit: PendingLocalEdit) -> PendingLocalEdit:
        if edit.operation != "update" or edit.object_id is not None:
            return edit
        field_name = self._require_object_id_field(edit.replica_id, edit.layer_id)
        return replace(edit, object_id=payload_object_id(edit.payload, field_name))

    def _write_missing_object_ids(self, replica_id: str) -> None:
        """Name the feature of each update that an earlier release queued with the ID only in its payload."""
        self._conn.executemany(
            "UPDATE pending_edits SET object_id = ? WHERE edit_id = ? AND object_id IS NULL",
            [
                (self._with_object_id(edit).object_id, edit.edit_id)
                for edit in self.list_pending_edits(replica_id)
                if edit.operation == "update"
                and edit.object_id is None
                and self.object_id_field(replica_id, edit.layer_id) is not None
            ],
        )

    def next_upload(
        self,
        replica_id: str,
        *,
        queued: QueueWindow = WHOLE_QUEUE,
        conflict_handling: ReplicaConflictHandling = "lastWriteWins",
    ) -> QueuedUpload | None:
        """Return the next upload request: one whose outcome is unknown, or a new one from the queue.

        The request and its idempotency key are stored before they are returned. Until
        :meth:`settle_upload` or :meth:`release_upload` records the outcome, every call
        returns the same request, also after a restart, for as long as the server is sure
        to recognise its key. After that the edits stay in the queue with an
        ``outcome_unknown`` and are not sent.

        ``queued`` limits which edits a new request holds, and ``conflict_handling`` says what
        the server does with an edit to a feature that it has changed since the last download.

        Raises:
            HonuaReplicaSyncError: The last download did not finish, and ``manualReview`` is chosen.
        """
        require_conflict_handling(conflict_handling)
        with self._conn:
            self._conn.execute("BEGIN IMMEDIATE")
            uploads = "SELECT * FROM pending_uploads WHERE replica_id = ? ORDER BY rowid"
            for row in self._conn.execute(uploads, (replica_id,)).fetchall():
                upload = self._stored_upload(row)
                uploaded = self._uploaded_edits(upload)
                if not may_repeat_upload(int(row["created_at"]), now_ms()):
                    self._give_up_upload(upload, uploaded)
                    continue
                if conflict_handling == "manualReview":
                    self._downloads.require_finished(replica_id, uploaded)
                    if self._conflicts.is_overtaken(upload.upload_key):
                        self._withdraw_upload(upload)
                        continue
                self._conflicts.mark_sent_again(upload.upload_key)
                return upload
            self._write_missing_object_ids(replica_id)
            if conflict_handling == "manualReview":
                self._conflicts.hold_overtaken_edits(replica_id)
            self._leave_undecided(edits_behind_unknown_outcomes(self.list_pending_edits(replica_id)))
            self._reject(self._unsendable_edits(replica_id, self._waiting_edits(replica_id)))
            waiting = self._waiting_edits(replica_id)
            if queued.last_edit_id is not None:
                waiting = [edit for edit in waiting if edit.edit_id <= queued.last_edit_id]
            edits = next_upload_edits(waiting, queued.max_edits)
            if not edits:
                return None
            if conflict_handling == "manualReview":
                self._downloads.require_finished(replica_id, edits)
            return self._store_upload(edits, conflict_handling)

    def _store_upload(
        self, edits: Sequence[PendingLocalEdit], conflict_handling: ReplicaConflictHandling
    ) -> QueuedUpload:
        replica_id = edits[0].replica_id
        state = self.get_replica(replica_id)
        form = build_upload_form(
            SynchronizeReplicaOptions(
                replica_id=replica_id,
                edits=(self._layer_edits(replica_id, edits),),
                replica_server_gen=download_position(state) if state is not None else None,
                conflict_handling=conflict_handling,
            )
        )
        upload = QueuedUpload(uuid.uuid4().hex, replica_id, form, len(edits))
        self._conn.execute(
            "INSERT INTO pending_uploads (upload_key, replica_id, form_json, created_at) VALUES (?, ?, ?, ?)",
            (upload.upload_key, replica_id, json.dumps(form), now_ms()),
        )
        self._conn.executemany(
            "UPDATE pending_edits SET upload_key = ?, sent = 1 WHERE edit_id = ?",
            [(upload.upload_key, edit.edit_id) for edit in edits],
        )
        return upload

    def _stored_upload(self, row: sqlite3.Row) -> QueuedUpload:
        upload_key = str(row["upload_key"])
        (edit_count,) = self._conn.execute(
            "SELECT COUNT(*) FROM pending_edits WHERE upload_key = ?", (upload_key,)
        ).fetchone()
        return QueuedUpload(
            upload_key, str(row["replica_id"]), json.loads(row["form_json"]), int(edit_count), sent_before=True
        )

    def settle_upload(self, upload: QueuedUpload, result: SynchronizeReplicaResult) -> None:
        """Record the server's answer to *upload*: drop the applied edits, keep the others with a reason."""
        with self._conn:
            edits = self._uploaded_edits(upload)
            if self._forget_upload(upload) == 0 or not edits:
                return
            reasons = rejected_edits(edits, result)
            applied = [edit for edit in edits if edit.edit_id not in reasons]
            self._reject(reasons)
            self._conflicts.insert(upload.replica_id, with_queued_edits(result.conflicts, edits))
            self._conflicts.mark_overwritten([edit.edit_id for edit in applied])
            if not self._downloaded_since(upload):
                self._conflicts.release_later_edits([edit.edit_id for edit in applied])
            elif applied:
                self._downloads.begin(upload.replica_id)
            self._conn.executemany(
                "DELETE FROM pending_edits WHERE edit_id = ?",
                [(edit.edit_id,) for edit in applied],
            )
            new_ids = object_ids_of_adds(edits, result, reasons)
            new_global_ids = global_ids_of_adds(edits, result, reasons)
            self._apply_to_local_copy(upload, with_server_ids(applied, new_ids, new_global_ids))
            self._conflicts.close_applied(upload.replica_id, {(edit.layer_id, edit.object_id) for edit in applied})
            rejected_ids = {edit.object_id for edit in edits if edit.edit_id in reasons}
            created_ids = {
                edit.object_id: new_ids[edit.edit_id]
                for edit in applied
                if edit.edit_id in new_ids and edit.object_id is not None
            }
            self._carry_outcome_to_later_edits(edits[0], rejected_ids, created_ids)

    def _apply_to_local_copy(self, upload: QueuedUpload, applied: Sequence[PendingLocalEdit]) -> None:
        """Make the changes of the *applied* edits, which the server leaves out of the next downloads.

        A download may have arrived between the upload and its reply. Then it is not known which
        change came last, so the next download starts from the position of the upload again.
        """
        for edit in applied:
            feature = (edit.replica_id, edit.layer_id, int(edit.object_id or 0))
            stored = self.get_feature(*feature)
            if edit.operation == "delete":
                self._conn.execute(
                    "DELETE FROM features WHERE replica_id = ? AND layer_id = ? AND object_id = ?", feature
                )
            elif edit.operation == "add" or stored is not None:
                field_name = self._require_object_id_field(edit.replica_id, edit.layer_id)
                changed = feature_after(edit, stored, field_name)
                self._conn.executemany(UPSERT_FEATURE_SQL, _feature_rows(feature[:2], [changed], field_name))
        state = self.get_replica(upload.replica_id)
        sent_at = upload.form.get("replicaServerGen")
        if applied and state is not None and sent_at is not None:
            self._conn.execute(UPSERT_REPLICA_SQL, replica_params(state_at_most(state, int(sent_at))))

    def _downloaded_since(self, upload: QueuedUpload) -> bool:
        """Whether a download may have delivered changes after *upload* was built."""
        state = self.get_replica(upload.replica_id)
        if state is None:
            return False
        stated = upload.form.get("replicaServerGen")
        sent_at = None if stated is None else int(stated)
        return self._downloads.is_unfinished(upload.replica_id) or download_position(state) != sent_at

    def begin_download(self, replica_id: str) -> None:
        """Record that a download is requested, until :meth:`apply_sync_result` stores a complete one.

        The server takes a change as delivered once it has sent it, also when the reply is lost, and
        reports no conflict with it from then on.
        """
        with self._conn:
            self._downloads.begin(replica_id)

    def _uploaded_edits(self, upload: QueuedUpload) -> list[PendingLocalEdit]:
        rows = self._conn.execute(
            "SELECT * FROM pending_edits WHERE upload_key = ? ORDER BY edit_id ASC", (upload.upload_key,)
        ).fetchall()
        return [self._with_object_id(row_to_pending_edit(row)) for row in rows]

    def _give_up_upload(self, upload: QueuedUpload, edits: Iterable[PendingLocalEdit]) -> None:
        self._forget_upload(upload)
        self._leave_undecided({edit.edit_id: OUTCOME_UNKNOWN for edit in edits})

    def _withdraw_upload(self, upload: QueuedUpload) -> None:
        """Give up an upload that would repeat an edit of a changed feature, and queue its other updates again."""
        edits = self._uploaded_edits(upload)
        self._give_up_upload(upload, edits)
        self._conflicts.send_updates_again([edit.edit_id for edit in edits])

    def _carry_outcome_to_later_edits(
        self, uploaded: PendingLocalEdit, rejected_ids: set[int | None], created_ids: Mapping[int, int]
    ) -> None:
        queued = [edit for edit in self.list_pending_edits(uploaded.replica_id) if edit.layer_id == uploaded.layer_id]
        self._reject(
            {
                edit.edit_id: DEPENDS_ON_REJECTED_EDIT
                for edit in map(self._with_object_id, queued)
                if edit.rejection is None and edit.object_id is not None and edit.object_id in rejected_ids
            }
        )
        self._conn.executemany(
            "UPDATE pending_edits SET object_id = ? WHERE edit_id = ?",
            [
                (created_ids[edit.object_id], edit.edit_id)
                for edit in queued
                if edit.object_id is not None and edit.object_id in created_ids
            ],
        )

    def release_upload(self, upload: QueuedUpload) -> None:
        """Return the edits of *upload* to the queue after the server made none of its changes."""
        with self._conn:
            self._forget_upload(upload)
            self._conn.execute("UPDATE pending_edits SET upload_key = NULL WHERE upload_key = ?", (upload.upload_key,))

    def reject_upload(self, upload: QueuedUpload, reason: str) -> None:
        """Keep the edits of *upload* in the queue as rejected, with the edits that depend on them."""
        with self._conn:
            edits = self._uploaded_edits(upload)
            if self._forget_upload(upload) == 0 or not edits:
                return
            self._reject({edit.edit_id: reason for edit in edits})
            self._carry_outcome_to_later_edits(edits[0], {edit.object_id for edit in edits}, {})

    def _forget_upload(self, upload: QueuedUpload) -> int:
        return self._conn.execute(
            "DELETE FROM pending_uploads WHERE upload_key = ?", (upload.upload_key,)
        ).rowcount

    def requeue_edits(self, replica_id: str, edit_ids: Sequence[int] | None = None) -> int:
        """Send rejected edits again with the next push.

        ``None`` requeues every rejected edit except those with an ``outcome_unknown``. The
        server may have applied these, so name them once you know that it did not. When a download
        has changed the feature of such an edit, a push with ``manualReview`` still asks you to
        choose a side first.
        """
        rejected = [edit for edit in self.list_pending_edits(replica_id) if edit.rejection is not None]
        if edit_ids is None:
            requeued = {edit.edit_id for edit in rejected if not edit.outcome_unknown}
        else:
            requeued = {edit.edit_id for edit in rejected}.intersection(int(edit_id) for edit_id in edit_ids)
        with self._conn:
            self._conn.executemany(
                "UPDATE pending_edits SET rejection = NULL, outcome_unknown = 0,"
                " overtaken = overtaken AND outcome_unknown WHERE edit_id = ?",
                [(edit_id,) for edit_id in requeued],
            )
        return len(requeued)

    def clear_pending_edits(self, replica_id: str, edit_ids: Sequence[int] | None = None) -> int:
        """Discard queued edits without uploading them.

        Raises:
            HonuaReplicaSyncError: Some of the edits are in an upload whose outcome is
                unknown. Push again first, or discard the whole queue.
        """
        with self._conn:
            if edit_ids is None:
                self._conn.execute("DELETE FROM pending_uploads WHERE replica_id = ?", (replica_id,))
                return self._conn.execute("DELETE FROM pending_edits WHERE replica_id = ?", (replica_id,)).rowcount
            discarded = {int(edit_id) for edit_id in edit_ids}
            in_flight = self._conn.execute(
                "SELECT edit_id FROM pending_edits WHERE replica_id = ? AND upload_key IS NOT NULL", (replica_id,)
            ).fetchall()
            if not discarded.isdisjoint(int(row["edit_id"]) for row in in_flight):
                raise HonuaReplicaSyncError(
                    "The outcome of an upload that holds some of these edits is unknown."
                    " Push again before you discard them."
                )
            return self._conn.executemany(
                "DELETE FROM pending_edits WHERE replica_id = ? AND edit_id = ?",
                [(replica_id, edit_id) for edit_id in discarded],
            ).rowcount

    def record_conflicts(self, replica_id: str, conflicts: Sequence[ReplicaConflictRecord]) -> int:
        """Persist conflict records returned by a sync operation."""
        with self._conn:
            return self._conflicts.insert(replica_id, conflicts)

    def list_conflicts(
        self,
        replica_id: str,
        *,
        status: LocalConflictStatus | None = None,
    ) -> tuple[ReplicaConflictRecord, ...]:
        """List stored conflicts for a replica, optionally filtered by status."""
        return self._conflicts.records(replica_id, status)

    def resolve_conflict(self, replica_id: str, resolution: LocalConflictResolution) -> int:
        """Keep one side of the open conflicts of a feature, and return how many there were.

        ``keep_client`` queues the edit of this replica again, so that the next push applies
        it over the server's row. ``keep_server`` discards the edit. Later edits of the same
        feature go the same way. Both leave an edit that the server applied as it is.

        A conflict is resolved without a choice when the server applies a requeued edit.

        Raises:
            HonuaReplicaSyncError: The resolution is neither of these, ``keep_client`` is chosen before
                a download has delivered the server's side or after the edit was discarded, or
                ``keep_server`` while the server may have applied an edit since that download.
        """
        with self._conn:
            for row in self._conflicts.overtaken_uploads((replica_id, resolution.layer_id, resolution.object_id)):
                self._withdraw_upload(self._stored_upload(row))
            return self._conflicts.resolve(replica_id, resolution)

    def apply_create_replica(
        self, service_id: str, result: CreateReplicaResult, object_id_fields: Mapping[int, str]
    ) -> LocalReplicaState:
        """Atomically persist a newly created replica along with all initial snapshot layers.

        ``object_id_fields`` maps each layer ID to the ``objectIdField`` in the layer's metadata.
        """
        replica_id = result.replica_id or f"snapshot:{service_id}:{result.replica_name}"
        layer_gens = {item.layer_id: item.server_gen for item in result.layer_server_gens}
        for layer in result.layers:
            layer_gens.setdefault(layer.layer_id, layer.server_gen)
        state = LocalReplicaState(
            replica_id=replica_id,
            service_id=service_id,
            replica_name=result.replica_name,
            sync_model=result.sync_model,
            server_gen=result.server_gen,
            layer_server_gens=layer_gens,
            is_partial=result.exceeded_transfer_limit,
            replica_sr=result.replica_sr,
        )
        without_field = [layer.layer_id for layer in result.layers if layer.layer_id not in object_id_fields]
        if without_field:
            raise HonuaReplicaSyncError(f"The object ID field of these layers is not known: {without_field}.")
        all_rows = [
            row
            for layer in result.layers
            for row in _feature_rows(
                (replica_id, layer.layer_id),
                located_features(layer.features, layer.spatial_reference or replica_reference(state)),
                object_id_fields[layer.layer_id],
            )
        ]
        with self._conn:
            self._conn.execute(UPSERT_REPLICA_SQL, replica_params(state))
            self._write_object_id_fields(replica_id, object_id_fields)
            if all_rows:
                self._conn.executemany(UPSERT_FEATURE_SQL, all_rows)
        return self.get_replica(replica_id) or state

    @contextmanager
    def _download(self, replica_id: str, downloaded: Collection[tuple[int, int]]) -> Iterator[None]:
        """Store the *downloaded* features in one transaction, with a conflict for each queued edit of a changed one."""
        with self._conn:
            self._write_missing_object_ids(replica_id)
            rows_before = self._conflicts.rows_of_queued_edits(replica_id)
            yield
            self._conflicts.record_overtaken_edits(replica_id, rows_before, downloaded)

    def apply_sync_result(self, result: SynchronizeReplicaResult) -> LocalReplicaState | None:
        """Atomically apply downloaded edits, conflicts, and download generation cursors.

        The cursors advance only when the server has delivered every change up to them.
        A failed sync changes nothing. A partial one stores its rows and keeps the cursors,
        so the next download starts from the same position. A complete one that states
        ``full_resync_required`` replaces every stored feature of the replica. Queued edits stay.
        A downloaded change to a feature with a queued edit is recorded as a conflict.
        """
        if not result.replica_id:
            return None
        existing = self._require_replica(result.replica_id)
        if not result.success:
            return existing
        if result.sync_direction != "upload":
            for change in result.edits:
                validate_layer_changes(change)
        next_state = replace(state_after(existing, result), updated_at=now_ms())
        downloaded = self._downloaded_features(result.replica_id, result)
        with self._download(result.replica_id, downloaded):
            if is_complete_copy(result):
                self._conn.execute("DELETE FROM features WHERE replica_id = ?", (result.replica_id,))
            for change in result.edits:
                features = located_features(
                    (*change.add_features, *change.update_features),
                    change.spatial_reference or replica_reference(existing),
                )
                if features:
                    field_name = self._require_object_id_field(result.replica_id, change.layer_id)
                    self._conn.executemany(
                        UPSERT_FEATURE_SQL, _feature_rows((result.replica_id, change.layer_id), features, field_name)
                    )
                if change.delete_ids:
                    self._conn.executemany(
                        "DELETE FROM features WHERE replica_id = ? AND layer_id = ? AND object_id = ?",
                        [(result.replica_id, change.layer_id, int(oid)) for oid in change.delete_ids],
                    )
            self._conflicts.insert(result.replica_id, result.conflicts)
            if result.conflicts:
                self._conflicts.queue_withheld_edits(result.replica_id, result.conflicts)
            self._conflicts.record_server_rows(result.replica_id, None if moves_position(result) else downloaded)
            self._conn.execute(UPSERT_REPLICA_SQL, replica_params(next_state))
            if moves_position(result):
                self._downloads.finish(result.replica_id)
        return self.get_replica(result.replica_id) or next_state

    def _downloaded_features(self, replica_id: str, result: SynchronizeReplicaResult) -> set[tuple[int, int]]:
        """Return the ``(layer_id, object_id)`` of each feature that *result* changes or deletes."""
        downloaded = {(change.layer_id, int(object_id)) for change in result.edits for object_id in change.delete_ids}
        for change in result.edits:
            features = (*change.add_features, *change.update_features)
            if features:
                field_name = self._require_object_id_field(replica_id, change.layer_id)
                parts = (extract_feature_parts(feature, field_name) for feature in features)
                downloaded.update((change.layer_id, object_id) for object_id, *_ in parts)
        return downloaded

    def apply_replica_page(self, replica_id: str, layer_id: int, page: ReplicaPageResponse) -> LocalReplicaState:
        """Atomically persist a gRPC ``DownloadReplicaPageResponse`` and advance its resumable token."""
        existing = self._require_replica(replica_id)
        with self._download(replica_id, _features_of_pages(layer_id, [page])):
            self._write_replica_page(existing, layer_id, page)
        return self.get_replica(replica_id) or existing

    def replace_with_replica_pages(
        self, replica_id: str, layer_id: int, pages: Sequence[ReplicaPageResponse]
    ) -> LocalReplicaState:
        """Atomically replace the stored features of a layer with the complete copy in *pages*. Queued edits stay."""
        existing = self._require_replica(replica_id)
        with self._download(replica_id, _features_of_pages(layer_id, pages)):
            self._conn.execute("DELETE FROM features WHERE replica_id = ? AND layer_id = ?", (replica_id, layer_id))
            self._conn.execute(
                "UPDATE replicas SET checkpoint = NULL, page_token = NULL WHERE replica_id = ?", (replica_id,)
            )
            for page in pages:
                self._write_replica_page(existing, layer_id, page)
        return self.get_replica(replica_id) or existing

    def _require_replica(self, replica_id: str) -> LocalReplicaState:
        existing = self.get_replica(replica_id)
        if existing is None:
            raise HonuaReplicaSyncError(f"Replica {replica_id!r} is not initialized in LocalReplicaStore.")
        return existing

    def _write_replica_page(self, replica: LocalReplicaState, layer_id: int, page: ReplicaPageResponse) -> None:
        reference = page.spatial_reference or replica_reference(replica)
        self._conn.executemany(
            UPSERT_FEATURE_SQL,
            [
                (
                    replica.replica_id,
                    layer_id,
                    feat.object_id,
                    feat.global_id,
                    dumps_json(feat.attributes),
                    dumps_json(geometry) if geometry is not None else None,
                )
                for feat in page.upserts
                for geometry in (located_geometry(feat.geometry, reference),)
            ],
        )
        self._conn.executemany(
            "DELETE FROM features WHERE replica_id = ? AND layer_id = ? AND object_id = ?",
            [(replica.replica_id, layer_id, int(oid)) for oid in page.deleted_object_ids],
        )
        self._conn.execute(
            "UPDATE replicas SET checkpoint = COALESCE(?, checkpoint), page_token = ?, updated_at = ?"
            " WHERE replica_id = ?",
            (page.checkpoint, page.next_page_token, now_ms(), replica.replica_id),
        )
