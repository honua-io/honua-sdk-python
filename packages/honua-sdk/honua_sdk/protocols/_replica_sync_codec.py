"""REST wire codec and validation helpers for FeatureServer offline replica sync."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

from honua_sdk._http import _encode_path_segment
from honua_sdk.models import ServiceAddress

from ._base import _bool_text, _csv, _service_path
from ._replica_sync_models import (
    CreateReplicaOptions,
    CreateReplicaResult,
    ExtractChangesOptions,
    ExtractChangesResult,
    HonuaReplicaSyncError,
    ReplicaConflictRecord,
    ReplicaInfo,
    ReplicaInfoLayer,
    ReplicaLayerChanges,
    ReplicaLayerEdits,
    ReplicaLayerInfo,
    ReplicaLayerServerGen,
    ReplicaSummary,
    SynchronizeReplicaOptions,
    SynchronizeReplicaResult,
)

_VALID_SYNC_MODELS = frozenset({"perReplica", "perLayer", "none"})
_VALID_SYNC_DIRECTIONS = frozenset({"download", "upload", "bidirectional"})
_VALID_CONFLICT_HANDLING = frozenset({"lastWriteWins", "manualReview"})


def resolve_replica_service_path(service_id: str | ServiceAddress, base_url: str | None = None) -> str:
    """Resolve the FeatureServer base path for replica endpoints."""
    if isinstance(service_id, str) and not service_id.strip():
        raise HonuaReplicaSyncError("service_id must be a non-empty string.")
    return _service_path(service_id, "FeatureServer", base_url=base_url)


def require_replica_id(replica_id: str) -> str:
    """Validate and return a trimmed replica identifier."""
    if not isinstance(replica_id, str) or not replica_id.strip():
        raise HonuaReplicaSyncError("replica_id must be a non-empty string.")
    return replica_id.strip()


def encode_replica_id_segment(replica_id: str) -> str:
    """Validate and URL-encode a replica identifier path segment."""
    return _encode_path_segment(require_replica_id(replica_id))


def _serialize_layer_server_gens(gens: Sequence[ReplicaLayerServerGen]) -> str:
    payload = [
        {"id": item.layer_id, "serverGen": item.server_gen, "serverSibGen": item.server_sib_gen}
        for item in gens
    ]
    return json.dumps(payload, separators=(",", ":"))


def _serialize_layer_edits(edits: Sequence[ReplicaLayerEdits]) -> str:
    payload: list[dict[str, Any]] = []
    for layer in edits:
        features: dict[str, Any] = {}
        if layer.adds:
            features["adds"] = [dict(feat) for feat in layer.adds]
        if layer.updates:
            features["updates"] = [dict(feat) for feat in layer.updates]
        if layer.delete_ids:
            features["deleteIds"] = [int(oid) for oid in layer.delete_ids]
        entry: dict[str, Any] = {"id": layer.layer_id, "features": features}
        if layer.delete_ids:
            entry["deleteIds"] = [int(oid) for oid in layer.delete_ids]
        payload.append(entry)
    return json.dumps(payload, separators=(",", ":"))


def build_create_replica_form(options: CreateReplicaOptions) -> dict[str, str]:
    """Build URL-encoded form parameters for ``POST /FeatureServer/createReplica``."""
    name = options.replica_name.strip()
    if not name:
        raise HonuaReplicaSyncError("replica_name must be a non-empty string.")
    if options.sync_model not in _VALID_SYNC_MODELS:
        raise HonuaReplicaSyncError(f"Unsupported sync_model: {options.sync_model!r}.")
    form: dict[str, str] = {
        "f": "json",
        "replicaName": name,
        "syncModel": options.sync_model,
        "dataFormat": options.data_format,
        "returnAttachments": _bool_text(options.return_attachments),
    }
    if options.layers is not None:
        form["layers"] = _csv(options.layers)
    if options.geometry is not None:
        form["geometry"] = (
            options.geometry
            if isinstance(options.geometry, str)
            else json.dumps(dict(options.geometry), separators=(",", ":"))
        )
    if options.geometry_type is not None:
        form["geometryType"] = options.geometry_type
    if options.in_sr is not None:
        form["inSR"] = str(options.in_sr)
    if options.replica_sr is not None:
        form["replicaSR"] = str(options.replica_sr)
    if options.layer_queries is not None:
        form["layerQueries"] = json.dumps(
            {str(key): dict(val) for key, val in options.layer_queries.items()},
            separators=(",", ":"),
        )
    return form


def build_extract_changes_form(options: ExtractChangesOptions) -> dict[str, str]:
    """Build URL-encoded form parameters for ``POST /FeatureServer/extractChanges``."""
    form: dict[str, str] = {
        "f": "json",
        "returnIdsOnly": _bool_text(options.return_ids_only),
        "returnInserts": _bool_text(options.return_inserts),
        "returnUpdates": _bool_text(options.return_updates),
        "returnDeletes": _bool_text(options.return_deletes),
    }
    if options.replica_id is not None:
        form["replicaID"] = require_replica_id(options.replica_id)
    if options.layers is not None:
        form["layers"] = _csv(options.layers)
    if options.layer_server_gens:
        form["layerServerGens"] = _serialize_layer_server_gens(options.layer_server_gens)
    return form


def build_synchronize_form(options: SynchronizeReplicaOptions) -> dict[str, str]:
    """Build URL-encoded form parameters for ``POST /FeatureServer/synchronizeReplica``."""
    replica_id = require_replica_id(options.replica_id)
    if options.sync_direction not in _VALID_SYNC_DIRECTIONS:
        raise HonuaReplicaSyncError(f"Unsupported sync_direction: {options.sync_direction!r}.")
    if options.conflict_handling not in _VALID_CONFLICT_HANDLING:
        raise HonuaReplicaSyncError(f"Unsupported conflict_handling: {options.conflict_handling!r}.")
    if options.replica_server_gen is not None and options.replica_server_gen < 0:
        raise HonuaReplicaSyncError("replica_server_gen must be a non-negative integer.")
    form: dict[str, str] = {
        "f": "json",
        "replicaID": replica_id,
        "syncDirection": options.sync_direction,
        "rollbackOnFailure": _bool_text(options.rollback_on_failure),
        "returnIdsForAdds": _bool_text(options.return_ids_for_adds),
        "conflictHandling": options.conflict_handling,
    }
    if options.edits:
        form["edits"] = _serialize_layer_edits(options.edits)
    if options.replica_server_gen is not None:
        form["replicaServerGen"] = str(options.replica_server_gen)
    if options.layer_server_gens:
        form["layerServerGens"] = _serialize_layer_server_gens(options.layer_server_gens)
    if options.edits_upload_id is not None:
        form["editsUploadID"] = options.edits_upload_id
    return form


def _opt_int(payload: Mapping[str, Any], key: str) -> int | None:
    value = payload.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise HonuaReplicaSyncError(f"Expected integer field {key!r} in server response.")
    return value


def _req_int(payload: Mapping[str, Any], key: str, default: int = 0) -> int:
    val = _opt_int(payload, key)
    return default if val is None else val


def _opt_str(payload: Mapping[str, Any], key: str) -> str | None:
    value = payload.get(key)
    return value if isinstance(value, str) else None


def _dict_tuple(raw: Any) -> tuple[Mapping[str, Any], ...]:
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return ()
    return tuple(dict(item) for item in raw if isinstance(item, Mapping))


def _int_tuple(raw: Any) -> tuple[int, ...]:
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return ()
    return tuple(int(item) for item in raw if isinstance(item, int) and not isinstance(item, bool))


def _parse_layer_server_gens(raw: Any) -> tuple[ReplicaLayerServerGen, ...]:
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return ()
    return tuple(
        ReplicaLayerServerGen(
            layer_id=_req_int(item, "id"),
            server_gen=_req_int(item, "serverGen"),
            server_sib_gen=_req_int(item, "serverSibGen"),
        )
        for item in raw
        if isinstance(item, Mapping)
    )


def _parse_layer_changes(raw: Any) -> tuple[ReplicaLayerChanges, ...]:
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return ()
    results: list[ReplicaLayerChanges] = []
    for item in raw:
        if not isinstance(item, Mapping):
            continue
        sr = item.get("spatialReference")
        results.append(
            ReplicaLayerChanges(
                layer_id=_req_int(item, "id"),
                adds=_req_int(item, "adds"),
                updates=_req_int(item, "updates"),
                deletes=_req_int(item, "deletes"),
                spatial_reference=dict(sr) if isinstance(sr, Mapping) else None,
                add_features=_dict_tuple(item.get("addFeatures")),
                update_features=_dict_tuple(item.get("updateFeatures")),
                delete_ids=_int_tuple(item.get("deleteIds")),
            )
        )
    return tuple(results)


def parse_replica_summaries(payload: Any) -> tuple[ReplicaSummary, ...]:
    """Parse ``GET /FeatureServer/replicas`` list response."""
    if isinstance(payload, Mapping):
        raw = payload.get("replicas") if "replicas" in payload else payload.get("data", [])
    else:
        raw = payload
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        raise HonuaReplicaSyncError("Expected list of replica summaries in server response.")
    return tuple(
        ReplicaSummary(
            replica_id=_opt_str(item, "replicaID") or "",
            replica_name=_opt_str(item, "replicaName") or "",
            last_sync_date=_opt_int(item, "lastSyncDate"),
        )
        for item in raw
        if isinstance(item, Mapping)
    )


def parse_replica_info(payload: Mapping[str, Any]) -> ReplicaInfo:
    """Parse ``GET /FeatureServer/replicas/{replicaId}`` response."""
    raw_layers = payload.get("layers", [])
    layers = tuple(
        ReplicaInfoLayer(
            layer_id=_req_int(item, "id"),
            query_option=_opt_str(item, "queryOption") or "all",
            use_geometry=bool(item.get("useGeometry", True)),
            include_related=bool(item.get("includeRelated", False)),
            where=_opt_str(item, "where") or "",
        )
        for item in (raw_layers if isinstance(raw_layers, Sequence) else ())
        if isinstance(item, Mapping)
    )
    return ReplicaInfo(
        replica_id=_opt_str(payload, "replicaID") or "",
        replica_name=_opt_str(payload, "replicaName") or "",
        sync_model=_opt_str(payload, "syncModel") or "perReplica",
        replica_server_gen=_opt_int(payload, "replicaServerGen"),
        layer_server_gens=_parse_layer_server_gens(payload.get("layerServerGens")),
        creation_date=_req_int(payload, "creationDate"),
        last_sync_date=_req_int(payload, "lastSyncDate"),
        layers=layers,
    )


def parse_create_replica(payload: Mapping[str, Any]) -> CreateReplicaResult:
    """Parse ``POST /FeatureServer/createReplica`` response."""
    raw_layers = payload.get("layers", [])
    layers = tuple(
        ReplicaLayerInfo(
            layer_id=_req_int(item, "id"),
            server_gen=_req_int(item, "serverGen"),
            features=_dict_tuple(item.get("features")),
        )
        for item in (raw_layers if isinstance(raw_layers, Sequence) else ())
        if isinstance(item, Mapping)
    )
    return CreateReplicaResult(
        replica_id=_opt_str(payload, "replicaID"),
        replica_name=_opt_str(payload, "replicaName") or "",
        sync_model=_opt_str(payload, "syncModel") or "perReplica",
        server_gen=_opt_int(payload, "serverGen"),
        creation_date=_req_int(payload, "creationDate"),
        transport_type=_opt_str(payload, "transportType"),
        response_type=_opt_str(payload, "responseType"),
        layers=layers,
        layer_server_gens=_parse_layer_server_gens(payload.get("layerServerGens")),
        exceeded_transfer_limit=bool(payload.get("exceededTransferLimit", False)),
    )


def parse_extract_changes(payload: Mapping[str, Any]) -> ExtractChangesResult:
    """Parse ``POST /FeatureServer/extractChanges`` response."""
    return ExtractChangesResult(
        success=bool(payload.get("success", False)),
        replica_id=_opt_str(payload, "replicaID"),
        server_gen=_req_int(payload, "serverGen"),
        min_server_gen=_req_int(payload, "minServerGen"),
        max_server_gen=_req_int(payload, "maxServerGen"),
        transport_type=_opt_str(payload, "transportType"),
        response_type=_opt_str(payload, "responseType"),
        layer_changes=_parse_layer_changes(payload.get("layerChanges")),
        layer_server_gens=_parse_layer_server_gens(payload.get("layerServerGens")),
        exceeded_transfer_limit=bool(payload.get("exceededTransferLimit", False)),
    )


def parse_synchronize_replica(payload: Mapping[str, Any]) -> SynchronizeReplicaResult:
    """Parse ``POST /FeatureServer/synchronizeReplica`` response."""
    raw_conflicts = payload.get("conflicts", [])
    conflicts = tuple(
        ReplicaConflictRecord(
            layer_id=_req_int(item, "layerId"),
            object_id=_req_int(item, "objectId"),
            conflict_type=item.get("conflictType", 0),
            applied=bool(item.get("applied", False)),
            edit_index=_req_int(item, "editIndex"),
            conflict_id=_opt_str(item, "conflictId"),
        )
        for item in (raw_conflicts if isinstance(raw_conflicts, Sequence) else ())
        if isinstance(item, Mapping)
    )
    return SynchronizeReplicaResult(
        success=bool(payload.get("success", False)),
        replica_id=_opt_str(payload, "replicaID"),
        sync_direction=_opt_str(payload, "syncDirection") or "download",
        server_gen=_opt_int(payload, "serverGen"),
        edits=_parse_layer_changes(payload.get("edits")),
        layer_server_gens=_parse_layer_server_gens(payload.get("layerServerGens")),
        applied_adds=_opt_int(payload, "appliedAdds"),
        applied_updates=_opt_int(payload, "appliedUpdates"),
        applied_deletes=_opt_int(payload, "appliedDeletes"),
        edit_results=_dict_tuple(payload.get("editResults")),
        conflicts=conflicts,
        exceeded_transfer_limit=bool(payload.get("exceededTransferLimit", False)),
    )
