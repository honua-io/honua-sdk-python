"""SQLite schema and row mapping helpers for ``LocalReplicaStore``."""

from __future__ import annotations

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

UPSERT_FEATURE_SQL = """
INSERT INTO features (replica_id, layer_id, object_id, global_id, attributes_json, geometry_json)
VALUES (?, ?, ?, ?, ?, ?)
ON CONFLICT(replica_id, layer_id, object_id) DO UPDATE SET
    global_id=excluded.global_id,
    attributes_json=excluded.attributes_json,
    geometry_json=excluded.geometry_json
"""

VALID_EDIT_OPS = frozenset({"add", "update", "delete"})
_OID_KEYS = ("objectid", "OBJECTID", "ObjectId", "fid", "FID", "id", "ID")
_GLOBAL_ID_KEYS = ("globalid", "GlobalID", "GLOBALID")


def now_ms() -> int:
    """Return current UTC epoch time in milliseconds."""
    return int(time.time() * 1000)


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
        attributes=json.loads(row["attributes_json"]),
        geometry=json.loads(raw_geom) if raw_geom is not None else None,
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
        payload=json.loads(raw_payload) if raw_payload is not None else None,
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
        details=json.loads(row["details_json"]),
    )
