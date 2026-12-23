"""SQLite schema, binary-safe JSON encoding, and row mapping helpers for ``LocalReplicaStore``."""

from __future__ import annotations

import base64
import json
import sqlite3
import time
from collections.abc import Mapping
from typing import Any

from ._replica_sync_models import (
    HonuaReplicaSyncError,
    LocalConflictStatus,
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
    updated_at INTEGER NOT NULL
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
    upload_key TEXT
);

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
    details_json TEXT NOT NULL
);
"""

_ADDED_PENDING_EDIT_COLUMNS = {"upload_key": "TEXT"}

UPSERT_REPLICA_SQL = """
INSERT INTO replicas (
    replica_id, service_id, replica_name, sync_model,
    server_gen, checkpoint, page_token, layer_server_gens_json, updated_at
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
ON CONFLICT(replica_id) DO UPDATE SET
    service_id=excluded.service_id,
    replica_name=excluded.replica_name,
    sync_model=excluded.sync_model,
    server_gen=excluded.server_gen,
    checkpoint=excluded.checkpoint,
    page_token=excluded.page_token,
    layer_server_gens_json=excluded.layer_server_gens_json,
    updated_at=excluded.updated_at
"""

UPSERT_FEATURE_SQL = """
INSERT INTO features (replica_id, layer_id, object_id, global_id, attributes_json, geometry_json)
VALUES (?, ?, ?, ?, ?, ?)
ON CONFLICT(replica_id, layer_id, object_id) DO UPDATE SET
    global_id=excluded.global_id,
    attributes_json=excluded.attributes_json,
    geometry_json=excluded.geometry_json
"""

INSERT_CONFLICT_SQL = """
INSERT INTO conflicts (
    replica_id, layer_id, object_id, conflict_type, applied,
    edit_index, conflict_id, status, resolution, details_json
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""

VALID_EDIT_OPS = frozenset({"add", "update", "delete"})
_OID_KEYS = ("objectid", "OBJECTID", "ObjectId", "fid", "FID", "id", "ID")
_GLOBAL_ID_KEYS = ("globalid", "GlobalID", "GLOBALID")
_BYTES_TAG = "__honua_bytes_b64__"


def prepare_schema(connection: sqlite3.Connection) -> None:
    """Create the tables, and add the columns that a database file from an earlier release lacks."""
    connection.executescript(SCHEMA_SQL)
    present = {row["name"] for row in connection.execute("PRAGMA table_info(pending_edits)")}
    for name, declaration in _ADDED_PENDING_EDIT_COLUMNS.items():
        if name not in present:
            connection.execute(f"ALTER TABLE pending_edits ADD COLUMN {name} {declaration}")
    connection.commit()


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
    feature: Mapping[str, Any],
) -> tuple[int, dict[str, Any], dict[str, Any] | None, str | None]:
    """Extract ``(object_id, attributes, geometry, global_id)`` from a GeoServices feature dict."""
    attrs_raw = feature.get("attributes")
    source = attrs_raw if isinstance(attrs_raw, Mapping) else feature
    oid: int | None = None
    for key in _OID_KEYS:
        value = source.get(key)
        if isinstance(value, int) and not isinstance(value, bool):
            oid = value
            break
    if oid is None:
        raise HonuaReplicaSyncError("Cannot persist feature without an integer object ID.")
    global_id: str | None = None
    for key in _GLOBAL_ID_KEYS:
        value = source.get(key)
        if isinstance(value, str) and value:
            global_id = value
            break
    attrs = dict(attrs_raw) if isinstance(attrs_raw, Mapping) else dict(feature)
    geom_raw = feature.get("geometry")
    geom = dict(geom_raw) if isinstance(geom_raw, Mapping) else None
    return oid, attrs, geom, global_id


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
    )
