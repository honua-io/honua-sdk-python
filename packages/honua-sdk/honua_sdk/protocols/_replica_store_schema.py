"""SQLite schema, binary-safe JSON encoding, and row mapping helpers for ``LocalReplicaStore``."""

from __future__ import annotations

import base64
import json
import os
import sqlite3
import time
from collections.abc import Mapping
from typing import Any

from ._replica_edit_rules import payload_object_id
from ._replica_sync_models import (
    UNRECORDED_REPLICA_SR,
    HonuaReplicaSyncError,
    LocalConflictStatus,
    LocalEditDraft,
    LocalFeatureRecord,
    LocalReplicaState,
    PendingLocalEdit,
    ReplicaConflictRecord,
)

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS replicas (
    replica_id TEXT PRIMARY KEY,
    service_id TEXT NOT NULL,
    replica_name TEXT NOT NULL,
    sync_model TEXT NOT NULL,
    server_gen INTEGER,
    checkpoint TEXT,
    page_token TEXT,
    layer_server_gens_json TEXT NOT NULL,
    updated_at INTEGER NOT NULL,
    is_partial INTEGER NOT NULL DEFAULT 0,
    download_unfinished INTEGER NOT NULL DEFAULT 0,
    replica_sr INTEGER
);

CREATE TABLE IF NOT EXISTS replica_layers (
    replica_id TEXT NOT NULL,
    layer_id INTEGER NOT NULL,
    object_id_field TEXT NOT NULL,
    PRIMARY KEY (replica_id, layer_id)
);

CREATE TABLE IF NOT EXISTS features (
    replica_id TEXT NOT NULL,
    layer_id INTEGER NOT NULL,
    object_id INTEGER NOT NULL,
    global_id TEXT,
    attributes_json TEXT NOT NULL,
    geometry_json TEXT,
    PRIMARY KEY (replica_id, layer_id, object_id)
);

CREATE TABLE IF NOT EXISTS pending_edits (
    edit_id INTEGER PRIMARY KEY AUTOINCREMENT,
    replica_id TEXT NOT NULL,
    layer_id INTEGER NOT NULL,
    operation TEXT NOT NULL,
    object_id INTEGER,
    payload_json TEXT,
    created_at INTEGER NOT NULL,
    upload_key TEXT,
    rejection TEXT,
    outcome_unknown INTEGER NOT NULL DEFAULT 0,
    overtaken INTEGER NOT NULL DEFAULT 0,
    -- 0: not since a download changed the feature. 1: sent. 2: sent again after such a download.
    sent INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS pending_edits_by_feature ON pending_edits (replica_id, layer_id, object_id);

CREATE TABLE IF NOT EXISTS pending_uploads (
    upload_key TEXT PRIMARY KEY,
    replica_id TEXT NOT NULL,
    form_json TEXT NOT NULL,
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS conflicts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    replica_id TEXT NOT NULL,
    layer_id INTEGER NOT NULL,
    object_id INTEGER NOT NULL,
    conflict_type TEXT NOT NULL,
    applied INTEGER NOT NULL,
    edit_index INTEGER NOT NULL,
    conflict_id TEXT,
    status TEXT NOT NULL,
    resolution TEXT,
    details_json TEXT NOT NULL,
    client_operation TEXT,
    client_payload_json TEXT,
    server_attributes_json TEXT,
    server_geometry_json TEXT,
    server_deleted INTEGER
);
"""

_ADDED_COLUMNS = {
    "replicas": {
        "is_partial": "INTEGER NOT NULL DEFAULT 0",
        # An earlier release did not record whether its last download finished.
        "download_unfinished": "INTEGER NOT NULL DEFAULT 1",
        "replica_sr": f"INTEGER DEFAULT {UNRECORDED_REPLICA_SR}",
    },
    "pending_edits": {
        "upload_key": "TEXT",
        "rejection": "TEXT",
        "outcome_unknown": "INTEGER NOT NULL DEFAULT 0",
        "overtaken": "INTEGER NOT NULL DEFAULT 0",
        # An earlier release did not record whether it has sent an edit.
        "sent": "INTEGER NOT NULL DEFAULT 1",
    },
    "conflicts": {
        "client_operation": "TEXT",
        "client_payload_json": "TEXT",
        "server_attributes_json": "TEXT",
        "server_geometry_json": "TEXT",
        "server_deleted": "INTEGER",
    },
}

UPSERT_REPLICA_SQL = """
INSERT INTO replicas (
    replica_id, service_id, replica_name, sync_model,
    server_gen, checkpoint, page_token, layer_server_gens_json, updated_at, is_partial, replica_sr,
    download_unfinished
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
ON CONFLICT(replica_id) DO UPDATE SET
    service_id=excluded.service_id,
    replica_name=excluded.replica_name,
    sync_model=excluded.sync_model,
    server_gen=excluded.server_gen,
    checkpoint=excluded.checkpoint,
    page_token=excluded.page_token,
    layer_server_gens_json=excluded.layer_server_gens_json,
    updated_at=excluded.updated_at,
    is_partial=excluded.is_partial,
    replica_sr=excluded.replica_sr
"""

UPSERT_FEATURE_SQL = """
INSERT INTO features (replica_id, layer_id, object_id, global_id, attributes_json, geometry_json)
VALUES (?, ?, ?, ?, ?, ?)
ON CONFLICT(replica_id, layer_id, object_id) DO UPDATE SET
    global_id=excluded.global_id,
    attributes_json=excluded.attributes_json,
    geometry_json=excluded.geometry_json
"""

UPSERT_OBJECT_ID_FIELD_SQL = """
INSERT INTO replica_layers (replica_id, layer_id, object_id_field) VALUES (?, ?, ?)
ON CONFLICT(replica_id, layer_id) DO UPDATE SET object_id_field=excluded.object_id_field
"""

INSERT_CONFLICT_SQL = """
INSERT INTO conflicts (
    replica_id, layer_id, object_id, conflict_type, applied,
    edit_index, conflict_id, status, resolution, details_json,
    client_operation, client_payload_json, server_attributes_json, server_geometry_json, server_deleted
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""

INSERT_PENDING_EDIT_SQL = """
INSERT INTO pending_edits (replica_id, layer_id, operation, object_id, payload_json, created_at, rejection, sent)
VALUES (?, ?, ?, ?, ?, ?, ?, 0)
"""

_GLOBAL_ID_KEYS = ("globalid", "GlobalID", "GLOBALID")
_BYTES_TAG = "__honua_bytes_b64__"


def open_database(path: str) -> sqlite3.Connection:
    """Open the database at *path*, where a new file is readable only by the user who creates it."""
    if path not in ("", ":memory:"):
        _create_private_file(path)
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    if path != ":memory:":
        connection.execute("PRAGMA journal_mode=WAL")
    _prepare_schema(connection)
    return connection


def _create_private_file(path: str) -> None:
    """Create *path* before the database does, which gives its companion files the same permissions."""
    try:
        os.close(os.open(os.path.realpath(path), os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600))
    except FileExistsError:
        return
    except OSError as error:
        raise sqlite3.OperationalError(f"unable to create the database file: {error}") from error


def _prepare_schema(connection: sqlite3.Connection) -> None:
    """Create the tables, and add the columns that a database file from an earlier release lacks."""
    connection.executescript(SCHEMA_SQL)
    for table, columns in _ADDED_COLUMNS.items():
        present = {row["name"] for row in connection.execute(f"PRAGMA table_info({table})")}
        for name, declaration in columns.items():
            if name not in present:
                connection.execute(f"ALTER TABLE {table} ADD COLUMN {name} {declaration}")
    connection.commit()


def replica_params(state: LocalReplicaState) -> tuple[Any, ...]:
    """Return the values of *state* for ``UPSERT_REPLICA_SQL``."""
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
        int(state.is_partial),
        state.replica_sr,
    )


def now_ms() -> int:
    """Return current UTC epoch time in milliseconds."""
    return int(time.time() * 1000)


def _encode_value(value: Any) -> Any:
    if isinstance(value, (bytes, bytearray)):
        return {_BYTES_TAG: base64.b64encode(bytes(value)).decode("ascii")}
    if isinstance(value, Mapping):
        return {str(k): _encode_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_encode_value(item) for item in value]
    return value


def _decode_value(value: Any) -> Any:
    if isinstance(value, dict):
        if len(value) == 1 and _BYTES_TAG in value and isinstance(value[_BYTES_TAG], str):
            return base64.b64decode(value[_BYTES_TAG].encode("ascii"))
        return {k: _decode_value(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_decode_value(item) for item in value]
    return value


def dumps_json(payload: Mapping[str, Any]) -> str:
    """Serialize a mapping to compact JSON with reversible binary-value encoding."""
    return json.dumps(_encode_value(payload), separators=(",", ":"))


def loads_json(raw: str) -> dict[str, Any]:
    """Deserialize JSON produced by :func:`dumps_json`, restoring binary values."""
    decoded = _decode_value(json.loads(raw))
    return dict(decoded) if isinstance(decoded, Mapping) else {}


def extract_feature_parts(
    feature: Mapping[str, Any], object_id_field: str
) -> tuple[int, dict[str, Any], dict[str, Any] | None, str | None]:
    """Extract ``(object_id, attributes, geometry, global_id)`` from a GeoServices feature dict."""
    object_id = payload_object_id(feature, object_id_field)
    if object_id is None:
        raise HonuaReplicaSyncError(f"Cannot store a feature without an integer {object_id_field!r} attribute.")
    attributes = dict(feature["attributes"])
    global_ids = (attributes.get(key) for key in _GLOBAL_ID_KEYS)
    global_id = next((value for value in global_ids if isinstance(value, str) and value), None)
    geometry = feature.get("geometry")
    return object_id, attributes, dict(geometry) if isinstance(geometry, Mapping) else None, global_id


def row_to_replica_state(row: sqlite3.Row) -> LocalReplicaState:
    """Convert a SQLite row from ``replicas`` into ``LocalReplicaState``."""
    raw_gens = json.loads(row["layer_server_gens_json"])
    layer_gens = {int(k): int(v) for k, v in raw_gens.items()} if isinstance(raw_gens, dict) else {}
    return LocalReplicaState(
        replica_id=str(row["replica_id"]),
        service_id=str(row["service_id"]),
        replica_name=str(row["replica_name"]),
        sync_model=str(row["sync_model"]),
        server_gen=row["server_gen"],
        checkpoint=row["checkpoint"],
        page_token=row["page_token"],
        layer_server_gens=layer_gens,
        updated_at=int(row["updated_at"]),
        is_partial=bool(row["is_partial"]),
        replica_sr=row["replica_sr"],
    )


def row_to_feature(row: sqlite3.Row) -> LocalFeatureRecord:
    """Convert a SQLite row from ``features`` into ``LocalFeatureRecord``."""
    raw_geom = row["geometry_json"]
    return LocalFeatureRecord(
        replica_id=str(row["replica_id"]),
        layer_id=int(row["layer_id"]),
        object_id=int(row["object_id"]),
        attributes=loads_json(row["attributes_json"]),
        geometry=loads_json(raw_geom) if raw_geom is not None else None,
        global_id=row["global_id"],
    )


def row_to_pending_edit(row: sqlite3.Row) -> PendingLocalEdit:
    """Convert a SQLite row from ``pending_edits`` into ``PendingLocalEdit``."""
    raw_payload = row["payload_json"]
    return PendingLocalEdit(
        edit_id=int(row["edit_id"]),
        replica_id=str(row["replica_id"]),
        layer_id=int(row["layer_id"]),
        operation=row["operation"],
        object_id=row["object_id"],
        payload=loads_json(raw_payload) if raw_payload is not None else None,
        created_at=int(row["created_at"]),
        rejection=row["rejection"],
        outcome_unknown=bool(row["outcome_unknown"]),
    )


def row_to_conflict(row: sqlite3.Row) -> ReplicaConflictRecord:
    """Convert a SQLite row from ``conflicts`` into ``ReplicaConflictRecord``."""
    raw_type = str(row["conflict_type"])
    conflict_type: int | str = int(raw_type) if raw_type.isdigit() else raw_type
    status: LocalConflictStatus = "resolved" if row["status"] == "resolved" else "open"
    return ReplicaConflictRecord(
        layer_id=int(row["layer_id"]),
        object_id=int(row["object_id"]),
        conflict_type=conflict_type,
        applied=bool(row["applied"]),
        edit_index=int(row["edit_index"]),
        conflict_id=row["conflict_id"],
        status=status,
        resolution=row["resolution"],
        details=loads_json(row["details_json"]),
        client_edit=_conflict_client_edit(row),
        server_feature=_conflict_server_feature(row),
        server_deleted=None if row["server_deleted"] is None else bool(row["server_deleted"]),
    )


def _optional_mapping(raw: str | None) -> dict[str, Any] | None:
    return loads_json(raw) if raw is not None else None


def _conflict_client_edit(row: sqlite3.Row) -> LocalEditDraft | None:
    if row["client_operation"] is None:
        return None
    return LocalEditDraft(
        layer_id=int(row["layer_id"]),
        operation=row["client_operation"],
        object_id=int(row["object_id"]),
        payload=_optional_mapping(row["client_payload_json"]),
    )


def _conflict_server_feature(row: sqlite3.Row) -> dict[str, Any] | None:
    if row["server_attributes_json"] is None:
        return None
    return {
        "attributes": loads_json(row["server_attributes_json"]),
        "geometry": _optional_mapping(row["server_geometry_json"]),
    }
