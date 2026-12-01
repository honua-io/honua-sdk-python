"""Unit tests for Honua Admin AlertsClient and AsyncAlertsClient."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest

from honua_admin import AsyncHonuaAdminClient, HonuaAdminClient
from honua_admin.alerts import (
    AlertChannelValidation,
    AlertDispatchRedriveResult,
    AlertEvent,
    AlertEventPage,
    AlertEventQuery,
    AlertRule,
    AlertRuleDeliveryHealth,
    AlertRuleEventPage,
    AlertRuleEventsQuery,
    AlertRuleHealth,
    AlertRuleRequest,
    AlertRuleTestRequest,
    AlertRuleTestResult,
    AlertRuleTriggerEvent,
    AlertsClient,
    AlertSuppressRequest,
    AlertZone,
    AlertZoneRequest,
    AsyncAlertsClient,
)

_ZONE_PAYLOAD: dict[str, Any] = {
    "zoneId": 101,
    "serviceId": "fleet",
    "zoneName": "Port Perimeter",
    "wkt": "POLYGON ((0 0, 1 0, 1 1, 0 1, 0 0))",
    "srid": 4326,
    "metadata": {"region": "pacific"},
    "isActive": True,
}

_RULE_PAYLOAD: dict[str, Any] = {
    "ruleId": 202,
    "serviceId": "fleet",
    "layerId": 1,
    "zoneId": 101,
    "ruleName": "Geofence Entry",
    "triggerType": "enter",
    "conditionsJson": '{"speedKph": 50}',
    "cooldownSeconds": 120,
    "severity": "critical",
    "editionRequired": "pro",
    "channels": ["webhook", "slack"],
    "isActive": True,
}

_TEST_RESULT_PAYLOAD: dict[str, Any] = {
    "isValid": True,
    "errors": [],
    "warnings": ["Cooldown below 60s may increase volume"],
    "deliveryChannels": [
        {
            "channel": "webhook",
            "status": "configured",
            "isAllowed": True,
            "isConfigured": True,
            "message": "Ready",
        }
    ],
    "evaluatedAt": "2026-12-01T10:00:00Z",
}

_RULE_HEALTH_PAYLOAD: dict[str, Any] = {
    "ruleId": 202,
    "lastEvaluatedAt": "2026-12-01T10:05:00Z",
    "lastTriggeredAt": "2026-12-01T10:04:00Z",
    "activeIncidentCount": 2,
    "recentTriggerCount": 5,
    "coolingDownFeatureCount": 1,
    "nextCooldownExpiresAt": "2026-12-01T10:06:00Z",
    "deliveryFailureCount": 1,
    "deadLetterCount": 0,
    "linkedEventIds": [9001, 9002],
    "deliveryChannels": [
        {
            "channel": "webhook",
            "status": "configured",
            "pendingCount": 0,
            "processingCount": 0,
            "deliveredCount": 5,
            "failedCount": 1,
            "deadLetterCount": 0,
            "lastAttemptAt": "2026-12-01T10:04:01Z",
            "lastDeliveredAt": "2026-12-01T10:04:02Z",
            "lastError": None,
        }
    ],
    "recentTriggers": [
        {
            "eventId": 9001,
            "triggerType": "enter",
            "severity": "critical",
            "occurredAt": "2026-12-01T10:04:00Z",
            "incidentStatus": "open",
            "lifecycleStatus": "new",
            "resourceRef": "fleet/1/42",
        }
    ],
}

_RULE_EVENT_PAGE_PAYLOAD: dict[str, Any] = {
    "ruleId": 202,
    "items": _RULE_HEALTH_PAYLOAD["recentTriggers"],
    "nextCursor": "cur-next",
}

_OBS_EVENT_PAYLOAD: dict[str, Any] = {
    "eventId": 9001,
    "ruleId": 202,
    "ruleName": "Geofence Entry",
    "zoneId": 101,
    "serviceId": "fleet",
    "layerId": 1,
    "objectId": 42,
    "triggerType": "enter",
    "severity": "critical",
    "occurredAt": "2026-12-01T10:04:00Z",
    "incidentStatus": "open",
    "incidentDurationMs": 15000,
    "lifecycleStatus": "acknowledged",
    "acknowledgedAt": "2026-12-01T10:05:00Z",
    "acknowledgedBy": "ops@honua.io",
    "suppressedUntil": None,
    "resolvedAt": None,
    "resolvedBy": None,
    "resourceRef": "fleet/1/42",
}


def _envelope(data: Any) -> dict[str, Any]:
    return {"success": True, "data": data, "message": "ok", "timestamp": "2026-12-01T10:00:00Z"}


def _build_alerts_router(recorded: list[tuple[str, str, str, Any, dict[str, str]]]) -> httpx.MockTransport:
    def _handler(request: httpx.Request) -> httpx.Response:
        raw_body = request.content.decode("utf-8") if request.content else None
        parsed_body = json.loads(raw_body) if raw_body else None
        recorded.append(
            (request.method, request.url.path, str(request.url.query.decode("utf-8")), parsed_body, dict(request.headers))
        )
        path, method = request.url.path, request.method

        routes: dict[tuple[str, str], tuple[int, Any]] = {
            ("GET", "/api/v1/admin/alerts/zones"): (200, _envelope([_ZONE_PAYLOAD])),
            ("POST", "/api/v1/admin/alerts/zones"): (200, _envelope(_ZONE_PAYLOAD)),
            ("GET", "/api/v1/admin/alerts/zones/101"): (200, _envelope(_ZONE_PAYLOAD)),
            ("PUT", "/api/v1/admin/alerts/zones/101"): (200, _envelope(_ZONE_PAYLOAD)),
            ("DELETE", "/api/v1/admin/alerts/zones/101"): (200, _envelope(None)),
            ("GET", "/api/v1/admin/alerts/rules"): (200, _envelope([_RULE_PAYLOAD])),
            ("POST", "/api/v1/admin/alerts/rules"): (200, _envelope(_RULE_PAYLOAD)),
            ("POST", "/api/v1/admin/alerts/rules/test"): (200, _envelope(_TEST_RESULT_PAYLOAD)),
            ("GET", "/api/v1/admin/alerts/rules/202"): (200, _envelope(_RULE_PAYLOAD)),
            ("PUT", "/api/v1/admin/alerts/rules/202"): (200, _envelope(_RULE_PAYLOAD)),
            ("DELETE", "/api/v1/admin/alerts/rules/202"): (200, _envelope(None)),
            ("GET", "/api/v1/admin/alerts/rules/202/health"): (200, _envelope(_RULE_HEALTH_PAYLOAD)),
            ("GET", "/api/v1/admin/alerts/rules/202/events"): (200, _envelope(_RULE_EVENT_PAGE_PAYLOAD)),
            ("POST", "/api/v1/admin/alerts/dispatch/redrive"): (200, _envelope({"redriven": 3})),
            ("GET", "/api/v1/admin/observability/alerts"): (
                200,
                {"items": [_OBS_EVENT_PAYLOAD], "nextCursor": "obs-2", "evidencePosture": {"sourceId": "alert_events"}},
            ),
            ("GET", "/api/v1/admin/observability/alerts/9001"): (200, _OBS_EVENT_PAYLOAD),
            ("POST", "/api/v1/admin/observability/alerts/9001/acknowledge"): (200, _OBS_EVENT_PAYLOAD),
            ("POST", "/api/v1/admin/observability/alerts/9001/resolve"): (
                200,
                {**_OBS_EVENT_PAYLOAD, "lifecycleStatus": "resolved", "resolvedBy": "ops@honua.io"},
            ),
        }
        if (method, path) in routes:
            code, payload = routes[(method, path)]
            return httpx.Response(code, json=payload)
        if path == "/api/v1/admin/alerts/rules/202/enabled" and method == "PUT":
            return httpx.Response(200, json=_envelope({**_RULE_PAYLOAD, "isActive": bool(parsed_body["enabled"])}))
        if path == "/api/v1/admin/observability/alerts/9001/suppress" and method == "POST":
            return httpx.Response(
                200,
                json={**_OBS_EVENT_PAYLOAD, "lifecycleStatus": "suppressed", "suppressedUntil": parsed_body["suppressUntil"]},
            )
        return httpx.Response(404, json={"detail": f"Unmatched {method} {path}"})

    return httpx.MockTransport(_handler)


def test_sync_alerts_zones_and_rules_crud() -> None:
    recorded: list[tuple[str, str, str, Any, dict[str, str]]] = []
    admin = HonuaAdminClient("https://admin.example.com", api_key="k", transport=_build_alerts_router(recorded))
    alerts = AlertsClient(admin)
    try:
        zone_req = AlertZoneRequest(
            service_id="fleet",
            zone_name="Port Perimeter",
            wkt="POLYGON ((0 0, 1 0, 1 1, 0 1, 0 0))",
            srid=4326,
            metadata={"region": "pacific"},
        )
        zones = alerts.list_zones("fleet")
        assert len(zones) == 1 and isinstance(zones[0], AlertZone) and zones[0].zone_id == 101
        assert alerts.get_zone(101).metadata == {"region": "pacific"}
        assert alerts.create_zone(zone_req, idempotency_key="z-1").zone_name == "Port Perimeter"
        assert alerts.update_zone(101, zone_req).is_active is True
        alerts.delete_zone(101)

        rule_req = AlertRuleRequest(
            service_id="fleet",
            layer_id=1,
            zone_id=101,
            rule_name="Geofence Entry",
            trigger_type="enter",
            conditions_json='{"speedKph": 50}',
            cooldown_seconds=120,
            severity="critical",
            channels=("webhook", "slack"),
        )
        rules = alerts.list_rules("fleet", layer_id=1)
        assert len(rules) == 1 and isinstance(rules[0], AlertRule) and rules[0].channels == ("webhook", "slack")
        assert alerts.get_rule(202).rule_id == 202
        assert alerts.create_rule(rule_req).rule_name == "Geofence Entry"
        assert alerts.update_rule(202, rule_req).severity == "critical"
        test_res = alerts.test_rule(AlertRuleTestRequest(rule=rule_req, zone=zone_req))
        assert isinstance(test_res, AlertRuleTestResult) and test_res.is_valid is True
        assert isinstance(test_res.delivery_channels[0], AlertChannelValidation)
        assert alerts.disable_rule(202).is_active is False
        assert alerts.enable_rule(202).is_active is True
        alerts.delete_rule(202)
    finally:
        admin.close()

    assert any(m == "POST" and p == "/api/v1/admin/alerts/zones" and h.get("idempotency-key") == "z-1" for m, p, _, _, h in recorded)
    assert any(p == "/api/v1/admin/alerts/rules" and "layerId=1" in q for _, p, q, _, _ in recorded)


def test_sync_alerts_health_redrive_and_incident_lifecycle() -> None:
    recorded: list[tuple[str, str, str, Any, dict[str, str]]] = []
    admin = HonuaAdminClient("https://admin.example.com", api_key="k", transport=_build_alerts_router(recorded))
    alerts = AlertsClient(admin)
    try:
        health = alerts.get_rule_health(202)
        assert isinstance(health, AlertRuleHealth)
        assert health.linked_event_ids == (9001, 9002)
        assert isinstance(health.delivery_channels[0], AlertRuleDeliveryHealth)
        assert isinstance(health.recent_triggers[0], AlertRuleTriggerEvent)

        rule_events = alerts.list_rule_events(202, AlertRuleEventsQuery(status="new", limit=25, before="c-0"))
        assert isinstance(rule_events, AlertRuleEventPage) and rule_events.next_cursor == "cur-next"

        redrive = alerts.redrive_dead_letters(max_count=50)
        assert isinstance(redrive, AlertDispatchRedriveResult) and redrive.redriven == 3

        obs_page = alerts.list_events(
            AlertEventQuery(
                from_time="2026-12-01T00:00:00Z",
                to_time="2026-12-01T12:00:00Z",
                service_id="fleet",
                layer_id=1,
                object_id=42,
                rule_id=202,
                severity=("critical",),
                incident_status=("open",),
                lifecycle_status=("new", "acknowledged"),
                page_size=20,
                cursor="c-1",
            )
        )
        assert isinstance(obs_page, AlertEventPage) and obs_page.next_cursor == "obs-2"
        assert obs_page.evidence_posture == {"sourceId": "alert_events"}
        assert isinstance(obs_page.items[0], AlertEvent)
        assert alerts.get_event(9001).object_id == 42
        assert alerts.acknowledge_event(9001, note="Investigating", idempotency_key="ack-1").lifecycle_status == "acknowledged"
        suppressed = alerts.suppress_event(
            9001, AlertSuppressRequest(suppress_until="2026-12-02T00:00:00Z", note="Maintenance")
        )
        assert suppressed.suppressed_until == "2026-12-02T00:00:00Z"
        assert alerts.resolve_event(9001, note="Fixed").lifecycle_status == "resolved"
    finally:
        admin.close()

    assert any(p == "/api/v1/admin/observability/alerts" and "severity=critical" in q for _, p, q, _, _ in recorded)


def test_async_alerts_client_full_surface() -> None:
    recorded: list[tuple[str, str, str, Any, dict[str, str]]] = []

    async def _run() -> None:
        async with AsyncHonuaAdminClient("https://admin.example.com", api_key="k", transport=_build_alerts_router(recorded)) as admin:
            alerts = AsyncAlertsClient(admin)
            zone_req = AlertZoneRequest(service_id="fleet", zone_name="Port Perimeter")
            rule_req = AlertRuleRequest(service_id="fleet", layer_id=1, rule_name="Geofence Entry", trigger_type="enter")

            assert (await alerts.list_zones("fleet"))[0].zone_id == 101
            assert (await alerts.get_zone(101)).zone_id == 101
            assert (await alerts.create_zone(zone_req)).zone_id == 101
            assert (await alerts.update_zone(101, zone_req)).zone_id == 101
            await alerts.delete_zone(101)

            assert (await alerts.list_rules("fleet", layer_id=1))[0].rule_id == 202
            assert (await alerts.get_rule(202)).rule_id == 202
            assert (await alerts.create_rule(rule_req)).rule_id == 202
            assert (await alerts.update_rule(202, rule_req)).rule_id == 202
            assert (await alerts.test_rule(AlertRuleTestRequest(rule=rule_req))).is_valid is True
            assert (await alerts.disable_rule(202)).is_active is False
            assert (await alerts.enable_rule(202)).is_active is True
            assert (await alerts.get_rule_health(202)).active_incident_count == 2
            assert (await alerts.list_rule_events(202)).rule_id == 202
            assert (await alerts.redrive_dead_letters(max_count=10)).redriven == 3
            assert (await alerts.list_events()).items[0].event_id == 9001
            assert (await alerts.get_event(9001)).event_id == 9001
            assert (await alerts.acknowledge_event(9001)).lifecycle_status == "acknowledged"
            assert (
                await alerts.suppress_event(9001, AlertSuppressRequest(suppress_until="2026-12-02T00:00:00Z"))
            ).lifecycle_status == "suppressed"
            assert (await alerts.resolve_event(9001)).lifecycle_status == "resolved"
            await alerts.delete_rule(202)

    asyncio.run(_run())
    assert len(recorded) == 21


def test_alerts_validation_guards() -> None:
    admin = HonuaAdminClient("https://admin.example.com", api_key="k", transport=_build_alerts_router([]))
    try:
        assert isinstance(admin.alerts, AlertsClient)
        with pytest.raises(ValueError, match="service_id"):
            admin.alerts.list_zones("   ")
    finally:
        admin.close()

    async def _check_async_prop() -> None:
        async with AsyncHonuaAdminClient("https://admin.example.com", api_key="k", transport=_build_alerts_router([])) as a:
            assert isinstance(a.alerts, AsyncAlertsClient)

    asyncio.run(_check_async_prop())
