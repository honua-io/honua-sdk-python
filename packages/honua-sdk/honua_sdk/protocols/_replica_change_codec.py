"""Parsing, merging, and validation of FeatureServer replica layer change payloads."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

from ._json_parsers import dict_tuple, int_tuple, req_int
from ._replica_sync_models import HonuaReplicaSyncError, ReplicaLayerChanges

_FLAT_CHANGE_KEYS = ("addFeatures", "updateFeatures", "deleteIds")


def opt_reference(item: Mapping[str, Any]) -> dict[str, Any] | None:
    """Return a non-empty ``spatialReference`` mapping when present."""
    reference = item.get("spatialReference")
    return dict(reference) if isinstance(reference, Mapping) and reference else None


def _dedupe_features(items: Sequence[Mapping[str, Any]]) -> tuple[Mapping[str, Any], ...]:
    seen: set[str] = set()
    unique: list[Mapping[str, Any]] = []
    for item in items:
        key = json.dumps(item, sort_keys=True, separators=(",", ":"))
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return tuple(unique)


def _dedupe_ints(items: Sequence[int]) -> tuple[int, ...]:
    return tuple(dict.fromkeys(items))


def validate_layer_changes(change: ReplicaLayerChanges) -> ReplicaLayerChanges:
    """Raise when a layer change entry holds fewer changes than its stated counts."""
    checks = (
        ("add", change.adds, len(change.add_features)),
        ("update", change.updates, len(change.update_features)),
        ("delete", change.deletes, len(change.delete_ids)),
    )
    for label, expected, actual in checks:
        if expected > actual:
            raise HonuaReplicaSyncError(
                f"Layer {change.layer_id} states {expected} {label} changes but only {actual} were delivered."
            )
    return change


def _read_entry(item: Mapping[str, Any]) -> tuple[ReplicaLayerChanges, bool]:
    err = HonuaReplicaSyncError
    layer_id = req_int(item, "id", err)
    nested = item.get("features")
    if nested is not None and not isinstance(nested, Mapping):
        raise HonuaReplicaSyncError(f"Layer {layer_id} change entry has a non-object 'features' field.")
    has_shape = any(key in item for key in _FLAT_CHANGE_KEYS) or isinstance(nested, Mapping)
    explicit_counts = all(key in item for key in ("adds", "updates", "deletes"))
    nested_map = nested if isinstance(nested, Mapping) else {}
    change = ReplicaLayerChanges(
        layer_id=layer_id,
        adds=req_int(item, "adds", err),
        updates=req_int(item, "updates", err),
        deletes=req_int(item, "deletes", err),
        spatial_reference=opt_reference(item),
        add_features=_dedupe_features((*dict_tuple(item.get("addFeatures")), *dict_tuple(nested_map.get("adds")))),
        update_features=_dedupe_features(
            (*dict_tuple(item.get("updateFeatures")), *dict_tuple(nested_map.get("updates")))
        ),
        delete_ids=_dedupe_ints((*int_tuple(item.get("deleteIds")), *int_tuple(nested_map.get("deleteIds")))),
    )
    explicit_zero = explicit_counts and not (change.adds or change.updates or change.deletes)
    return change, has_shape or explicit_zero


def parse_layer_changes(raw: Any) -> tuple[ReplicaLayerChanges, ...]:
    """Parse downloaded layer change entries accepting both flat and nested ``features`` shapes."""
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return ()
    results: list[ReplicaLayerChanges] = []
    for item in raw:
        if not isinstance(item, Mapping):
            continue
        change, valid_shape = _read_entry(item)
        if not valid_shape:
            raise HonuaReplicaSyncError(
                f"Layer {change.layer_id} change entry has neither 'features' nor flat change arrays."
            )
        results.append(validate_layer_changes(change))
    return tuple(results)


def parse_upload_layer_summaries(raw: Any) -> tuple[ReplicaLayerChanges, ...]:
    """Parse upload-only ``edits`` summaries where the server does not echo feature payloads."""
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return ()
    return tuple(_read_entry(item)[0] for item in raw if isinstance(item, Mapping))


def merge_layer_changes(changes: Sequence[ReplicaLayerChanges]) -> tuple[ReplicaLayerChanges, ...]:
    """Merge entries sharing a ``layer_id`` without duplicating features or deletions."""
    merged: dict[int, ReplicaLayerChanges] = {}
    for change in changes:
        prior = merged.get(change.layer_id)
        if prior is None:
            merged[change.layer_id] = change
            continue
        merged[change.layer_id] = validate_layer_changes(
            ReplicaLayerChanges(
                layer_id=change.layer_id,
                adds=max(prior.adds, change.adds),
                updates=max(prior.updates, change.updates),
                deletes=max(prior.deletes, change.deletes),
                spatial_reference=prior.spatial_reference or change.spatial_reference,
                add_features=_dedupe_features((*prior.add_features, *change.add_features)),
                update_features=_dedupe_features((*prior.update_features, *change.update_features)),
                delete_ids=_dedupe_ints((*prior.delete_ids, *change.delete_ids)),
            )
        )
    return tuple(merged.values())
