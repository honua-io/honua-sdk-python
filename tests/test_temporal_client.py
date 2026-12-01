"""Tests for HonuaTemporalClient and AsyncHonuaTemporalClient."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk.errors import HonuaAuthError, HonuaHttpError
from honua_sdk.protocols.temporal import (
    AsyncHonuaTemporalClient,
    HonuaTemporalClient,
    HonuaTemporalError,
    ResolvedTemporalCheckpoint,
    TemporalAsOfQuery,
    TemporalCheckpoint,
    TemporalDiffQuery,
    TemporalLayerRef,
    TemporalPage,
    TemporalRollbackApproval,
    TemporalRollbackPlan,
)

_CAPABILITY_BODY = {
    "serviceId": "parks/v1",
    "layerId": 3,
    "layerName": "Trails",
    "supportsHistory": True,
    "supportsAsOf": True,
    "temporalColumn": "valid_from",
    "cursorKind": "Generation",
    "currentGeneration": 42,
    "deferred": {
        "supportsDiff": True,
        "supportsTimeline": True,
        "supportsAttribution": True,
        "supportsRollback": True,
    },
}

_AS_OF_BODY = {
    "serviceId": "parks",
    "layerId": 0,
    "requestedCursorKind": "Generation",
    "resolvedGeneration": 10,
    "currentGeneration": 42,
    "features": [
        {
            "objectId": 101,
            "operation": "Update",
            "changedAt": "2026-05-01T12:30:00.000Z",
            "attributes": {"name": "Diamond Head", "miles": 1.6},
        },
        {
            "objectId": 102,
            "operation": "Delete",
            "changedAt": "2026-05-01T12:31:00.000Z",
        },
    ],
}

_DIFF_BODY = {
    "serviceId": "parks",
    "layerId": 0,
    "from": {"kind": "Generation", "generation": 10},
    "to": {"kind": "Named", "value": "release-12", "generation": 42},
    "summary": {"added": 1, "removed": 0, "attributeChanged": 1, "geometryChanged": 1, "total": 2},
    "changes": [
        {
            "objectId": 101,
            "primaryClass": "AttributeChanged",
            "classes": ["AttributeChanged", "GeometryChanged"],
            "geometryChanged": True,
            "fieldChanges": [
                {"field": "name", "oldValue": "Old", "newValue": "New", "masked": False},
                {"field": "owner", "masked": True},
            ],
            "attribution": {
                "actor": "alice",
                "source": "EditSession",
                "operation": "applyEdits",
                "sourceId": "sess-7",
            },
        }
    ],
    "nextCursor": "cursor-2",
}

_TIMELINE_BODY = {
    "serviceId": "parks",
    "layerId": 0,
    "objectId": 101,
    "currentGeneration": 42,
    "revisions": [
        {
            "generation": 12,
            "operation": "Insert",
            "changedAt": "2026-05-01T10:00:00.000Z",
            "attribution": None,
        },
        {
            "generation": 42,
            "operation": "Update",
            "changedAt": "2026-05-02T11:00:00.000Z",
            "attribution": {"actor": "bob", "source": "Import", "operation": "load", "sourceId": "imp-1"},
        },
    ],
    "nextCursor": "rev-next",
}

_PLAN_BODY = {
    "serviceId": "parks",
    "layerId": 0,
    "targetCheckpoint": {"kind": "Named", "value": "release-12", "generation": 10},
    "currentGeneration": 42,
    "state": "Supported",
    "affectedFeatureCount": 5,
    "validationFindings": [{"code": "GEN_OK", "severity": "Info", "message": "Checkpoint verified."}],
    "compatibilityFindings": [{"code": "ATTR_DROP", "severity": "Warning", "message": "Field added after target."}],
    "requiresApproval": True,
}

_JOB_BODY = {
    "jobId": "rb-job-99",
    "serviceId": "parks",
    "layerId": 0,
    "targetCheckpoint": {"kind": "Generation", "generation": 10},
    "status": "Queued",
}


def _make_sync(handler: Any) -> tuple[HonuaClient, HonuaTemporalClient]:
    client = HonuaClient("https://example.test", transport=httpx.MockTransport(handler))
    return client, HonuaTemporalClient(client)


def _make_async(handler: Any) -> tuple[AsyncHonuaClient, AsyncHonuaTemporalClient]:
    client = AsyncHonuaClient("https://example.test", transport=httpx.MockTransport(handler))
    return client, AsyncHonuaTemporalClient(client)


def test_capabilities_encodes_service_id_and_parses_response() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=_CAPABILITY_BODY)

    client, temporal = _make_sync(handler)
    try:
        cap = temporal.capabilities(TemporalLayerRef("parks/v1", 3))
    finally:
        client.close()

    assert seen[0].method == "GET"
    assert seen[0].url.raw_path == b"/api/v1/temporal/services/parks%2Fv1/layers/3/capabilities"
    assert cap.service_id == "parks/v1"
    assert cap.layer_id == 3
    assert cap.layer_name == "Trails"
    assert cap.supports_history is True
    assert cap.supports_as_of is True
    assert cap.temporal_column == "valid_from"
    assert cap.cursor_kind == "Generation"
    assert cap.current_generation == 42
    assert cap.deferred.supports_diff is True
    assert cap.deferred.supports_rollback is True


def test_query_as_of_default_generation_and_timestamp() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=_AS_OF_BODY)

    client, temporal = _make_sync(handler)
    layer = TemporalLayerRef("parks", 0)
    try:
        r0 = temporal.query_as_of(layer)
        r1 = temporal.query_as_of(layer, TemporalAsOfQuery(generation=10, limit=50))
        r2 = temporal.query_as_of(layer, TemporalAsOfQuery(timestamp=datetime(2026, 5, 1, 12, 0, tzinfo=UTC)))
    finally:
        client.close()

    assert seen[0].url.path == "/api/v1/temporal/services/parks/layers/0/as-of"
    assert dict(seen[0].url.params) == {}
    assert dict(seen[1].url.params) == {"generation": "10", "limit": "50"}
    assert dict(seen[2].url.params) == {"timestamp": "2026-05-01T12:00:00+00:00"}
    assert r0.resolved_generation == 10
    assert r1.features[0].object_id == 101
    assert r1.features[0].attributes == {"name": "Diamond Head", "miles": 1.6}
    assert r1.features[0].changed_at == datetime(2026, 5, 1, 12, 30, tzinfo=UTC)
    assert r2.features[1].attributes is None


def test_diff_and_feature_timeline_requests_and_parsing() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.endswith("/diff"):
            return httpx.Response(200, json=_DIFF_BODY)
        return httpx.Response(200, json=_TIMELINE_BODY)

    client, temporal = _make_sync(handler)
    layer = TemporalLayerRef("parks", 0)
    try:
        diff = temporal.diff(
            layer,
            TemporalDiffQuery(
                from_checkpoint=TemporalCheckpoint.at_generation(10),
                to_checkpoint=TemporalCheckpoint.named("release-12"),
                page=TemporalPage(limit=25, cursor="c1"),
            ),
        )
        timeline = temporal.feature_timeline(layer, 101, page=TemporalPage(limit=10, cursor="t1"))
        timeline_default = temporal.feature_timeline(layer, 101)
    finally:
        client.close()

    assert seen[0].url.path == "/api/v1/temporal/services/parks/layers/0/diff"
    assert dict(seen[0].url.params) == {"from": "10", "to": "Named:release-12", "limit": "25", "cursor": "c1"}
    assert diff.from_checkpoint == ResolvedTemporalCheckpoint("Generation", None, 10)
    assert diff.to_checkpoint == ResolvedTemporalCheckpoint("Named", "release-12", 42)
    assert diff.summary.total == 2
    assert diff.changes[0].classes == ("AttributeChanged", "GeometryChanged")
    assert diff.changes[0].field_changes[1].masked is True
    assert diff.changes[0].attribution is not None
    assert diff.changes[0].attribution.source == "EditSession"
    assert diff.next_cursor == "cursor-2"

    assert seen[1].url.path == "/api/v1/temporal/services/parks/layers/0/features/101/timeline"
    assert dict(seen[1].url.params) == {"limit": "10", "cursor": "t1"}
    assert dict(seen[2].url.params) == {}
    assert timeline.object_id == 101
    assert timeline.revisions[0].attribution is None
    assert timeline.revisions[1].attribution is not None
    assert timeline.revisions[1].attribution.actor == "bob"
    assert timeline_default.next_cursor == "rev-next"


def test_plan_and_execute_rollback_flow_and_202_accepted() -> None:
    seen: list[tuple[str, str, dict[str, Any]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path, json.loads(request.content.decode())))
        if request.url.path.endswith("/rollback/plan"):
            return httpx.Response(200, json=_PLAN_BODY)
        return httpx.Response(202, json=_JOB_BODY)

    client, temporal = _make_sync(handler)
    layer = TemporalLayerRef("parks", 0)
    try:
        plan = temporal.plan_rollback(layer, TemporalCheckpoint.named("release-12"))
        job = temporal.execute_rollback(plan, TemporalRollbackApproval(reason="revert bad import"))
        job_no_reason = temporal.execute_rollback(plan, TemporalRollbackApproval())
    finally:
        client.close()

    assert plan.is_executable is True
    assert plan.affected_feature_count == 5
    assert plan.validation_findings[0].code == "GEN_OK"
    assert plan.compatibility_findings[0].severity == "Warning"
    assert seen[0] == (
        "POST",
        "/api/v1/temporal/services/parks/layers/0/rollback/plan",
        {"checkpoint": {"kind": "Named", "value": "release-12"}},
    )
    assert seen[1] == (
        "POST",
        "/api/v1/temporal/services/parks/layers/0/rollback",
        {"checkpoint": {"kind": "Generation", "generation": 10}, "approved": True, "reason": "revert bad import"},
    )
    assert seen[2] == (
        "POST",
        "/api/v1/temporal/services/parks/layers/0/rollback",
        {"checkpoint": {"kind": "Generation", "generation": 10}, "approved": True},
    )
    assert job.job_id == "rb-job-99"
    assert job.status == "Queued"
    assert job_no_reason.target_checkpoint.generation == 10


def test_execute_rollback_blocks_non_executable_plan_without_network_call() -> None:
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(202, json=_JOB_BODY)

    blocked = TemporalRollbackPlan(
        service_id="parks",
        layer_id=0,
        target_checkpoint=ResolvedTemporalCheckpoint("Generation", None, 10),
        current_generation=42,
        state="Blocked",
        affected_feature_count=5,
        validation_findings=(),
        compatibility_findings=(),
        requires_approval=True,
    )
    client, temporal = _make_sync(handler)
    try:
        assert blocked.is_executable is False
        with pytest.raises(HonuaTemporalError, match="not runnable automatically"):
            temporal.execute_rollback(blocked, TemporalRollbackApproval(reason="override"))
    finally:
        client.close()

    assert calls == 0


@pytest.mark.parametrize(
    ("status", "exc_type"),
    [(400, HonuaHttpError), (401, HonuaAuthError), (404, HonuaHttpError), (409, HonuaHttpError)],
)
def test_http_errors_map_through_honua_error_taxonomy(status: int, exc_type: type[Exception]) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json={"title": "Error", "status": status, "detail": "temporal error"})

    client, temporal = _make_sync(handler)
    try:
        with pytest.raises(exc_type) as exc_info:
            temporal.capabilities(TemporalLayerRef("parks", 0))
    finally:
        client.close()

    assert getattr(exc_info.value, "status_code", None) == status


@pytest.mark.anyio
async def test_async_client_full_surface() -> None:
    seen: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path))
        path = request.url.path
        if path.endswith("/capabilities"):
            return httpx.Response(200, json=_CAPABILITY_BODY)
        if path.endswith("/as-of"):
            return httpx.Response(200, json=_AS_OF_BODY)
        if path.endswith("/diff"):
            return httpx.Response(200, json=_DIFF_BODY)
        if path.endswith("/timeline"):
            return httpx.Response(200, json=_TIMELINE_BODY)
        if path.endswith("/rollback/plan"):
            return httpx.Response(200, json=_PLAN_BODY)
        return httpx.Response(202, json=_JOB_BODY)

    client, temporal = _make_async(handler)
    layer = TemporalLayerRef("parks", 0)
    try:
        cap = await temporal.capabilities(layer)
        as_of = await temporal.query_as_of(layer, TemporalAsOfQuery(generation=10))
        diff = await temporal.diff(layer, TemporalDiffQuery(from_checkpoint=TemporalCheckpoint.at_generation(10)))
        timeline = await temporal.feature_timeline(layer, 101)
        plan = await temporal.plan_rollback(layer, TemporalCheckpoint.at_generation(10))
        job = await temporal.execute_rollback(plan, TemporalRollbackApproval(reason="async revert"))
    finally:
        await client.close()

    assert cap.supports_history is True
    assert as_of.resolved_generation == 10
    assert diff.summary.added == 1
    assert timeline.object_id == 101
    assert plan.is_executable is True
    assert job.job_id == "rb-job-99"
    assert seen == [
        ("GET", "/api/v1/temporal/services/parks/layers/0/capabilities"),
        ("GET", "/api/v1/temporal/services/parks/layers/0/as-of"),
        ("GET", "/api/v1/temporal/services/parks/layers/0/diff"),
        ("GET", "/api/v1/temporal/services/parks/layers/0/features/101/timeline"),
        ("POST", "/api/v1/temporal/services/parks/layers/0/rollback/plan"),
        ("POST", "/api/v1/temporal/services/parks/layers/0/rollback"),
    ]
