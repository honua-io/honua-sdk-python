"""The coordinate system of the geometries in a replica, which each stored geometry and each queued edit states."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from honua_sdk._edit_features import encode_geometry
from honua_sdk._feature_reference import UNKNOWN_REFERENCE, geometry_reference
from honua_sdk.errors import HonuaInvalidFeatureError

from ._replica_sync_models import (
    UNRECORDED_REPLICA_SR,
    HonuaReplicaSyncError,
    LocalFeatureRecord,
    LocalReplicaState,
    PendingLocalEdit,
)

Reference = Mapping[str, Any]


def replica_reference(state: LocalReplicaState | None) -> Reference | None:
    """Return the system that the replica was asked for. ``None`` means the one of each layer."""
    if state is None or state.replica_sr is None:
        return None
    return UNKNOWN_REFERENCE if state.replica_sr == UNRECORDED_REPLICA_SR else {"wkid": state.replica_sr}


def located_geometry(geometry: Mapping[str, Any] | None, reference: Reference | None) -> Mapping[str, Any] | None:
    """Return a downloaded *geometry* that states its system, which is *reference* unless it names another."""
    is_known = reference is not None and reference is not UNKNOWN_REFERENCE
    if not geometry or not is_known or geometry_reference(geometry) is not None:
        return geometry
    return {**geometry, "spatialReference": dict(reference or {})}


def located_features(features: Iterable[Mapping[str, Any]], reference: Reference | None) -> list[Mapping[str, Any]]:
    return [
        {**feature, "geometry": located_geometry(feature["geometry"], reference)}
        if isinstance(feature.get("geometry"), Mapping)
        else feature
        for feature in features
    ]


def located_payload(
    payload: Mapping[str, Any], stored: LocalFeatureRecord | None, reference: Reference | None
) -> dict[str, Any]:
    """Return the *payload* of an edit, whose geometry is in the system of the *stored* feature that it changes."""
    if payload.get("geometry") is None:
        return dict(payload)
    row_reference = geometry_reference(stored.geometry) if stored is not None else None
    try:
        return {**payload, "geometry": encode_geometry(payload["geometry"], row_reference or reference)}
    except HonuaInvalidFeatureError as error:
        raise HonuaReplicaSyncError(f"The geometry of the offline edit cannot be sent. {error}") from error


def unlocated_edits(pending: Iterable[PendingLocalEdit], reference: Reference | None) -> dict[int, str]:
    """Return a reason for each edit in *pending* whose geometry is in an unknown system, keyed by edit ID."""
    if reference is not UNKNOWN_REFERENCE:
        return {}
    geometries = {edit.edit_id: (edit.payload or {}).get("geometry") for edit in pending}
    return {
        edit_id: "The coordinate system of the geometry is unknown. Create the replica again, and repeat the edit."
        for edit_id, geometry in geometries.items()
        if geometry and geometry_reference(geometry) is None
    }


__all__ = ["located_features", "located_geometry", "located_payload", "replica_reference", "unlocated_edits"]
