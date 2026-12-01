"""Runnable offline walkthrough of Temporal History, H3 Aggregation, and FeatureStream.

Uses ``httpx.MockTransport`` and a mock WebSocket connection factory to exercise
``HonuaTemporalClient`` (capabilities, as-of, diff, timeline, rollback), H3
hexagonal aggregation (FeatureServer ``query_h3`` and OGC ``h3``), and
``AsyncFeatureStreamClient`` (capabilities, snapshot/delta streaming, dynamic
subscribe/unsubscribe) with zero external server dependencies.
"""

from __future__ import annotations

import asyncio
import json
from collections import deque
from dataclasses import dataclass
from typing import Any

import httpx

from honua_sdk import HonuaClient
from honua_sdk.protocols import H3QueryOptions, H3StatisticDefinition
from honua_sdk.protocols.temporal import (
    TemporalAsOfQuery,
    TemporalCheckpoint,
    TemporalDiffQuery,
    TemporalLayerRef,
    TemporalPage,
    TemporalRollbackApproval,
)
from honua_sdk.realtime import (
    WS_CLOSE_NORMAL,
    AsyncFeatureStreamClient,
    FeatureChangeEvent,
    FeatureStreamConfig,
    SubscriptionFilter,
    WebSocketClosedError,
    WebSocketConnectRequest,
)

_TEMPORAL_ROUTES: dict[tuple[str, str], dict[str, Any]] = {
    ("GET", "/api/v1/temporal/services/parks/layers/0/capabilities"): {
        "serviceId": "parks",
        "layerId": 0,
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
    },
    ("GET", "/api/v1/temporal/services/parks/layers/0/as-of"): {
        "serviceId": "parks",
        "layerId": 0,
        "requestedCursorKind": "Generation",
        "resolvedGeneration": 10,
        "currentGeneration": 42,
        "features": [
            {"objectId": 101, "operation": "Update", "changedAt": "2026-05-01T12:30:00Z", "attributes": {"name": "Diamond Head"}}
        ],
    },
    ("GET", "/api/v1/temporal/services/parks/layers/0/diff"): {
        "serviceId": "parks",
        "layerId": 0,
        "from": {"kind": "Generation", "generation": 10},
        "to": {"kind": "Named", "value": "release-12", "generation": 42},
        "summary": {"added": 1, "removed": 0, "attributeChanged": 1, "geometryChanged": 0, "total": 2},
        "changes": [
            {
                "objectId": 101,
                "primaryClass": "AttributeChanged",
                "classes": ["AttributeChanged"],
                "geometryChanged": False,
                "fieldChanges": [{"field": "name", "oldValue": "Old Trail", "newValue": "Diamond Head", "masked": False}],
                "attribution": {"actor": "alice", "source": "EditSession", "operation": "applyEdits", "sourceId": "s-1"},
            }
        ],
        "nextCursor": None,
    },
    ("GET", "/api/v1/temporal/services/parks/layers/0/features/101/timeline"): {
        "serviceId": "parks",
        "layerId": 0,
        "objectId": 101,
        "currentGeneration": 42,
        "revisions": [
            {"generation": 10, "operation": "Insert", "changedAt": "2026-05-01T10:00:00Z", "attribution": None},
            {"generation": 42, "operation": "Update", "changedAt": "2026-05-02T11:00:00Z", "attribution": None},
        ],
        "nextCursor": None,
    },
    ("POST", "/api/v1/temporal/services/parks/layers/0/rollback/plan"): {
        "serviceId": "parks",
        "layerId": 0,
        "targetCheckpoint": {"kind": "Named", "value": "release-12", "generation": 10},
        "currentGeneration": 42,
        "state": "Supported",
        "affectedFeatureCount": 2,
        "validationFindings": [],
        "compatibilityFindings": [],
        "requiresApproval": True,
    },
    ("POST", "/api/v1/temporal/services/parks/layers/0/rollback"): {
        "jobId": "rb-job-9",
        "serviceId": "parks",
        "layerId": 0,
        "targetCheckpoint": {"kind": "Named", "value": "release-12", "generation": 10},
        "status": "Accepted",
    },
}

_H3_ROUTES: dict[tuple[str, str], dict[str, Any]] = {
    ("GET", "/rest/services/incidents/FeatureServer/0/queryH3"): {
        "features": [
            {
                "attributes": {"cellIndex": "86283473fffffff", "count": 7, "total_impact": 42.5},
                "geometry": {"rings": [[[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 0.0]]]},
            }
        ],
        "exceededTransferLimit": False,
    },
    ("GET", "/ogc/features/collections/incidents/h3"): {
        "type": "FeatureCollection",
        "numberReturned": 2,
        "features": [
            {"type": "Feature", "geometry": None, "properties": {"cellIndex": "86283473fffffff", "count": 7}},
            {"type": "Feature", "geometry": None, "properties": {"cellIndex": "86283477fffffff", "count": 3}},
        ],
    },
}

_STREAM_CAPS_PAYLOAD: dict[str, Any] = {
    "success": True,
    "data": {
        "enabled": True,
        "edition": "Pro",
        "minimumEdition": "Pro",
        "transports": ["websocket"],
        "filterFamilies": ["layer", "bbox", "attribute"],
        "replaySupported": True,
        "cursorRetentionLimit": 10000,
        "heartbeatIntervalSeconds": 30.0,
        "maxConcurrentSessions": 64,
        "deleteBeforeImages": True,
        "modes": ["delta", "snapshot", "snapshot-then-delta"],
        "subscriptionSequence": True,
        "maxSnapshotFeatures": 5000,
        "maxSnapshotScanRows": 20000,
        "maxSnapshotBytes": 4194304,
        "serverVersion": "2026.2.0",
        "layers": [],
    },
}


@dataclass(frozen=True)
class TemporalH3RealtimeSummary:
    """Structured receipt produced by :func:`run_example`."""

    as_of_features: int
    diff_total: int
    timeline_revisions: int
    rollback_job_id: str
    fs_h3_cells: int
    ogc_h3_cells: int
    stream_enabled: bool
    stream_change_count: int
    last_resume_cursor: str | None


class _MockWebSocket:
    """Scripted in-memory WebSocket connection for offline FeatureStream runs."""

    def __init__(self, frames: list[str]) -> None:
        self._incoming: deque[str] = deque(frames)
        self.sent: list[str] = []

    async def send(self, data: str) -> None:
        self.sent.append(data)

    async def recv(self) -> str:
        if not self._incoming:
            raise WebSocketClosedError(WS_CLOSE_NORMAL, "eof")
        return self._incoming.popleft()

    async def close(self, code: int = WS_CLOSE_NORMAL, reason: str = "") -> None:
        del code, reason


def build_mock_transport() -> httpx.MockTransport:
    """Build an ``httpx.MockTransport`` serving Temporal, H3, and stream capabilities."""
    routes = {**_TEMPORAL_ROUTES, **_H3_ROUTES, ("GET", "/api/v1/streaming/features/capabilities"): _STREAM_CAPS_PAYLOAD}

    def handler(request: httpx.Request) -> httpx.Response:
        body = routes.get((request.method, request.url.path))
        if body is not None:
            return httpx.Response(200, json=body)
        return httpx.Response(404, json={"error": {"code": 404, "message": f"No mock route for {request.url.path}"}})

    return httpx.MockTransport(handler)


def _run_temporal_and_h3(transport: httpx.BaseTransport) -> tuple[int, int, int, str, int, int]:
    layer = TemporalLayerRef(service_id="parks", layer_id=0)
    with HonuaClient("https://demo.honua.example", transport=transport) as client:
        temporal = client.temporal()
        temporal.capabilities(layer)
        as_of = temporal.query_as_of(layer, TemporalAsOfQuery(generation=10, limit=50))
        diff = temporal.diff(
            layer,
            TemporalDiffQuery(
                from_checkpoint=TemporalCheckpoint.at_generation(10),
                to_checkpoint=TemporalCheckpoint.named("release-12"),
                page=TemporalPage(limit=50),
            ),
        )
        timeline = temporal.feature_timeline(layer, feature_id=101, page=TemporalPage(limit=10))
        plan = temporal.plan_rollback(layer, TemporalCheckpoint.named("release-12"))
        job = temporal.execute_rollback(plan, TemporalRollbackApproval(reason="Revert sample import"))

        fs_h3 = client.feature_server("incidents").query_h3(
            layer_id=0,
            resolution=6,
            options=H3QueryOptions(
                where="status = 'open'",
                k_ring_distance=1,
                out_statistics=(H3StatisticDefinition("sum", "impact_score", "total_impact"),),
            ),
        )
        ogc_h3 = client.ogc_features().collection("incidents").h3(resolution=6)

    return len(as_of.features), diff.summary.total, len(timeline.revisions), job.job_id, len(fs_h3.cells), len(ogc_h3.cells)


_SCRIPTED_STREAM_FRAMES: tuple[str, ...] = (
    json.dumps({"type": "status", "status": "connected", "message": "ready", "sessionId": "sess-1"}),
    json.dumps(
        {
            "type": "feature-change",
            "eventId": "ev-1",
            "cursor": 101,
            "resumeCursor": "features:101",
            "sequence": 1,
            "timestamp": "2026-06-01T00:00:00Z",
            "serviceId": "incidents",
            "layerId": 0,
            "featureId": "f-101",
            "objectId": 101,
            "operation": "update",
            "protocol": "grpc",
            "requestId": "req-1",
        }
    ),
)


async def _connect_mock_stream(request: WebSocketConnectRequest) -> _MockWebSocket:
    del request
    return _MockWebSocket(list(_SCRIPTED_STREAM_FRAMES))


async def _consume_first_change(stream: AsyncFeatureStreamClient) -> int:
    async for event in stream:
        if isinstance(event, FeatureChangeEvent):
            return 1
    return 0


async def _run_feature_stream(transport: httpx.AsyncBaseTransport) -> tuple[bool, int, str | None]:
    async with httpx.AsyncClient(transport=transport) as http_client:
        config = FeatureStreamConfig(
            base_url="https://demo.honua.example",
            subscription=SubscriptionFilter(service_id="incidents", layer_ids=(0,), mode="snapshot-then-delta"),
            connection_factory=_connect_mock_stream,
            http_client=http_client,
            heartbeat_interval_seconds=None,
            heartbeat_timeout_seconds=None,
        )
        stream = AsyncFeatureStreamClient(config)
        caps = await stream.get_capabilities()
        async with stream:
            sub_id = await stream.subscribe(SubscriptionFilter(service_id="fleet", layer_ids=(1,)), subscription_id="fleet-1")
            changes = await _consume_first_change(stream)
            await stream.unsubscribe(sub_id)
        return caps.enabled, changes, stream.last_resume_cursor


def run_example(transport: httpx.BaseTransport | None = None) -> TemporalH3RealtimeSummary:
    """Execute Temporal, H3, and WebSocket FeatureStream workflows offline."""
    sync_transport = transport or build_mock_transport()
    as_of_n, diff_total, rev_n, rollback_job_id, fs_cells, ogc_cells = _run_temporal_and_h3(sync_transport)
    async_transport = httpx.MockTransport(lambda req: httpx.Response(200, json=_STREAM_CAPS_PAYLOAD))
    stream_enabled, change_count, last_cursor = asyncio.run(_run_feature_stream(async_transport))

    return TemporalH3RealtimeSummary(
        as_of_features=as_of_n,
        diff_total=diff_total,
        timeline_revisions=rev_n,
        rollback_job_id=rollback_job_id,
        fs_h3_cells=fs_cells,
        ogc_h3_cells=ogc_cells,
        stream_enabled=stream_enabled,
        stream_change_count=change_count,
        last_resume_cursor=last_cursor,
    )


def format_summary(summary: TemporalH3RealtimeSummary) -> str:
    """Format a :class:`TemporalH3RealtimeSummary` for terminal output."""
    return "\n".join(
        [
            f"Temporal: as-of={summary.as_of_features}, diff_total={summary.diff_total}, revisions={summary.timeline_revisions}, rollback={summary.rollback_job_id}",
            f"H3 aggregation: FeatureServer cells={summary.fs_h3_cells}, OGC cells={summary.ogc_h3_cells}",
            f"FeatureStream: enabled={summary.stream_enabled}, changes={summary.stream_change_count}, cursor={summary.last_resume_cursor}",
        ]
    )


def main() -> int:
    """Run the offline temporal, H3, and realtime example."""
    print(format_summary(run_example()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
