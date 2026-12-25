"""How the edits that the server applied change the local copy of a replica.

The server leaves the edits of a replica out of the downloads of that replica.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any

from ._replica_sync_models import LocalFeatureRecord, LocalReplicaState, PendingLocalEdit


def feature_after(edit: PendingLocalEdit, stored: LocalFeatureRecord | None, object_id_field: str) -> dict[str, Any]:
    """Return the feature that an applied add or update makes of the *stored* one."""
    payload = edit.payload or {}
    attributes = dict(stored.attributes) if stored is not None else {}
    names = {name.casefold(): name for name in [*attributes, object_id_field]}
    for name, value in (payload.get("attributes") or {}).items():
        attributes[names.get(name.casefold(), name)] = value
    attributes[object_id_field] = edit.object_id
    unchanged = stored.geometry if stored is not None else None
    return {"attributes": attributes, "geometry": payload.get("geometry", unchanged)}


def _with_global_id(edit: PendingLocalEdit, global_id: str | None) -> PendingLocalEdit:
    if global_id is None:
        return edit
    payload = dict(edit.payload or {})
    attributes = dict(payload.get("attributes") or {})
    key = next((name for name in attributes if name.casefold() == "globalid"), "GlobalID")
    attributes[key] = global_id
    payload["attributes"] = attributes
    return replace(edit, payload=payload)


def with_server_ids(
    applied: Sequence[PendingLocalEdit],
    created_ids: Mapping[int, int],
    created_global_ids: Mapping[int, str] | None = None,
) -> tuple[PendingLocalEdit, ...]:
    """Return *applied* with server object and Global IDs for each new feature."""
    global_ids = created_global_ids or {}
    named = (
        _with_global_id(replace(edit, object_id=created_ids.get(edit.edit_id)), global_ids.get(edit.edit_id))
        if edit.operation == "add"
        else edit
        for edit in applied
    )
    return tuple(edit for edit in named if edit.object_id is not None)


def state_at_most(state: LocalReplicaState, server_gen: int) -> LocalReplicaState:
    """Return *state* with no download position beyond *server_gen*."""
    return replace(
        state,
        server_gen=None if state.server_gen is None else min(state.server_gen, server_gen),
        layer_server_gens={layer: min(reached, server_gen) for layer, reached in state.layer_server_gens.items()},
    )


__all__ = ["feature_after", "state_at_most", "with_server_ids"]
