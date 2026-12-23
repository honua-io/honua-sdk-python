"""Zero-dependency SQLite-backed offline replica store."""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from ._replica_store_schema import (
    INSERT_CONFLICT_SQL,
    UPSERT_FEATURE_SQL,
    UPSERT_REPLICA_SQL,
    VALID_EDIT_OPS,
    dumps_json,
    extract_feature_parts,
    now_ms,
    prepare_schema,
    row_to_conflict,
    row_to_feature,
    row_to_pending_edit,
    row_to_replica_state,
)
from ._replica_sync_models import (
    CreateReplicaResult,
    HonuaReplicaSyncError,
    LocalConflictResolution,
    LocalConflictStatus,
    LocalEditDraft,
    LocalFeatureRecord,
    LocalReplicaState,
    PendingLocalEdit,
    ReplicaConflictRecord,
    ReplicaLayerEdits,
    ReplicaPageResponse,
    SynchronizeReplicaResult,
)
from ._replica_uploads import QueuedUpload, build_layer_edits, build_upload_form, next_upload_edits


def _replica_params(state: LocalReplicaState) -> tuple[Any, ...]:
    updated_at = state.updated_at or now_ms()
    gens_json = json.dumps({str(k): int(v) for k, v in state.layer_server_gens.items()}, separators=(",", ":"))
    return (
        state.replica_id,
        state.service_id,
        state.replica_name,
        state.sync_model,
        state.server_gen,
        state.checkpoint,
        state.page_token,
        gens_json,
        updated_at,
    )


def _feature_rows(
    replica_id: str,
    layer_id: int,
    features: Sequence[Mapping[str, Any]],
) -> list[tuple[Any, ...]]:
    return [
        (
            replica_id,
            layer_id,
            oid,
            global_id,
            dumps_json(attrs),
            dumps_json(geom) if geom is not None else None,
        )
        for oid, attrs, geom, global_id in (extract_feature_parts(feat) for feat in features)
    ]


def _conflict_rows(replica_id: str, conflicts: Sequence[ReplicaConflictRecord]) -> list[tuple[Any, ...]]:
    return [
        (
            replica_id,
            item.layer_id,
            item.object_id,
            str(item.conflict_type),
            1 if item.applied else 0,
            item.edit_index,
            item.conflict_id,
            item.status,
            item.resolution,
            dumps_json(item.details),
        )
        for item in conflicts
    ]


class LocalReplicaStore:
    """SQLite-backed offline store for replica features, pending edits, conflicts, and sync tokens."""

    def __init__(self, path: str | Path = ":memory:") -> None:
        self._path = str(path)
        self._conn = sqlite3.connect(self._path)
        self._conn.row_factory = sqlite3.Row
        if self._path != ":memory:":
            self._conn.execute("PRAGMA journal_mode=WAL")
        prepare_schema(self._conn)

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
            self._conn.execute(UPSERT_REPLICA_SQL, _replica_params(state))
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
            self._conn.execute("DELETE FROM pending_edits WHERE replica_id = ?", (replica_id,))
            self._conn.execute("DELETE FROM pending_uploads WHERE replica_id = ?", (replica_id,))
            self._conn.execute("DELETE FROM conflicts WHERE replica_id = ?", (replica_id,))
            self._conn.execute("DELETE FROM replicas WHERE replica_id = ?", (replica_id,))

    def upsert_features(self, replica_id: str, layer_id: int, features: Sequence[Mapping[str, Any]]) -> int:
        """Insert or replace cached features for a replica layer."""
        rows = _feature_rows(replica_id, layer_id, features)
        if not rows:
            return 0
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
        """Enqueue a local offline add, update, or delete for the next upload sync."""
        if edit.operation not in VALID_EDIT_OPS:
            raise HonuaReplicaSyncError(f"Unsupported local edit operation: {edit.operation!r}.")
        created_at = now_ms()
        payload_json = dumps_json(edit.payload) if edit.payload is not None else None
        with self._conn:
            cursor = self._conn.execute(
                """
                INSERT INTO pending_edits (replica_id, layer_id, operation, object_id, payload_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (replica_id, edit.layer_id, edit.operation, edit.object_id, payload_json, created_at),
            )
            edit_id = int(cursor.lastrowid or 0)
        return PendingLocalEdit(
            edit_id=edit_id,
            replica_id=replica_id,
            layer_id=edit.layer_id,
            operation=edit.operation,
            object_id=edit.object_id,
            payload=dict(edit.payload) if edit.payload is not None else None,
            created_at=created_at,
        )

    def list_pending_edits(self, replica_id: str) -> tuple[PendingLocalEdit, ...]:
        """List queued offline edits for a replica in FIFO order."""
        rows = self._conn.execute(
            "SELECT * FROM pending_edits WHERE replica_id = ? ORDER BY edit_id ASC",
            (replica_id,),
        ).fetchall()
        return tuple(row_to_pending_edit(row) for row in rows)

    def build_pending_layer_edits(self, replica_id: str) -> tuple[ReplicaLayerEdits, ...]:
        """Group the queued edits into the requests that upload them, in the order they are sent."""
        remaining = self.list_pending_edits(replica_id)
        requests: list[ReplicaLayerEdits] = []
        while batch := next_upload_edits(remaining):
            requests.append(build_layer_edits(batch))
            sent = {edit.edit_id for edit in batch}
            remaining = tuple(edit for edit in remaining if edit.edit_id not in sent)
        return tuple(requests)

    def next_upload(self, replica_id: str, *, last_edit_id: int | None = None) -> QueuedUpload | None:
        """Return the next upload request: one whose outcome is unknown, or a new one from the queue.

        The request and its idempotency key are stored before they are returned. Until
        :meth:`settle_upload` or :meth:`release_upload` records the outcome, every call
        returns the same request, also after a restart. ``last_edit_id`` leaves edits
        that were queued after it for a later upload.
        """
        with self._conn:
            self._conn.execute("BEGIN IMMEDIATE")
            row = self._conn.execute(
                "SELECT * FROM pending_uploads WHERE replica_id = ? ORDER BY rowid LIMIT 1", (replica_id,)
            ).fetchone()
            if row is not None:
                return QueuedUpload(str(row["upload_key"]), replica_id, json.loads(row["form_json"]))
            pending = self.list_pending_edits(replica_id)
            edits = next_upload_edits(
                [edit for edit in pending if last_edit_id is None or edit.edit_id <= last_edit_id]
            )
            if not edits:
                return None
            state = self.get_replica(replica_id)
            form = build_upload_form(replica_id, edits, state.server_gen if state is not None else None)
            upload = QueuedUpload(uuid.uuid4().hex, replica_id, form)
            self._conn.execute(
                "INSERT INTO pending_uploads (upload_key, replica_id, form_json, created_at) VALUES (?, ?, ?, ?)",
                (upload.upload_key, replica_id, json.dumps(form), now_ms()),
            )
            self._conn.executemany(
                "UPDATE pending_edits SET upload_key = ? WHERE edit_id = ?",
                [(upload.upload_key, edit.edit_id) for edit in edits],
            )
        return upload

    def settle_upload(self, upload: QueuedUpload, result: SynchronizeReplicaResult) -> None:
        """Record the server's answer to *upload* and drop its edits from the queue."""
        conflict_rows = _conflict_rows(upload.replica_id, result.conflicts)
        with self._conn:
            if self._forget_upload(upload) == 0:
                return
            self._conn.execute("DELETE FROM pending_edits WHERE upload_key = ?", (upload.upload_key,))
            self._conn.executemany(INSERT_CONFLICT_SQL, conflict_rows)

    def release_upload(self, upload: QueuedUpload) -> None:
        """Return the edits of *upload* to the queue after the server made none of its changes."""
        with self._conn:
            self._forget_upload(upload)
            self._conn.execute("UPDATE pending_edits SET upload_key = NULL WHERE upload_key = ?", (upload.upload_key,))

    def _forget_upload(self, upload: QueuedUpload) -> int:
        return self._conn.execute(
            "DELETE FROM pending_uploads WHERE upload_key = ?", (upload.upload_key,)
        ).rowcount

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
        rows = _conflict_rows(replica_id, conflicts)
        if not rows:
            return 0
        with self._conn:
            self._conn.executemany(INSERT_CONFLICT_SQL, rows)
        return len(rows)

    def list_conflicts(
        self,
        replica_id: str,
        *,
        status: LocalConflictStatus | None = None,
    ) -> tuple[ReplicaConflictRecord, ...]:
        """List stored conflicts for a replica, optionally filtered by status."""
        if status is None:
            rows = self._conn.execute(
                "SELECT * FROM conflicts WHERE replica_id = ? ORDER BY id ASC",
                (replica_id,),
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT * FROM conflicts WHERE replica_id = ? AND status = ? ORDER BY id ASC",
                (replica_id, status),
            ).fetchall()
        return tuple(row_to_conflict(row) for row in rows)

    def resolve_conflict(self, replica_id: str, resolution: LocalConflictResolution) -> int:
        """Mark stored conflicts for a feature as resolved."""
        with self._conn:
            cursor = self._conn.execute(
                """
                UPDATE conflicts
                SET status = 'resolved', resolution = ?
                WHERE replica_id = ? AND layer_id = ? AND object_id = ?
                """,
                (resolution.resolution, replica_id, resolution.layer_id, resolution.object_id),
            )
        return cursor.rowcount

    def apply_create_replica(self, service_id: str, result: CreateReplicaResult) -> LocalReplicaState:
        """Atomically persist a newly created replica along with all initial snapshot layers."""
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
        )
        all_rows = [row for layer in result.layers for row in _feature_rows(replica_id, layer.layer_id, layer.features)]
        with self._conn:
            self._conn.execute(UPSERT_REPLICA_SQL, _replica_params(state))
            if all_rows:
                self._conn.executemany(UPSERT_FEATURE_SQL, all_rows)
        return self.get_replica(replica_id) or state

    def apply_sync_result(self, result: SynchronizeReplicaResult) -> LocalReplicaState | None:
        """Atomically apply downloaded edits, conflicts, and download generation cursors."""
        if not result.replica_id:
            return None
        existing = self.get_replica(result.replica_id)
        if existing is None:
            raise HonuaReplicaSyncError(f"Replica {result.replica_id!r} is not initialized in LocalReplicaStore.")
        advance_cursors = result.sync_direction != "upload"
        merged_gens = dict(existing.layer_server_gens)
        if advance_cursors:
            for item in result.layer_server_gens:
                merged_gens[item.layer_id] = item.server_gen
        next_gen = result.server_gen if (advance_cursors and result.server_gen is not None) else existing.server_gen
        next_state = LocalReplicaState(
            replica_id=existing.replica_id,
            service_id=existing.service_id,
            replica_name=existing.replica_name,
            sync_model=existing.sync_model,
            server_gen=next_gen,
            checkpoint=existing.checkpoint,
            page_token=existing.page_token,
            layer_server_gens=merged_gens,
        )
        conflict_rows = _conflict_rows(result.replica_id, result.conflicts)
        with self._conn:
            for change in result.edits:
                upserts = _feature_rows(
                    result.replica_id, change.layer_id, (*change.add_features, *change.update_features)
                )
                if upserts:
                    self._conn.executemany(UPSERT_FEATURE_SQL, upserts)
                if change.delete_ids:
                    self._conn.executemany(
                        "DELETE FROM features WHERE replica_id = ? AND layer_id = ? AND object_id = ?",
                        [(result.replica_id, change.layer_id, int(oid)) for oid in change.delete_ids],
                    )
            if conflict_rows:
                self._conn.executemany(INSERT_CONFLICT_SQL, conflict_rows)
            self._conn.execute(UPSERT_REPLICA_SQL, _replica_params(next_state))
        return self.get_replica(result.replica_id) or next_state

    def apply_replica_page(self, replica_id: str, layer_id: int, page: ReplicaPageResponse) -> LocalReplicaState:
        """Atomically persist a gRPC ``DownloadReplicaPageResponse`` and advance its resumable token."""
        existing = self.get_replica(replica_id)
        if existing is None:
            raise HonuaReplicaSyncError(f"Replica {replica_id!r} is not initialized in LocalReplicaStore.")
        upsert_rows = [
            (
                replica_id,
                layer_id,
                feat.object_id,
                feat.global_id,
                dumps_json(feat.attributes),
                dumps_json(feat.geometry) if feat.geometry is not None else None,
            )
            for feat in page.upserts
        ]
        next_checkpoint = page.checkpoint if page.checkpoint is not None else existing.checkpoint
        with self._conn:
            if upsert_rows:
                self._conn.executemany(UPSERT_FEATURE_SQL, upsert_rows)
            if page.deleted_object_ids:
                self._conn.executemany(
                    "DELETE FROM features WHERE replica_id = ? AND layer_id = ? AND object_id = ?",
                    [(replica_id, layer_id, int(oid)) for oid in page.deleted_object_ids],
                )
            self._conn.execute(
                "UPDATE replicas SET checkpoint = ?, page_token = ?, updated_at = ? WHERE replica_id = ?",
                (next_checkpoint, page.next_page_token, now_ms(), replica_id),
            )
        return self.get_replica(replica_id) or existing
