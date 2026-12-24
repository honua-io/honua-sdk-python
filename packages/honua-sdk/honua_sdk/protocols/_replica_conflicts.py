"""How a conflict carries the edit of the replica and the row of the server until one of them is chosen."""

from __future__ import annotations

import sqlite3
from collections.abc import Collection, Mapping, Sequence
from dataclasses import replace
from typing import Any, get_args

from ._replica_edit_rules import DEPENDS_ON_REJECTED_EDIT, conflicting_edit
from ._replica_store_schema import (
    INSERT_CONFLICT_SQL,
    INSERT_PENDING_EDIT_SQL,
    dumps_json,
    loads_json,
    now_ms,
    row_to_conflict,
    row_to_pending_edit,
)
from ._replica_sync_models import (
    HonuaReplicaSyncError,
    LocalConflictChoice,
    LocalConflictResolution,
    LocalConflictStatus,
    LocalEditDraft,
    PendingLocalEdit,
    ReplicaConflictRecord,
    ReplicaLayerEdits,
)

_WITHHELD_BY_SERVER = "The server kept its own version of the feature."
_DISCARD_EDITS_SQL = """
DELETE FROM pending_edits
WHERE replica_id = ? AND layer_id = ? AND object_id = ?
"""
_HOLD_QUEUED_EDITS_SQL = """
UPDATE pending_edits SET rejection = ?
WHERE replica_id = ? AND layer_id = ? AND object_id = ? AND rejection IS NULL AND upload_key IS NULL
"""
_REQUEUE_REJECTED_EDITS_SQL = """
UPDATE pending_edits SET rejection = NULL, outcome_unknown = 0, overtaken = 0,
    sent = CASE WHEN upload_key IS NULL THEN 0 ELSE sent END
WHERE replica_id = ? AND layer_id = ? AND object_id = ?
"""
_OVERTAKEN = "The server changed the feature after this edit was queued."
_ROWS_OF_QUEUED_EDITS_SQL = """
SELECT layer_id, object_id, attributes_json, geometry_json
FROM pending_edits LEFT JOIN features USING (replica_id, layer_id, object_id)
WHERE replica_id = ? AND object_id >= 0
GROUP BY layer_id, object_id HAVING SUM(operation = 'add') = 0
"""
_FEATURES_OF_SENT_EDITS_SQL = """
SELECT DISTINCT layer_id, object_id FROM pending_edits WHERE replica_id = ? AND sent = 1
"""
_OVERTAKEN_UPLOADS_SQL = """
SELECT * FROM pending_uploads WHERE upload_key IN (
    SELECT upload_key FROM pending_edits
    WHERE replica_id = ? AND layer_id = ? AND object_id = ? AND upload_key IS NOT NULL AND sent = 0
)
"""
_MARK_OVERTAKEN_SQL = """
UPDATE pending_edits SET overtaken = 1, sent = 0
WHERE replica_id = ? AND layer_id = ? AND object_id = ?
"""
_HOLD_OVERTAKEN_EDITS_SQL = """
UPDATE pending_edits SET rejection = CASE overtaken WHEN 1 THEN ? ELSE ? END
WHERE replica_id = ? AND rejection IS NULL AND upload_key IS NULL AND (layer_id, object_id) IN (
    SELECT layer_id, object_id FROM pending_edits WHERE replica_id = ? AND overtaken = 1 AND rejection IS NULL
)
"""
_OVERTAKEN_FEATURES_IN_QUEUE_SQL = """
SELECT DISTINCT layer_id, object_id FROM pending_edits
WHERE replica_id = ? AND overtaken = 1 AND rejection IS NULL AND upload_key IS NULL
"""
_CLEAR_OVERTAKEN_SQL = """
UPDATE pending_edits SET overtaken = 0 WHERE (replica_id, layer_id, object_id) IN (
    SELECT replica_id, layer_id, object_id FROM pending_edits WHERE edit_id = ?
)
"""
_MARK_OVERWRITTEN_SQL = """
UPDATE conflicts SET applied = 1
WHERE status = 'open' AND applied = 0 AND (replica_id, layer_id, object_id) IN (
    SELECT replica_id, layer_id, object_id FROM pending_edits WHERE edit_id = ? AND overtaken = 1
)
"""
_SEND_UPDATES_AGAIN_SQL = """
UPDATE pending_edits SET rejection = NULL, outcome_unknown = 0
WHERE edit_id = ? AND operation = 'update' AND overtaken = 0
"""
_FOUND_BY_DOWNLOAD = -1
_REPLACE_FOUND_BY_DOWNLOAD_SQL = """
DELETE FROM conflicts
WHERE replica_id = ? AND layer_id = ? AND object_id = ? AND edit_index = ? AND status = 'open' AND applied = 0
"""
#: The conflict types of the server, by the operation of the edit and whether the server deleted the feature.
_CONFLICT_TYPES = {("update", False): 0, ("delete", False): 2, ("update", True): 3, ("delete", True): 7}

StoredRow = tuple[dict[str, Any], dict[str, Any] | None]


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


class ConflictTable:
    """The conflicts of a store. Every method runs inside the transaction of its caller."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._conn = connection

    def insert(self, replica_id: str, conflicts: Sequence[ReplicaConflictRecord]) -> int:
        """Add conflict records and return how many there were.

        One that the server reports takes the place of the one that a download opened for the same edit.
        """
        self._conn.executemany(
            _REPLACE_FOUND_BY_DOWNLOAD_SQL,
            [(replica_id, conflict.layer_id, conflict.object_id, _FOUND_BY_DOWNLOAD) for conflict in conflicts],
        )
        self._conn.executemany(INSERT_CONFLICT_SQL, [_conflict_row(replica_id, conflict) for conflict in conflicts])
        return len(conflicts)

    def records(self, replica_id: str, status: LocalConflictStatus | None) -> tuple[ReplicaConflictRecord, ...]:
        """Return the conflicts of a replica in the order they were recorded."""
        rows = self._conn.execute(
            "SELECT * FROM conflicts WHERE replica_id = ? AND status = COALESCE(?, status) ORDER BY id ASC",
            (replica_id, status),
        ).fetchall()
        return tuple(row_to_conflict(row) for row in rows)

    def record_server_rows(self, replica_id: str, downloaded: Collection[tuple[int, int]] | None) -> None:
        """Copy the stored row of each downloaded ``(layer_id, object_id)`` to its open conflicts.

        ``None`` stands for every feature. A feature without a stored row is deleted at the server.
        """
        for conflict in self.records(replica_id, "open"):
            feature = (conflict.layer_id, conflict.object_id)
            if conflict.applied or (downloaded is not None and feature not in downloaded):
                continue
            row = self._conn.execute(
                "SELECT attributes_json, geometry_json FROM features"
                " WHERE replica_id = ? AND layer_id = ? AND object_id = ?",
                (replica_id, *feature),
            ).fetchone()
            self._conn.execute(
                "UPDATE conflicts SET server_attributes_json = ?, server_geometry_json = ?, server_deleted = ?"
                " WHERE replica_id = ? AND layer_id = ? AND object_id = ? AND status = 'open' AND applied = 0",
                (*(tuple(row) if row is not None else (None, None)), int(row is None), replica_id, *feature),
            )

    def resolve(self, replica_id: str, resolution: LocalConflictResolution) -> int:
        """Keep the chosen side of the open conflicts of a feature and return how many there were."""
        if resolution.resolution not in get_args(LocalConflictChoice):
            raise HonuaReplicaSyncError(
                f"Unknown resolution {resolution.resolution!r}. Choose 'keep_client' or 'keep_server'."
            )
        feature = (replica_id, resolution.layer_id, resolution.object_id)
        withheld = [
            conflict
            for conflict in self.records(replica_id, "open")
            if (conflict.layer_id, conflict.object_id) == feature[1:] and not conflict.applied
        ]
        if withheld and resolution.resolution == "keep_client":
            self._requeue(feature, withheld)
        elif withheld:
            self._discard(feature)
        return self._conn.execute(
            "UPDATE conflicts SET status = 'resolved', resolution = ?"
            " WHERE replica_id = ? AND layer_id = ? AND object_id = ? AND status = 'open'",
            (resolution.resolution, *feature),
        ).rowcount

    def _requeue(self, feature: tuple[str, int, int], withheld: Sequence[ReplicaConflictRecord]) -> None:
        if any(conflict.server_deleted is None for conflict in withheld):
            raise HonuaReplicaSyncError(
                "The server's version of this feature is not downloaded yet, so the server would refuse the edit"
                " again. Call pull_changes() first."
            )
        self._conn.execute(_REQUEUE_REJECTED_EDITS_SQL, feature)
        if not any(edit["rejection"] is None for edit in self._queued_edits(feature)):
            raise HonuaReplicaSyncError(
                "The edit of this conflict is no longer in the queue. Queue it again, or choose 'keep_server'."
            )

    def _discard(self, feature: tuple[str, int, int]) -> None:
        if any(edit["upload_key"] is not None for edit in self._queued_edits(feature)):
            raise HonuaReplicaSyncError(
                "The outcome of an upload that holds an edit of this feature is unknown."
                " Push again before you keep the server's version."
            )
        self._conn.execute(_DISCARD_EDITS_SQL, feature)

    def _queued_edits(self, feature: tuple[str, int, int]) -> list[sqlite3.Row]:
        return self._conn.execute(
            "SELECT * FROM pending_edits WHERE replica_id = ? AND layer_id = ? AND object_id = ? ORDER BY edit_id",
            feature,
        ).fetchall()

    def queue_withheld_edits(self, replica_id: str, conflicts: Sequence[ReplicaConflictRecord]) -> None:
        """Put the edits of a request that did not come from the queue into it, where they wait for a choice.

        The edits of the same features that are in the queue already wait with them.
        """
        withheld = [
            (conflict, edit)
            for conflict in conflicts
            if not conflict.applied and (edit := conflict.client_edit) is not None and edit.operation != "add"
        ]
        self._conn.executemany(
            _HOLD_QUEUED_EDITS_SQL,
            [(DEPENDS_ON_REJECTED_EDIT, replica_id, conflict.layer_id, conflict.object_id) for conflict, _ in withheld],
        )
        self._conn.executemany(
            INSERT_PENDING_EDIT_SQL,
            [
                (
                    replica_id,
                    conflict.layer_id,
                    edit.operation,
                    conflict.object_id,
                    _optional_json(edit.payload),
                    now_ms(),
                    _WITHHELD_BY_SERVER,
                )
                for conflict, edit in withheld
            ],
        )

    def rows_of_queued_edits(self, replica_id: str) -> dict[tuple[int, int], StoredRow | None]:
        """Return the stored attributes and geometry of each ``(layer_id, object_id)`` that a queued edit changes."""
        return {
            (int(row["layer_id"]), int(row["object_id"])): _stored_row(row)
            for row in self._conn.execute(_ROWS_OF_QUEUED_EDITS_SQL, (replica_id,)).fetchall()
        }

    def record_overtaken_edits(
        self,
        replica_id: str,
        rows_before: Mapping[tuple[int, int], StoredRow | None],
        downloaded: Collection[tuple[int, int]],
    ) -> None:
        """Open a conflict for each queued edit whose feature differs from *rows_before*.

        The server does not find this conflict in a later upload, because it counts only the
        changes that it has not delivered yet. A *downloaded* feature with an edit that was sent
        counts as changed even if its row is the same: the server may have applied the edit, and
        another user may have undone it.
        """
        rows = self.rows_of_queued_edits(replica_id)
        sent = {tuple(row) for row in self._conn.execute(_FEATURES_OF_SENT_EDITS_SQL, (replica_id,))}
        changed = [
            feature
            for feature, row in rows_before.items()
            if rows.get(feature) != row or (feature in sent and feature in downloaded)
        ]
        self._conn.executemany(_MARK_OVERTAKEN_SQL, [(replica_id, *feature) for feature in changed])
        self._open_conflicts(replica_id, changed, rows)
        self.record_server_rows(replica_id, changed)

    def _open_conflicts(
        self, replica_id: str, features: Sequence[tuple[int, int]], rows: Mapping[tuple[int, int], StoredRow | None]
    ) -> None:
        """Open a conflict for each of *features* that has no undecided one."""
        undecided = {
            (conflict.layer_id, conflict.object_id)
            for conflict in self.records(replica_id, "open")
            if not conflict.applied
        }
        conflicts = [
            self._overtaking_conflict((replica_id, *feature), rows.get(feature))
            for feature in features
            if feature not in undecided
        ]
        self.insert(replica_id, conflicts)

    def _overtaking_conflict(self, feature: tuple[str, int, int], row: StoredRow | None) -> ReplicaConflictRecord:
        edit = row_to_pending_edit(self._queued_edits(feature)[0])
        return ReplicaConflictRecord(
            layer_id=edit.layer_id,
            object_id=feature[2],
            conflict_type=_CONFLICT_TYPES[edit.operation, row is None],
            edit_index=_FOUND_BY_DOWNLOAD,
            client_edit=LocalEditDraft(edit.layer_id, edit.operation, edit.object_id, edit.payload),
        )

    def hold_overtaken_edits(self, replica_id: str) -> None:
        """Keep each edit of a feature that a download changed in the queue until one side is chosen.

        A feature whose conflict is decided already gets a new one, because its edit could not leave
        the queue without a choice. The next download delivers the server's side of it.
        """
        found = self._conn.execute(_OVERTAKEN_FEATURES_IN_QUEUE_SQL, (replica_id,)).fetchall()
        features = [(int(row["layer_id"]), int(row["object_id"])) for row in found]
        self._open_conflicts(replica_id, features, self.rows_of_queued_edits(replica_id))
        self._conn.execute(_HOLD_OVERTAKEN_EDITS_SQL, (_OVERTAKEN, DEPENDS_ON_REJECTED_EDIT, replica_id, replica_id))

    def is_overtaken(self, upload_key: str) -> bool:
        """Whether an upload holds an edit of a feature that a download has changed since it was sent."""
        found = self._conn.execute(
            "SELECT 1 FROM pending_edits WHERE upload_key = ? AND sent = 0 LIMIT 1", (upload_key,)
        )
        return found.fetchone() is not None

    def overtaken_uploads(self, feature: tuple[str, int, int]) -> list[sqlite3.Row]:
        """Return the stored uploads with an edit of *feature*, which a download has changed since."""
        return self._conn.execute(_OVERTAKEN_UPLOADS_SQL, feature).fetchall()

    def send_updates_again(self, edit_ids: Collection[int]) -> None:
        """Queue the updates among *edit_ids* again, which changes nothing if the server has applied them.

        Those of a feature that a download has changed keep waiting for a choice.
        """
        self._conn.executemany(_SEND_UPDATES_AGAIN_SQL, [(edit_id,) for edit_id in edit_ids])

    def mark_overwritten(self, edit_ids: Collection[int]) -> None:
        """Record that the server applied these edits over the change that a download had delivered."""
        self._conn.executemany(_MARK_OVERWRITTEN_SQL, [(edit_id,) for edit_id in edit_ids])

    def release_later_edits(self, edit_ids: Collection[int]) -> None:
        """Let the later edits of the same features go out, because these edits replaced the change of the server."""
        self._conn.executemany(_CLEAR_OVERTAKEN_SQL, [(edit_id,) for edit_id in edit_ids])

    def is_undecided(self, feature: tuple[str, int, int]) -> bool:
        """Whether an edit of the feature waits in the queue until one side of a conflict is chosen."""
        conflict = self._conn.execute(
            "SELECT 1 FROM conflicts"
            " WHERE replica_id = ? AND layer_id = ? AND object_id = ? AND status = 'open' AND applied = 0",
            feature,
        ).fetchone()
        return conflict is not None and any(
            edit["rejection"] is not None and not edit["outcome_unknown"] for edit in self._queued_edits(feature)
        )

    def close_applied(self, replica_id: str, features: Collection[tuple[int, int | None]]) -> None:
        """Resolve the conflicts of each ``(layer_id, object_id)`` whose edit the server has applied after all."""
        self._conn.executemany(
            "UPDATE conflicts SET status = 'resolved', resolution = 'keep_client'"
            " WHERE replica_id = ? AND layer_id = ? AND object_id = ? AND status = 'open' AND applied = 0",
            [(replica_id, *feature) for feature in features],
        )


def _stored_row(row: sqlite3.Row) -> StoredRow | None:
    if row["attributes_json"] is None:
        return None
    geometry = row["geometry_json"]
    return loads_json(row["attributes_json"]), None if geometry is None else loads_json(geometry)


def _optional_json(value: object) -> str | None:
    return dumps_json(value) if isinstance(value, Mapping) else None


def _conflict_row(replica_id: str, conflict: ReplicaConflictRecord) -> tuple[object, ...]:
    edit = conflict.client_edit
    server = conflict.server_feature or {}
    return (
        replica_id,
        conflict.layer_id,
        conflict.object_id,
        str(conflict.conflict_type),
        int(conflict.applied),
        conflict.edit_index,
        conflict.conflict_id,
        conflict.status,
        conflict.resolution,
        dumps_json(conflict.details),
        edit.operation if edit is not None else None,
        _optional_json(edit.payload) if edit is not None else None,
        _optional_json(server.get("attributes")),
        _optional_json(server.get("geometry")),
        None if conflict.server_deleted is None else int(conflict.server_deleted),
    )
