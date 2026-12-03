"""Temporal data history protocol clients for Honua Server."""

from __future__ import annotations

from honua_sdk._client_protocol import SupportsAsyncRequest, SupportsSyncRequest

from ._base import _AsyncProtocol, _SyncProtocol
from ._temporal_codec import (
    build_as_of_params,
    build_diff_params,
    build_execute_body,
    build_plan_body,
    build_timeline_params,
    layer_path,
    parse_as_of,
    parse_capability,
    parse_diff,
    parse_rollback_job,
    parse_rollback_plan,
    parse_timeline,
    plan_layer,
    timeline_suffix,
)
from ._temporal_models import (
    ROLLBACK_STATE_SUPPORTED,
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

__all__ = [
    "ROLLBACK_STATE_SUPPORTED",
    "AsyncHonuaTemporalClient",
    "HonuaTemporalClient",
    "HonuaTemporalError",
    "ResolvedTemporalCheckpoint",
    "TemporalAsOfQuery",
    "TemporalAsOfResult",
    "TemporalAttribution",
    "TemporalCapability",
    "TemporalCheckpoint",
    "TemporalCheckpointKind",
    "TemporalDeferredCapabilities",
    "TemporalDiffQuery",
    "TemporalDiffResult",
    "TemporalDiffSummary",
    "TemporalFeatureDiff",
    "TemporalFeatureState",
    "TemporalFieldChange",
    "TemporalLayerRef",
    "TemporalPage",
    "TemporalRevision",
    "TemporalRollbackApproval",
    "TemporalRollbackFinding",
    "TemporalRollbackJob",
    "TemporalRollbackPlan",
    "TemporalTimeline",
]


# gen_sync: begin HonuaTemporalClient from AsyncHonuaTemporalClient
# AUTO-GENERATED from AsyncHonuaTemporalClient by scripts/gen_sync.py — do not edit by hand.
class HonuaTemporalClient(_SyncProtocol):
    """Synchronous client for Honua temporal data history endpoints."""

    def __init__(self, client: SupportsSyncRequest) -> None:
        super().__init__(client)

    def capabilities(self, layer: TemporalLayerRef) -> TemporalCapability:
        """Report temporal history support and primitives for a layer."""
        return parse_capability(self._json("GET", layer_path(layer, "capabilities")))

    def query_as_of(
        self,
        layer: TemporalLayerRef,
        query: TemporalAsOfQuery | None = None,
    ) -> TemporalAsOfResult:
        """Read collapsed feature changes as of a generation or timestamp cursor."""
        params = build_as_of_params(query)
        return parse_as_of(self._json("GET", layer_path(layer, "as-of"), params=params or None))

    def diff(self, layer: TemporalLayerRef, query: TemporalDiffQuery) -> TemporalDiffResult:
        """Diff a layer between two checkpoints."""
        params = build_diff_params(query)
        return parse_diff(self._json("GET", layer_path(layer, "diff"), params=params))

    def feature_timeline(
        self,
        layer: TemporalLayerRef,
        feature_id: int,
        *,
        page: TemporalPage | None = None,
    ) -> TemporalTimeline:
        """Read one feature's revision timeline."""
        path = layer_path(layer, timeline_suffix(feature_id))
        params = build_timeline_params(page)
        return parse_timeline(self._json("GET", path, params=params or None))

    def plan_rollback(
        self,
        layer: TemporalLayerRef,
        checkpoint: TemporalCheckpoint,
    ) -> TemporalRollbackPlan:
        """Plan a governed rollback to a target checkpoint without modifying data."""
        body = build_plan_body(checkpoint)
        return parse_rollback_plan(self._json("POST", layer_path(layer, "rollback/plan"), json_body=body))

    def execute_rollback(
        self,
        plan: TemporalRollbackPlan,
        approval: TemporalRollbackApproval,
    ) -> TemporalRollbackJob:
        """Submit an explicitly approved rollback plan as a forward corrective job."""
        body = build_execute_body(plan, approval)
        path = layer_path(plan_layer(plan), "rollback")
        return parse_rollback_job(self._json("POST", path, json_body=body))
# gen_sync: end HonuaTemporalClient


class AsyncHonuaTemporalClient(_AsyncProtocol):
    """Asynchronous client for Honua temporal data history endpoints."""

    def __init__(self, client: SupportsAsyncRequest) -> None:
        super().__init__(client)

    async def capabilities(self, layer: TemporalLayerRef) -> TemporalCapability:
        """Report temporal history support and primitives for a layer."""
        return parse_capability(await self._json("GET", layer_path(layer, "capabilities")))

    async def query_as_of(
        self,
        layer: TemporalLayerRef,
        query: TemporalAsOfQuery | None = None,
    ) -> TemporalAsOfResult:
        """Read collapsed feature changes as of a generation or timestamp cursor."""
        params = build_as_of_params(query)
        return parse_as_of(await self._json("GET", layer_path(layer, "as-of"), params=params or None))

    async def diff(self, layer: TemporalLayerRef, query: TemporalDiffQuery) -> TemporalDiffResult:
        """Diff a layer between two checkpoints."""
        params = build_diff_params(query)
        return parse_diff(await self._json("GET", layer_path(layer, "diff"), params=params))

    async def feature_timeline(
        self,
        layer: TemporalLayerRef,
        feature_id: int,
        *,
        page: TemporalPage | None = None,
    ) -> TemporalTimeline:
        """Read one feature's revision timeline."""
        path = layer_path(layer, timeline_suffix(feature_id))
        params = build_timeline_params(page)
        return parse_timeline(await self._json("GET", path, params=params or None))

    async def plan_rollback(
        self,
        layer: TemporalLayerRef,
        checkpoint: TemporalCheckpoint,
    ) -> TemporalRollbackPlan:
        """Plan a governed rollback to a target checkpoint without modifying data."""
        body = build_plan_body(checkpoint)
        return parse_rollback_plan(await self._json("POST", layer_path(layer, "rollback/plan"), json_body=body))

    async def execute_rollback(
        self,
        plan: TemporalRollbackPlan,
        approval: TemporalRollbackApproval,
    ) -> TemporalRollbackJob:
        """Submit an explicitly approved rollback plan as a forward corrective job."""
        body = build_execute_body(plan, approval)
        path = layer_path(plan_layer(plan), "rollback")
        return parse_rollback_job(await self._json("POST", path, json_body=body))
