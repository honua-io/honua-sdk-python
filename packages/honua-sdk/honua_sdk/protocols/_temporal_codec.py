"""Pure request builders and response parsers for Honua temporal data history."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any, TypeGuard, get_args

from honua_sdk._http import encode_path_segment

from ._base import JsonObject
from ._temporal_models import (
    HonuaTemporalError,
    ResolvedTemporalCheckpoint,
    TemporalAsOfQuery,
    TemporalAsOfResult,
    TemporalAttribution,
    TemporalCapability,
    TemporalCheckpoint,
    TemporalCheckpointKind,
    TemporalDeferredCapabilities,
    TemporalDiffQuery,
    TemporalDiffResult,
    TemporalDiffSummary,
    TemporalFeatureDiff,
    TemporalFeatureState,
    TemporalFieldChange,
    TemporalLayerRef,
    TemporalPage,
    TemporalRevision,
    TemporalRollbackApproval,
    TemporalRollbackFinding,
    TemporalRollbackJob,
    TemporalRollbackPlan,
    TemporalTimeline,
)

_TEMPORAL_ROOT = "/api/v1/temporal/services"
_CHECKPOINT_KINDS = frozenset(get_args(TemporalCheckpointKind))


def _is_int(value: object) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


def _non_negative(value: object, name: str) -> int:
    if not _is_int(value) or value < 0:
        raise HonuaTemporalError(f"{name} must be a non-negative integer.")
    return value


def _positive(value: object, name: str) -> int:
    if not _is_int(value) or value <= 0:
        raise HonuaTemporalError(f"{name} must be a positive integer.")
    return value


def _format_timestamp(value: object) -> str:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, str) and value.strip():
        return value.strip()
    raise HonuaTemporalError("timestamp must be a datetime or non-empty ISO-8601 string.")


def layer_path(layer: TemporalLayerRef, suffix: str) -> str:
    """Build the temporal route for ``layer`` ending in ``suffix``."""
    if not isinstance(layer, TemporalLayerRef):
        raise HonuaTemporalError("layer must be a TemporalLayerRef.")
    if not isinstance(layer.service_id, str) or not layer.service_id.strip():
        raise HonuaTemporalError("service_id must be a non-empty string.")
    layer_id = _non_negative(layer.layer_id, "layer_id")
    service = encode_path_segment(layer.service_id.strip())
    return f"{_TEMPORAL_ROOT}/{service}/layers/{layer_id}/{suffix}"


def timeline_suffix(feature_id: int) -> str:
    """Route suffix for one feature's timeline."""
    return f"features/{_non_negative(feature_id, 'feature_id')}/timeline"


def _page_params(page: TemporalPage | None) -> dict[str, Any]:
    if page is None:
        return {}
    if not isinstance(page, TemporalPage):
        raise HonuaTemporalError("page must be a TemporalPage.")
    params: dict[str, Any] = {}
    if page.limit is not None:
        params["limit"] = _positive(page.limit, "limit")
    if page.cursor is not None:
        if not isinstance(page.cursor, str) or not page.cursor:
            raise HonuaTemporalError("cursor must be a non-empty string.")
        params["cursor"] = page.cursor
    return params


def build_as_of_params(query: TemporalAsOfQuery | None) -> dict[str, Any]:
    """Query parameters for the as-of read."""
    if query is None:
        return {}
    if not isinstance(query, TemporalAsOfQuery):
        raise HonuaTemporalError("query must be a TemporalAsOfQuery.")
    if query.generation is not None and query.timestamp is not None:
        raise HonuaTemporalError("Specify either 'generation' or 'timestamp', not both.")
    params: dict[str, Any] = {}
    if query.generation is not None:
        params["generation"] = _non_negative(query.generation, "generation")
    if query.timestamp is not None:
        params["timestamp"] = _format_timestamp(query.timestamp)
    if query.limit is not None:
        params["limit"] = _positive(query.limit, "limit")
    return params


def build_timeline_params(page: TemporalPage | None) -> dict[str, Any]:
    """Query parameters for a feature timeline page."""
    return _page_params(page)


def _checked_checkpoint(checkpoint: TemporalCheckpoint) -> TemporalCheckpoint:
    if not isinstance(checkpoint, TemporalCheckpoint):
        raise HonuaTemporalError("checkpoint must be a TemporalCheckpoint.")
    if checkpoint.kind not in _CHECKPOINT_KINDS:
        raise HonuaTemporalError(f"Unrecognized checkpoint kind {checkpoint.kind!r}.")
    if checkpoint.kind == "Generation":
        if checkpoint.value is not None:
            raise HonuaTemporalError("A Generation checkpoint takes 'generation', not 'value'.")
        _non_negative(checkpoint.generation, "generation")
        return checkpoint
    if checkpoint.generation is not None:
        raise HonuaTemporalError(f"A {checkpoint.kind} checkpoint takes 'value', not 'generation'.")
    if not isinstance(checkpoint.value, str) or not checkpoint.value.strip():
        raise HonuaTemporalError(f"A {checkpoint.kind} checkpoint requires a non-empty 'value'.")
    return checkpoint


def _checkpoint_query(checkpoint: TemporalCheckpoint) -> str:
    checked = _checked_checkpoint(checkpoint)
    return str(checked.generation) if checked.kind == "Generation" else f"{checked.kind}:{checked.value}"


def checkpoint_body(checkpoint: TemporalCheckpoint) -> JsonObject:
    """JSON body fragment for a rollback target checkpoint."""
    checked = _checked_checkpoint(checkpoint)
    if checked.kind == "Generation":
        return {"kind": checked.kind, "generation": checked.generation}
    return {"kind": checked.kind, "value": checked.value}


def build_diff_params(query: TemporalDiffQuery) -> dict[str, Any]:
    """Query parameters for the layer diff."""
    if not isinstance(query, TemporalDiffQuery):
        raise HonuaTemporalError("query must be a TemporalDiffQuery.")
    params: dict[str, Any] = {"from": _checkpoint_query(query.from_checkpoint)}
    if query.to_checkpoint is not None:
        params["to"] = _checkpoint_query(query.to_checkpoint)
    params.update(_page_params(query.page))
    return params


def build_plan_body(checkpoint: TemporalCheckpoint) -> JsonObject:
    """JSON body for planning a rollback to ``checkpoint``."""
    return {"checkpoint": checkpoint_body(checkpoint)}


def build_execute_body(plan: TemporalRollbackPlan, approval: TemporalRollbackApproval) -> JsonObject:
    """JSON body executing ``plan``, pinned to the generation the plan resolved."""
    if not isinstance(plan, TemporalRollbackPlan):
        raise HonuaTemporalError("plan must be a TemporalRollbackPlan returned by plan_rollback.")
    if not isinstance(approval, TemporalRollbackApproval):
        raise HonuaTemporalError("approval must be a TemporalRollbackApproval.")
    if not plan.is_executable:
        raise HonuaTemporalError(f"Rollback plan is not runnable automatically (state: {plan.state}).")
    if approval.reason is not None and not isinstance(approval.reason, str):
        raise HonuaTemporalError("approval.reason must be a string.")
    target = TemporalCheckpoint.at_generation(plan.target_checkpoint.generation)
    body: JsonObject = {"checkpoint": checkpoint_body(target), "approved": True}
    if approval.reason is not None:
        body["reason"] = approval.reason
    return body


def plan_layer(plan: TemporalRollbackPlan) -> TemporalLayerRef:
    """Layer addressed by a rollback plan."""
    if not isinstance(plan, TemporalRollbackPlan):
        raise HonuaTemporalError("plan must be a TemporalRollbackPlan returned by plan_rollback.")
    return TemporalLayerRef(plan.service_id, plan.layer_id)


def _require_object(payload: Any) -> Mapping[str, Any]:
    if not isinstance(payload, Mapping):
        raise HonuaTemporalError("Malformed temporal response: expected a JSON object.")
    return payload


def _malformed(key: str, expected: str) -> HonuaTemporalError:
    return HonuaTemporalError(f"Malformed temporal response: '{key}' must be {expected}.")


def _str(payload: Mapping[str, Any], key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str):
        raise _malformed(key, "a string")
    return value


def _opt_str(payload: Mapping[str, Any], key: str) -> str | None:
    return None if payload.get(key) is None else _str(payload, key)


def _int(payload: Mapping[str, Any], key: str) -> int:
    value = payload.get(key)
    if not _is_int(value):
        raise _malformed(key, "an integer")
    return value


def _opt_int(payload: Mapping[str, Any], key: str) -> int | None:
    return None if payload.get(key) is None else _int(payload, key)


def _bool(payload: Mapping[str, Any], key: str) -> bool:
    value = payload.get(key)
    if not isinstance(value, bool):
        raise _malformed(key, "a boolean")
    return value


def _obj(payload: Mapping[str, Any], key: str) -> Mapping[str, Any]:
    value = payload.get(key)
    if not isinstance(value, Mapping):
        raise _malformed(key, "an object")
    return value


def _objs(payload: Mapping[str, Any], key: str) -> list[Mapping[str, Any]]:
    value = payload.get(key)
    if not isinstance(value, list) or not all(isinstance(item, Mapping) for item in value):
        raise _malformed(key, "an array of objects")
    return value


def _strs(payload: Mapping[str, Any], key: str) -> tuple[str, ...]:
    value = payload.get(key)
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise _malformed(key, "an array of strings")
    return tuple(value)


def _timestamp(payload: Mapping[str, Any], key: str) -> datetime:
    try:
        return datetime.fromisoformat(_str(payload, key))
    except ValueError as exc:
        raise _malformed(key, "an ISO-8601 timestamp") from exc


def _attribution(payload: Mapping[str, Any]) -> TemporalAttribution | None:
    if payload.get("attribution") is None:
        return None
    raw = _obj(payload, "attribution")
    return TemporalAttribution(
        actor=_opt_str(raw, "actor"),
        source=_str(raw, "source"),
        operation=_opt_str(raw, "operation"),
        source_id=_opt_str(raw, "sourceId"),
    )


def _checkpoint(payload: Mapping[str, Any], key: str) -> ResolvedTemporalCheckpoint:
    raw = _obj(payload, key)
    return ResolvedTemporalCheckpoint(
        kind=_str(raw, "kind"), value=_opt_str(raw, "value"), generation=_int(raw, "generation")
    )


def parse_capability(payload: Mapping[str, Any]) -> TemporalCapability:
    """Parse the layer temporal capability response."""
    payload = _require_object(payload)
    d = _obj(payload, "deferred")
    return TemporalCapability(
        service_id=_str(payload, "serviceId"),
        layer_id=_int(payload, "layerId"),
        layer_name=_opt_str(payload, "layerName"),
        supports_history=_bool(payload, "supportsHistory"),
        supports_as_of=_bool(payload, "supportsAsOf"),
        temporal_column=_opt_str(payload, "temporalColumn"),
        cursor_kind=_str(payload, "cursorKind"),
        current_generation=_opt_int(payload, "currentGeneration"),
        deferred=TemporalDeferredCapabilities(
            _bool(d, "supportsDiff"),
            _bool(d, "supportsTimeline"),
            _bool(d, "supportsAttribution"),
            _bool(d, "supportsRollback"),
        ),
    )


def _feature_state(raw: Mapping[str, Any]) -> TemporalFeatureState:
    attrs = None if raw.get("attributes") is None else dict(_obj(raw, "attributes"))
    return TemporalFeatureState(_int(raw, "objectId"), _str(raw, "operation"), _timestamp(raw, "changedAt"), attrs)


def parse_as_of(payload: Mapping[str, Any]) -> TemporalAsOfResult:
    """Parse the as-of read response."""
    payload = _require_object(payload)
    return TemporalAsOfResult(
        service_id=_str(payload, "serviceId"),
        layer_id=_int(payload, "layerId"),
        requested_cursor_kind=_str(payload, "requestedCursorKind"),
        resolved_generation=_int(payload, "resolvedGeneration"),
        current_generation=_int(payload, "currentGeneration"),
        features=tuple(_feature_state(raw) for raw in _objs(payload, "features")),
    )


def _field_change(raw: Mapping[str, Any]) -> TemporalFieldChange:
    return TemporalFieldChange(_str(raw, "field"), raw.get("oldValue"), raw.get("newValue"), _bool(raw, "masked"))


def _feature_diff(raw: Mapping[str, Any]) -> TemporalFeatureDiff:
    return TemporalFeatureDiff(
        object_id=_int(raw, "objectId"),
        primary_class=_str(raw, "primaryClass"),
        classes=_strs(raw, "classes"),
        geometry_changed=_bool(raw, "geometryChanged"),
        field_changes=tuple(_field_change(item) for item in _objs(raw, "fieldChanges")),
        attribution=_attribution(raw),
    )


def parse_diff(payload: Mapping[str, Any]) -> TemporalDiffResult:
    """Parse one page of the layer diff response."""
    payload = _require_object(payload)
    s = _obj(payload, "summary")
    return TemporalDiffResult(
        service_id=_str(payload, "serviceId"),
        layer_id=_int(payload, "layerId"),
        from_checkpoint=_checkpoint(payload, "from"),
        to_checkpoint=_checkpoint(payload, "to"),
        summary=TemporalDiffSummary(
            _int(s, "added"),
            _int(s, "removed"),
            _int(s, "attributeChanged"),
            _int(s, "geometryChanged"),
            _int(s, "total"),
        ),
        changes=tuple(_feature_diff(raw) for raw in _objs(payload, "changes")),
        next_cursor=_opt_str(payload, "nextCursor"),
    )


def _revision(raw: Mapping[str, Any]) -> TemporalRevision:
    return TemporalRevision(
        _int(raw, "generation"), _str(raw, "operation"), _timestamp(raw, "changedAt"), _attribution(raw)
    )


def parse_timeline(payload: Mapping[str, Any]) -> TemporalTimeline:
    """Parse one page of a feature timeline response."""
    payload = _require_object(payload)
    return TemporalTimeline(
        service_id=_str(payload, "serviceId"),
        layer_id=_int(payload, "layerId"),
        object_id=_int(payload, "objectId"),
        current_generation=_int(payload, "currentGeneration"),
        revisions=tuple(_revision(raw) for raw in _objs(payload, "revisions")),
        next_cursor=_opt_str(payload, "nextCursor"),
    )


def _findings(payload: Mapping[str, Any], key: str) -> tuple[TemporalRollbackFinding, ...]:
    return tuple(
        TemporalRollbackFinding(code=_str(raw, "code"), severity=_str(raw, "severity"), message=_str(raw, "message"))
        for raw in _objs(payload, key)
    )


def parse_rollback_plan(payload: Mapping[str, Any]) -> TemporalRollbackPlan:
    """Parse the rollback plan response."""
    payload = _require_object(payload)
    return TemporalRollbackPlan(
        service_id=_str(payload, "serviceId"),
        layer_id=_int(payload, "layerId"),
        target_checkpoint=_checkpoint(payload, "targetCheckpoint"),
        current_generation=_int(payload, "currentGeneration"),
        state=_str(payload, "state"),
        affected_feature_count=_int(payload, "affectedFeatureCount"),
        validation_findings=_findings(payload, "validationFindings"),
        compatibility_findings=_findings(payload, "compatibilityFindings"),
        requires_approval=_bool(payload, "requiresApproval"),
    )


def parse_rollback_job(payload: Mapping[str, Any]) -> TemporalRollbackJob:
    """Parse the accepted rollback job response."""
    payload = _require_object(payload)
    return TemporalRollbackJob(
        job_id=_str(payload, "jobId"),
        service_id=_str(payload, "serviceId"),
        layer_id=_int(payload, "layerId"),
        target_checkpoint=_checkpoint(payload, "targetCheckpoint"),
        status=_str(payload, "status"),
    )
