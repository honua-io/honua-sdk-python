"""Unit tests for Honua Admin WebhookChannelsClient and SchedulesClient (sync and async)."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest

from honua_admin import AsyncHonuaAdminClient, HonuaAdminClient
from honua_admin.alerts import AlertRuleRequest, AlertRuleTestRequest
from honua_admin.schedules import (
    AsyncSchedulesClient,
    ScheduledExport,
    ScheduledExportPage,
    ScheduledExportQuery,
    ScheduledExportRequest,
    ScheduledExportRun,
    ScheduledExportRunPage,
    ScheduledExportRunsQuery,
    SchedulesClient,
    ShareExportDestinationType,
    ShareExportRunStatus,
    ShareExportScheduleState,
)
from honua_admin.webhooks import (
    AlertChannelState,
    AlertChannelType,
    AsyncWebhookChannelsClient,
    WebhookChannelsClient,
    WebhookDestinationConfig,
)

_TEST_RESULT_PAYLOAD: dict[str, Any] = {
    "isValid": True,
    "errors": [],
    "warnings": [],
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

_EXPORT_PAYLOAD: dict[str, Any] = {
    "exportId": "exp-1",
    "resourceId": "res-parcels",
    "serviceName": "parcels",
    "serviceLayerIndex": 0,
    "displayName": "Nightly Parcels Webhook",
    "destinationType": "Webhook",
    "destinationStatus": "Supported",
    "destinationConfig": {"url": "https://hooks.example.com/parcels"},
    "format": "GeoJSON",
    "schedule": "0 2 * * *",
    "scheduleState": "Active",
    "createdAt": "2026-12-01T00:00:00Z",
    "updatedAt": "2026-12-01T01:00:00Z",
    "lastRunAt": "2026-12-01T02:00:00Z",
    "nextRunAt": "2026-12-02T02:00:00Z",
}

_EXPORT_RUN_PAYLOAD: dict[str, Any] = {
    "runId": "run-1",
    "exportId": "exp-1",
    "triggerKind": "Manual",
    "status": "Queued",
    "jobRunId": "job-42",
    "triggeredAt": "2026-12-01T03:00:00Z",
    "startedAt": None,
    "completedAt": None,
    "targetSummary": "Webhook https://hooks.example.com/parcels",
    "resultArtifacts": ["https://storage.example.com/parcels.geojson"],
    "lastError": None,
}


def _envelope(data: Any) -> dict[str, Any]:
    return {"success": True, "data": data, "message": "ok", "timestamp": "2026-12-01T10:00:00Z"}


def _build_router(recorded: list[tuple[str, str, str, Any]]) -> httpx.MockTransport:
    def _handler(request: httpx.Request) -> httpx.Response:
        raw_body = request.content.decode("utf-8") if request.content else None
        parsed_body = json.loads(raw_body) if raw_body else None
        recorded.append((request.method, request.url.path, str(request.url.query.decode("utf-8")), parsed_body))
        path, method = request.url.path, request.method

        routes: dict[tuple[str, str], tuple[int, Any]] = {
            ("POST", "/api/v1/admin/alerts/rules/test"): (200, _envelope(_TEST_RESULT_PAYLOAD)),
            ("POST", "/api/v1/admin/alerts/dispatch/redrive"): (200, _envelope({"redriven": 3})),
            ("GET", "/api/v1/admin/alerts/channels"): (
                200,
                _envelope([{"channel": "webhook", "paused": False}, {"channel": "slack", "paused": True}]),
            ),
            ("POST", "/api/v1/admin/alerts/channels/webhook/pause"): (200, _envelope({"channel": "webhook", "paused": True})),
            ("POST", "/api/v1/admin/alerts/channels/webhook/resume"): (200, _envelope({"channel": "webhook", "paused": False})),
            ("GET", "/api/v1/admin/share/exports"): (200, {"items": [_EXPORT_PAYLOAD], "nextCursor": "exp-next"}),
            ("POST", "/api/v1/admin/share/exports"): (201, _EXPORT_PAYLOAD),
            ("GET", "/api/v1/admin/share/exports/exp-1"): (200, _EXPORT_PAYLOAD),
            ("PUT", "/api/v1/admin/share/exports/exp-1"): (200, _EXPORT_PAYLOAD),
            ("POST", "/api/v1/admin/share/exports/exp-1/trigger"): (202, _EXPORT_RUN_PAYLOAD),
            ("POST", "/api/v1/admin/share/exports/exp-1/pause"): (200, {**_EXPORT_PAYLOAD, "scheduleState": "Paused"}),
            ("POST", "/api/v1/admin/share/exports/exp-1/resume"): (200, {**_EXPORT_PAYLOAD, "scheduleState": "Active"}),
            ("GET", "/api/v1/admin/share/exports/exp-1/runs"): (
                200,
                {"items": [_EXPORT_RUN_PAYLOAD], "nextCursor": "run-next"},
            ),
            ("GET", "/api/v1/admin/share/exports/exp-1/runs/run-1"): (200, _EXPORT_RUN_PAYLOAD),
        }
        if path == "/api/v1/admin/share/exports/exp-1" and method == "DELETE":
            return httpx.Response(204)
        if (method, path) in routes:
            code, payload = routes[(method, path)]
            return httpx.Response(code, json=payload)
        return httpx.Response(404, json={"detail": f"Unmatched {method} {path}"})

    return httpx.MockTransport(_handler)


def test_sync_and_async_webhook_channels_client() -> None:
    recorded: list[tuple[str, str, str, Any]] = []
    admin = HonuaAdminClient("https://admin.example.com", api_key="k", transport=_build_router(recorded))
    webhooks = WebhookChannelsClient(admin)
    try:
        states = webhooks.list()
        assert len(states) == 2 and isinstance(states[0], AlertChannelState)
        assert webhooks.get(AlertChannelType.WEBHOOK) == AlertChannelState(channel="webhook", paused=False)
        assert webhooks.get("nonexistent") is None
        assert webhooks.pause(AlertChannelType.WEBHOOK).paused is True
        assert webhooks.resume("webhook").paused is False

        rule_req = AlertRuleRequest(service_id="fleet", layer_id=1, rule_name="R", trigger_type="enter", channels=("webhook",))
        validations = webhooks.validate_channels(AlertRuleTestRequest(rule=rule_req))
        assert validations[0].channel == "webhook" and validations[0].is_configured is True
        assert webhooks.redrive_dead_letters(max_count=5).redriven == 3

        cfg = WebhookDestinationConfig(
            url="https://hooks.example.com/events", secret="s3cr3t", content_type="application/json"
        ).to_config_dict()
        assert cfg == {"url": "https://hooks.example.com/events", "secret": "s3cr3t", "contentType": "application/json"}
    finally:
        admin.close()

    async def _run_async() -> None:
        async with AsyncHonuaAdminClient("https://admin.example.com", api_key="k", transport=_build_router(recorded)) as a_admin:
            a_webhooks = AsyncWebhookChannelsClient(a_admin)
            assert len(await a_webhooks.list()) == 2
            assert (await a_webhooks.get(AlertChannelType.SLACK)) == AlertChannelState(channel="slack", paused=True)
            assert (await a_webhooks.pause(AlertChannelType.WEBHOOK)).paused is True
            assert (await a_webhooks.resume(AlertChannelType.WEBHOOK)).paused is False
            rule_req = AlertRuleRequest(service_id="fleet", layer_id=1, rule_name="R", trigger_type="enter")
            assert (await a_webhooks.validate_channels(AlertRuleTestRequest(rule=rule_req)))[0].status == "configured"
            assert (await a_webhooks.redrive_dead_letters()).redriven == 3

    asyncio.run(_run_async())


def test_sync_and_async_schedules_client() -> None:
    recorded: list[tuple[str, str, str, Any]] = []
    req = ScheduledExportRequest(
        service_name="parcels",
        service_layer_index=0,
        destination_type=ShareExportDestinationType.WEBHOOK,
        destination_config=WebhookDestinationConfig("https://hooks.example.com/parcels").to_config_dict(),
        format="GeoJSON",
        schedule="0 2 * * *",
        resource_id="res-parcels",
        display_name="Nightly Parcels Webhook",
        schedule_state=ShareExportScheduleState.ACTIVE,
    )
    query = ScheduledExportQuery(
        service_name="parcels",
        service_layer_index=0,
        destination_type=ShareExportDestinationType.WEBHOOK,
        schedule_state=ShareExportScheduleState.ACTIVE,
        limit=10,
    )

    admin = HonuaAdminClient("https://admin.example.com", api_key="k", transport=_build_router(recorded))
    schedules = SchedulesClient(admin)
    try:
        page = schedules.list(query)
        assert isinstance(page, ScheduledExportPage) and page.next_cursor == "exp-next"
        assert isinstance(page.items[0], ScheduledExport) and page.items[0].export_id == "exp-1"
        assert schedules.get("exp-1").destination_config["url"] == "https://hooks.example.com/parcels"
        assert schedules.create(req).export_id == "exp-1"
        assert schedules.update("exp-1", req).schedule == "0 2 * * *"
        run = schedules.trigger("exp-1")
        assert isinstance(run, ScheduledExportRun) and run.status == ShareExportRunStatus.QUEUED
        assert schedules.pause("exp-1").schedule_state == ShareExportScheduleState.PAUSED
        assert schedules.resume("exp-1").schedule_state == ShareExportScheduleState.ACTIVE
        runs = schedules.list_runs("exp-1", ScheduledExportRunsQuery(cursor="r-0", limit=5))
        assert isinstance(runs, ScheduledExportRunPage) and runs.items[0].run_id == "run-1"
        assert schedules.get_run("exp-1", "run-1").job_run_id == "job-42"
        schedules.delete("exp-1")
    finally:
        admin.close()

    async def _run_async() -> None:
        async with AsyncHonuaAdminClient("https://admin.example.com", api_key="k", transport=_build_router(recorded)) as a_admin:
            a_schedules = AsyncSchedulesClient(a_admin)
            assert (await a_schedules.list(query)).items[0].export_id == "exp-1"
            assert (await a_schedules.get("exp-1")).export_id == "exp-1"
            assert (await a_schedules.create(req)).export_id == "exp-1"
            assert (await a_schedules.update("exp-1", req)).export_id == "exp-1"
            assert (await a_schedules.trigger("exp-1")).run_id == "run-1"
            assert (await a_schedules.pause("exp-1")).schedule_state == "Paused"
            assert (await a_schedules.resume("exp-1")).schedule_state == "Active"
            assert (await a_schedules.list_runs("exp-1")).items[0].run_id == "run-1"
            assert (await a_schedules.get_run("exp-1", "run-1")).run_id == "run-1"
            await a_schedules.delete("exp-1")

    asyncio.run(_run_async())


def test_webhook_and_schedule_validation_guards() -> None:
    admin = HonuaAdminClient("https://admin.example.com", api_key="k", transport=_build_router([]))
    try:
        assert isinstance(admin.webhooks, WebhookChannelsClient)
        assert isinstance(admin.schedules, SchedulesClient)
        with pytest.raises(ValueError, match="channel"):
            admin.webhooks.pause("  ")
        with pytest.raises(ValueError, match="url"):
            WebhookDestinationConfig("   ").to_config_dict()
        with pytest.raises(ValueError, match="export_id"):
            admin.schedules.get("   ")
    finally:
        admin.close()

    async def _check_async_props() -> None:
        async with AsyncHonuaAdminClient("https://admin.example.com", api_key="k", transport=_build_router([])) as a:
            assert isinstance(a.webhooks, AsyncWebhookChannelsClient)
            assert isinstance(a.schedules, AsyncSchedulesClient)

    asyncio.run(_check_async_props())
