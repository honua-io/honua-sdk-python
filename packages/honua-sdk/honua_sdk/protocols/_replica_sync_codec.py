"""REST wire codec and validation helpers for FeatureServer offline replica sync."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

from honua_sdk._http import encode_path_segment
from honua_sdk.errors import HonuaResponseError
from honua_sdk.models import ServiceAddress

from ._base import _bool_text, _csv, _service_path
from ._json_parsers import dict_tuple, int_tuple, opt_int, opt_str, req_int
from ._replica_sync_models import (
    CreateReplicaOptions,
    CreateReplicaResult,
    ExtractChangesOptions,
    ExtractChangesResult,
    HonuaReplicaSyncError,
    ReplicaConflictHandling,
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
    return encode_path_segment(require_replica_id(replica_id))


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
        payload.append({"id": layer.layer_id, "features": features})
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


def require_conflict_handling(conflict_handling: ReplicaConflictHandling) -> ReplicaConflictHandling:
    """Validate and return a conflict handling."""
    if conflict_handling not in _VALID_CONFLICT_HANDLING:
        raise HonuaReplicaSyncError(f"Unsupported conflict_handling: {conflict_handling!r}.")
    return conflict_handling


def build_synchronize_form(options: SynchronizeReplicaOptions) -> dict[str, str]:
    """Build URL-encoded form parameters for ``POST /FeatureServer/synchronizeReplica``."""
    replica_id = require_replica_id(options.replica_id)
    if options.sync_direction not in _VALID_SYNC_DIRECTIONS:
        raise HonuaReplicaSyncError(f"Unsupported sync_direction: {options.sync_direction!r}.")
    conflict_handling = require_conflict_handling(options.conflict_handling)
    if options.replica_server_gen is not None and options.replica_server_gen < 0:
        raise HonuaReplicaSyncError("replica_server_gen must be a non-negative integer.")
    form: dict[str, str] = {
        "f": "json",
        "replicaID": replica_id,
        "syncDirection": options.sync_direction,
        "rollbackOnFailure": _bool_text(options.rollback_on_failure),
        "returnIdsForAdds": _bool_text(options.return_ids_for_adds),
        "conflictHandling": conflict_handling,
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


def _parse_layer_server_gens(raw: Any) -> tuple[ReplicaLayerServerGen, ...]:
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return ()
    err = HonuaReplicaSyncError
    return tuple(
        ReplicaLayerServerGen(
            layer_id=req_int(item, "id", err),
            server_gen=req_int(item, "serverGen", err),
            server_sib_gen=req_int(item, "serverSibGen", err),
        )
        for item in raw
        if isinstance(item, Mapping)
    )


def _opt_reference(item: Mapping[str, Any]) -> dict[str, Any] | None:
    reference = item.get("spatialReference")
    return dict(reference) if isinstance(reference, Mapping) and reference else None


def _parse_layer_changes(raw: Any) -> tuple[ReplicaLayerChanges, ...]:
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return ()
    err = HonuaReplicaSyncError
    results: list[ReplicaLayerChanges] = []
    for item in raw:
        if not isinstance(item, Mapping):
            continue
        results.append(
            ReplicaLayerChanges(
                layer_id=req_int(item, "id", err),
                adds=req_int(item, "adds", err),
                updates=req_int(item, "updates", err),
                deletes=req_int(item, "deletes", err),
                spatial_reference=_opt_reference(item),
                add_features=dict_tuple(item.get("addFeatures")),
                update_features=dict_tuple(item.get("updateFeatures")),
                delete_ids=int_tuple(item.get("deleteIds")),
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
    err = HonuaReplicaSyncError
    return tuple(
        ReplicaSummary(
            replica_id=opt_str(item, "replicaID") or "",
            replica_name=opt_str(item, "replicaName") or "",
            last_sync_date=opt_int(item, "lastSyncDate", err),
        )
        for item in raw
        if isinstance(item, Mapping)
    )


def parse_replica_info(payload: Mapping[str, Any]) -> ReplicaInfo:
    """Parse ``GET /FeatureServer/replicas/{replicaId}`` response."""
    err = HonuaReplicaSyncError
    raw_layers = payload.get("layers", [])
    layers = tuple(
        ReplicaInfoLayer(
            layer_id=req_int(item, "id", err),
            query_option=opt_str(item, "queryOption") or "all",
            use_geometry=bool(item.get("useGeometry", True)),
            include_related=bool(item.get("includeRelated", False)),
            where=opt_str(item, "where") or "",
        )
        for item in (raw_layers if isinstance(raw_layers, Sequence) else ())
        if isinstance(item, Mapping)
    )
    return ReplicaInfo(
        replica_id=opt_str(payload, "replicaID") or "",
        replica_name=opt_str(payload, "replicaName") or "",
        sync_model=opt_str(payload, "syncModel") or "perReplica",
        replica_server_gen=opt_int(payload, "replicaServerGen", err),
        layer_server_gens=_parse_layer_server_gens(payload.get("layerServerGens")),
        creation_date=req_int(payload, "creationDate", err),
        last_sync_date=req_int(payload, "lastSyncDate", err),
        layers=layers,
    )


def parse_create_replica(payload: Mapping[str, Any]) -> CreateReplicaResult:
    """Parse ``POST /FeatureServer/createReplica`` response."""
    err = HonuaReplicaSyncError
    raw_layers = payload.get("layers", [])
    layers = tuple(
        ReplicaLayerInfo(
            layer_id=req_int(item, "id", err),
            server_gen=req_int(item, "serverGen", err),
            features=dict_tuple(item.get("features")),
            spatial_reference=_opt_reference(item),
        )
        for item in (raw_layers if isinstance(raw_layers, Sequence) else ())
        if isinstance(item, Mapping)
    )
    return CreateReplicaResult(
        replica_id=opt_str(payload, "replicaID"),
        replica_name=opt_str(payload, "replicaName") or "",
        sync_model=opt_str(payload, "syncModel") or "perReplica",
        server_gen=opt_int(payload, "serverGen", err),
        creation_date=req_int(payload, "creationDate", err),
        transport_type=opt_str(payload, "transportType"),
        response_type=opt_str(payload, "responseType"),
        layers=layers,
        layer_server_gens=_parse_layer_server_gens(payload.get("layerServerGens")),
        exceeded_transfer_limit=bool(payload.get("exceededTransferLimit", False)),
    )


def parse_extract_changes(payload: Mapping[str, Any]) -> ExtractChangesResult:
    """Parse ``POST /FeatureServer/extractChanges`` response."""
    err = HonuaReplicaSyncError
    return ExtractChangesResult(
        success=bool(payload.get("success", False)),
        replica_id=opt_str(payload, "replicaID"),
        server_gen=req_int(payload, "serverGen", err),
        min_server_gen=req_int(payload, "minServerGen", err),
        max_server_gen=req_int(payload, "maxServerGen", err),
        transport_type=opt_str(payload, "transportType"),
        response_type=opt_str(payload, "responseType"),
        layer_changes=_parse_layer_changes(payload.get("layerChanges")),
        layer_server_gens=_parse_layer_server_gens(payload.get("layerServerGens")),
        exceeded_transfer_limit=bool(payload.get("exceededTransferLimit", False)),
        full_resync_required=bool(payload.get("fullResyncRequired", False)),
    )


def requested_layer_ids(options: CreateReplicaOptions) -> tuple[int, ...]:
    """Return the layer IDs that *options* names, or none when it asks for the server's default layers."""
    names = _csv(options.layers).split(",") if options.layers is not None else []
    return tuple(int(name) for name in names if name.strip().isdecimal())


def parse_object_id_field(layer_id: int, payload: Mapping[str, Any]) -> str:
    """Return the object ID field that the metadata of a layer names."""
    field_name = opt_str(payload, "objectIdField")
    if not field_name:
        raise HonuaReplicaSyncError(f"The metadata of layer {layer_id} names no objectIdField.")
    return field_name


def require_unregistered(payload: Mapping[str, Any]) -> None:
    """Raise unless a ``POST /FeatureServer/unRegisterReplica`` response confirms the removal."""
    if payload.get("success") is not True:
        raise HonuaResponseError(200, "The server did not confirm that it unregistered the replica.", body=payload)


def parse_synchronize_replica(payload: Mapping[str, Any]) -> SynchronizeReplicaResult:
    """Parse ``POST /FeatureServer/synchronizeReplica`` response."""
    err = HonuaReplicaSyncError
    sync_direction = opt_str(payload, "syncDirection")
    if sync_direction not in _VALID_SYNC_DIRECTIONS:
        raise HonuaReplicaSyncError(f"The synchronizeReplica reply has no valid syncDirection: {sync_direction!r}.")
    raw_conflicts = payload.get("conflicts", [])
    conflicts = tuple(
        ReplicaConflictRecord(
            layer_id=req_int(item, "layerId", err),
            object_id=req_int(item, "objectId", err),
            conflict_type=item.get("conflictType", 0),
            applied=bool(item.get("applied", False)),
            edit_index=req_int(item, "editIndex", err),
            conflict_id=opt_str(item, "conflictId"),
        )
        for item in (raw_conflicts if isinstance(raw_conflicts, Sequence) else ())
        if isinstance(item, Mapping)
    )
    return SynchronizeReplicaResult(
        success=bool(payload.get("success", False)),
        replica_id=opt_str(payload, "replicaID"),
        sync_direction=sync_direction,
        server_gen=opt_int(payload, "serverGen", err),
        edits=_parse_layer_changes(payload.get("edits")),
        layer_server_gens=_parse_layer_server_gens(payload.get("layerServerGens")),
        applied_adds=opt_int(payload, "appliedAdds", err),
        applied_updates=opt_int(payload, "appliedUpdates", err),
        applied_deletes=opt_int(payload, "appliedDeletes", err),
        edit_results=dict_tuple(payload.get("editResults")),
        conflicts=conflicts,
        exceeded_transfer_limit=bool(payload.get("exceededTransferLimit", False)),
        full_resync_required=bool(payload.get("fullResyncRequired", False)),
    )
