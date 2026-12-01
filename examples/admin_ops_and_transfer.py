"""Runnable offline walkthrough of ``honua_admin`` alerts, webhooks, schedules, and transfers.

Uses ``httpx.MockTransport`` to exercise ``admin.alerts``, ``admin.webhooks``,
``admin.schedules``, ``admin.import_dataset()``, and ``admin.export_layer()``
without requiring a live server.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx

from honua_admin import (
    AlertChannelType,
    AlertEventQuery,
    AlertRuleRequest,
    AlertRuleTestRequest,
    AlertSuppressRequest,
    AlertZoneRequest,
    DatasetImportRequest,
    FileImportSource,
    HonuaAdminClient,
    LayerExportRequest,
    ScheduledExportRequest,
    ScheduledExportRunsQuery,
    ShareExportDestinationType,
    TransferPollOptions,
    WebhookDestinationConfig,
)


def _envelope(data: Any) -> dict[str, Any]:
    return {"success": True, "data": data, "message": "ok", "timestamp": "2026-12-01T10:00:00Z"}


_ZONE_BODY = {
    "zoneId": 101,
    "serviceId": "fleet",
    "zoneName": "Harbor Perimeter",
    "wkt": "POLYGON ((0 0, 1 0, 1 1, 0 1, 0 0))",
    "srid": 4326,
    "metadata": {"region": "oahu"},
    "isActive": True,
}

_RULE_BODY = {
    "ruleId": 202,
    "serviceId": "fleet",
    "layerId": 0,
    "zoneId": 101,
    "ruleName": "Harbor Entry",
    "triggerType": "enter",
    "conditionsJson": "{}",
    "cooldownSeconds": 120,
    "severity": "critical",
    "editionRequired": "pro",
    "channels": ["webhook"],
    "isActive": True,
}

_EVENT_BODY = {
    "eventId": 9001,
    "serviceId": "fleet",
    "layerId": 0,
    "objectId": 42,
    "ruleId": 202,
    "ruleName": "Harbor Entry",
    "triggerType": "enter",
    "severity": "critical",
    "occurredAt": "2026-12-01T10:04:00Z",
    "incidentStatus": "open",
    "incidentDurationMs": 5000,
    "lifecycleStatus": "new",
    "resourceRef": "fleet/0/42",
}

_SCHEDULE_BODY = {
    "exportId": "exp-1",
    "serviceName": "parcels",
    "serviceLayerIndex": 0,
    "displayName": "Nightly Parcels",
    "destinationType": "Webhook",
    "destinationStatus": "Supported",
    "destinationConfig": {"url": "https://hooks.example.com/parcels"},
    "format": "GeoJSON",
    "schedule": "0 2 * * *",
    "scheduleState": "Active",
    "createdAt": "2026-12-01T00:00:00Z",
    "updatedAt": "2026-12-01T00:00:00Z",
}

_RUN_BODY = {
    "runId": "run-1",
    "exportId": "exp-1",
    "triggerKind": "Manual",
    "status": "Succeeded",
    "triggeredAt": "2026-12-01T03:00:00Z",
    "resultArtifacts": ["https://storage.example.com/parcels.geojson"],
}

_JSON_ROUTES: dict[tuple[str, str], tuple[int, Any]] = {
    ("POST", "/api/v1/admin/alerts/zones"): (201, _envelope(_ZONE_BODY)),
    ("POST", "/api/v1/admin/alerts/rules/test"): (
        200,
        _envelope(
            {
                "isValid": True,
                "errors": [],
                "warnings": [],
                "deliveryChannels": [
                    {"channel": "webhook", "status": "configured", "isAllowed": True, "isConfigured": True, "message": "Ready"}
                ],
                "evaluatedAt": "2026-12-01T10:00:00Z",
            }
        ),
    ),
    ("POST", "/api/v1/admin/alerts/rules"): (201, _envelope(_RULE_BODY)),
    ("GET", "/api/v1/admin/alerts/rules/202/health"): (
        200,
        _envelope(
            {
                "ruleId": 202,
                "activeIncidentCount": 1,
                "recentTriggerCount": 2,
                "coolingDownFeatureCount": 0,
                "deliveryFailureCount": 0,
                "deadLetterCount": 0,
                "linkedEventIds": [9001],
                "deliveryChannels": [],
                "recentTriggers": [],
            }
        ),
    ),
    ("GET", "/api/v1/admin/observability/alerts"): (200, _envelope({"items": [_EVENT_BODY], "nextCursor": None})),
    ("POST", "/api/v1/admin/observability/alerts/9001/acknowledge"): (200, _envelope({**_EVENT_BODY, "lifecycleStatus": "acknowledged"})),
    ("POST", "/api/v1/admin/observability/alerts/9001/suppress"): (200, _envelope({**_EVENT_BODY, "lifecycleStatus": "suppressed"})),
    ("POST", "/api/v1/admin/observability/alerts/9001/resolve"): (200, _envelope({**_EVENT_BODY, "lifecycleStatus": "resolved"})),
    ("GET", "/api/v1/admin/alerts/channels"): (200, _envelope([{"channel": "webhook", "paused": False}])),
    ("POST", "/api/v1/admin/alerts/channels/webhook/pause"): (200, _envelope({"channel": "webhook", "paused": True})),
    ("POST", "/api/v1/admin/alerts/channels/webhook/resume"): (200, _envelope({"channel": "webhook", "paused": False})),
    ("POST", "/api/v1/admin/alerts/dispatch/redrive"): (200, _envelope({"redriven": 2})),
    ("POST", "/api/v1/admin/share/exports"): (201, _SCHEDULE_BODY),
    ("POST", "/api/v1/admin/share/exports/exp-1/trigger"): (202, _RUN_BODY),
    ("GET", "/api/v1/admin/share/exports/exp-1/runs"): (200, {"items": [_RUN_BODY], "nextCursor": None}),
    ("POST", "/api/v1/admin/share/exports/exp-1/pause"): (200, {**_SCHEDULE_BODY, "scheduleState": "Paused"}),
    ("POST", "/api/v1/admin/share/exports/exp-1/resume"): (200, {**_SCHEDULE_BODY, "scheduleState": "Active"}),
    ("POST", "/api/v1/admin/import/upload"): (
        202,
        _envelope(
            {
                "jobId": "imp-77",
                "message": "Queued",
                "statusUrl": "/api/v1/admin/import/jobs/imp-77",
                "cancelUrl": "/api/v1/admin/import/jobs/imp-77/cancel",
            }
        ),
    ),
    ("GET", "/api/v1/admin/import/jobs/imp-77"): (
        200,
        _envelope(
            {
                "jobId": "imp-77",
                "status": "completed",
                "tableName": "hydrants",
                "format": "GeoJSON",
                "featuresProcessed": 12,
            }
        ),
    ),
}


@dataclass(frozen=True)
class AdminOpsSummary:
    """Structured receipt produced by :func:`run_example`."""

    zone_id: int
    rule_id: int
    resolved_event_status: str
    redriven_count: int
    schedule_run_id: str
    imported_features: int
    exported_bytes: int


def build_mock_transport() -> httpx.MockTransport:
    """Build an ``httpx.MockTransport`` serving admin ops and transfer endpoints."""

    def handler(request: httpx.Request) -> httpx.Response:
        key = (request.method, request.url.path)
        if key == ("GET", "/api/v1/admin/services/parcels/layers/0/export"):
            body = b'{"type":"FeatureCollection","features":[]}'
            return httpx.Response(200, content=body, headers={"content-type": "application/geo+json"})
        if key == ("DELETE", "/api/v1/admin/share/exports/exp-1"):
            return httpx.Response(204)
        route = _JSON_ROUTES.get(key)
        if route is not None:
            status, payload = route
            return httpx.Response(status, json=payload)
        return httpx.Response(404, json={"error": {"code": 404, "message": f"No mock route for {key}"}})

    return httpx.MockTransport(handler)


def _run_alerts_and_webhooks(admin: HonuaAdminClient) -> tuple[int, int, str, int]:
    zone = admin.alerts.create_zone(
        AlertZoneRequest(service_id="fleet", zone_name="Harbor Perimeter", wkt="POLYGON ((0 0, 1 0, 1 1, 0 1, 0 0))", srid=4326)
    )
    rule_req = AlertRuleRequest(
        service_id="fleet",
        layer_id=0,
        zone_id=zone.zone_id,
        rule_name="Harbor Entry",
        trigger_type="enter",
        cooldown_seconds=120,
        severity="critical",
        channels=("webhook",),
    )
    admin.alerts.test_rule(AlertRuleTestRequest(rule=rule_req))
    rule = admin.alerts.create_rule(rule_req)
    admin.alerts.get_rule_health(rule.rule_id)

    events = admin.alerts.list_events(AlertEventQuery(service_id="fleet", severity=("critical",)))
    event_id = events.items[0].event_id
    admin.alerts.acknowledge_event(event_id, note="Notified")
    admin.alerts.suppress_event(event_id, AlertSuppressRequest(suppress_until="2026-12-01T18:00:00Z"))
    resolved = admin.alerts.resolve_event(event_id, note="Cleared")

    admin.webhooks.list()
    admin.webhooks.pause(AlertChannelType.WEBHOOK)
    admin.webhooks.resume(AlertChannelType.WEBHOOK)
    redriven = admin.webhooks.redrive_dead_letters(max_count=10)
    return zone.zone_id, rule.rule_id, resolved.lifecycle_status, redriven.redriven


def _run_schedules_and_transfer(admin: HonuaAdminClient) -> tuple[str, int, int]:
    dest = WebhookDestinationConfig(url="https://hooks.example.com/parcels").to_config_dict()
    sched = admin.schedules.create(
        ScheduledExportRequest(
            service_name="parcels",
            service_layer_index=0,
            display_name="Nightly Parcels",
            destination_type=ShareExportDestinationType.WEBHOOK,
            destination_config=dest,
            format="GeoJSON",
            schedule="0 2 * * *",
        )
    )
    run = admin.schedules.trigger(sched.export_id)
    admin.schedules.list_runs(sched.export_id, ScheduledExportRunsQuery(limit=5))
    admin.schedules.pause(sched.export_id)
    admin.schedules.resume(sched.export_id)
    admin.schedules.delete(sched.export_id)

    imp = admin.import_dataset(
        DatasetImportRequest(
            source=FileImportSource(file=b'{"type":"FeatureCollection","features":[]}', filename="hydrants.geojson"),
            table_name="hydrants",
            target_srid=4326,
        ),
        poll=TransferPollOptions(poll_interval=0.0, timeout=5.0),
    )
    exp = admin.export_layer(LayerExportRequest(service_name="parcels", layer_index=0, format="GeoJSON"))
    imported = imp.receipt.feature_count if imp.receipt is not None else 0
    return run.run_id, imported, exp.bytes_written


def run_example(transport: httpx.BaseTransport | None = None) -> AdminOpsSummary:
    """Execute alerts, webhook channels, schedules, and bulk transfer workflows offline."""
    active_transport = transport or build_mock_transport()
    with HonuaAdminClient("https://demo.honua.example", api_key="sample-key", transport=active_transport) as admin:
        zone_id, rule_id, resolved_status, redriven_count = _run_alerts_and_webhooks(admin)
        run_id, imported_features, exported_bytes = _run_schedules_and_transfer(admin)

    return AdminOpsSummary(
        zone_id=zone_id,
        rule_id=rule_id,
        resolved_event_status=resolved_status,
        redriven_count=redriven_count,
        schedule_run_id=run_id,
        imported_features=imported_features,
        exported_bytes=exported_bytes,
    )


def format_summary(summary: AdminOpsSummary) -> str:
    """Format an :class:`AdminOpsSummary` for terminal output."""
    return "\n".join(
        [
            f"Alerts: zone={summary.zone_id}, rule={summary.rule_id}, event_status={summary.resolved_event_status}",
            f"Webhooks: redriven={summary.redriven_count}",
            f"Schedules: triggered run={summary.schedule_run_id}",
            f"Transfers: imported={summary.imported_features} features, exported={summary.exported_bytes} B",
        ]
    )


def main() -> int:
    """Run the offline admin ops and bulk transfer example."""
    print(format_summary(run_example()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
