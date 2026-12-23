---
type: guide
title: "Manage alerts, webhook channels, schedules, and bulk transfers"
description: "Configure geofence alert rules and incident lifecycle, control webhook delivery channels, manage scheduled Share exports, and run dataset imports and layer exports with honua-admin."
resource: "https://pypi.org/project/honua-admin/"
tags: [admin, alerts, webhooks, schedules, import, export]
---
# Admin Alerts, Webhook Channels, Schedules, and Bulk Transfers

> **Control-plane package:** Install `honua-admin` (`pip install honua-admin`) and authenticate with an admin API key or refreshable bearer token. All sub-clients below work identically on `HonuaAdminClient` (sync) and `AsyncHonuaAdminClient` (async).

`HonuaAdminClient` exposes typed sub-clients for operational automation alongside bulk dataset
import and layer export helpers:

- `admin.alerts` (`AlertsClient` / `AsyncAlertsClient`) — geofence zones, alert rules, dry-run validation, rule health, dead-letter redrive, and observability incident lifecycle
- `admin.webhooks` (`WebhookChannelsClient` / `AsyncWebhookChannelsClient`) — channel pause/resume controls, channel readiness validation, and webhook destination config
- `admin.schedules` (`SchedulesClient` / `AsyncSchedulesClient`) — recurring Share export schedules, manual triggers, pause/resume, and run history
- `admin.import_dataset()` and `admin.export_layer()` — multipart/URL dataset ingestion and bounded streamed or async layer exports

## Alert zones, rules, and incident lifecycle (`admin.alerts`)

```python
import os

from honua_admin import (
    AlertEventQuery,
    AlertRuleRequest,
    AlertRuleTestRequest,
    AlertSuppressRequest,
    AlertZoneRequest,
    HonuaAdminClient,
)

with HonuaAdminClient("https://your-honua-server.com", api_key=os.environ["HONUA_API_KEY"]) as admin:
    zone = admin.alerts.create_zone(
        AlertZoneRequest(
            service_id="fleet",
            zone_name="Harbor Perimeter",
            wkt="POLYGON ((-157.90 21.30, -157.84 21.30, -157.84 21.34, -157.90 21.34, -157.90 21.30))",
            srid=4326,
            metadata={"region": "oahu"},
        )
    )

    draft_rule = AlertRuleRequest(
        service_id="fleet",
        layer_id=0,
        zone_id=zone.zone_id,
        rule_name="Harbor Entry",
        trigger_type="enter",
        cooldown_seconds=120,
        severity="critical",
        channels=("webhook",),
    )
    check = admin.alerts.test_rule(AlertRuleTestRequest(rule=draft_rule))
    if check.is_valid:
        rule = admin.alerts.create_rule(draft_rule)
        health = admin.alerts.get_rule_health(rule.rule_id)
        print("Active incidents:", health.active_incident_count)

    events = admin.alerts.list_events(
        AlertEventQuery(service_id="fleet", severity=("critical",), page_size=25)
    )
    for event in events.items:
        admin.alerts.acknowledge_event(event.event_id, note="Dispatch notified")
        admin.alerts.suppress_event(
            event.event_id,
            AlertSuppressRequest(suppress_until="2026-12-01T18:00:00Z", note="Planned drill"),
        )
        admin.alerts.resolve_event(event.event_id, note="Vessel cleared")
```

## Webhook and notification channels (`admin.webhooks`)

Inspect delivery pause states across notification channels (`AlertChannelType`), pause or
resume dispatch during maintenance windows, validate channel readiness, and redrive
dead-lettered notifications:

```python
import os

from honua_admin import AlertChannelType, HonuaAdminClient, WebhookDestinationConfig

with HonuaAdminClient("https://your-honua-server.com", api_key=os.environ["HONUA_API_KEY"]) as admin:
    states = admin.webhooks.list()
    for state in states:
        print(state.channel, "paused=" if state.paused else "active")

    admin.webhooks.pause(AlertChannelType.WEBHOOK)
    admin.webhooks.resume(AlertChannelType.WEBHOOK)

    redriven = admin.webhooks.redrive_dead_letters(max_count=50)
    print("Redriven notifications:", redriven.redriven)

    destination = WebhookDestinationConfig(
        url="https://hooks.example.com/honua",
        content_type="application/json",
    ).to_config_dict()
    print("Webhook destination:", destination)
```

## Scheduled Share exports (`admin.schedules`)

Create cron-driven recurring exports to S3, SFTP, Webhook, or AuditSnapshot destinations, trigger
immediate runs, inspect run history, and pause or resume schedules:

```python
import os

from honua_admin import (
    HonuaAdminClient,
    ScheduledExportRequest,
    ScheduledExportRunsQuery,
    ShareExportDestinationType,
    WebhookDestinationConfig,
)

with HonuaAdminClient("https://your-honua-server.com", api_key=os.environ["HONUA_API_KEY"]) as admin:
    schedule = admin.schedules.create(
        ScheduledExportRequest(
            service_name="parcels",
            service_layer_index=0,
            display_name="Nightly Parcels GeoJSON",
            destination_type=ShareExportDestinationType.WEBHOOK,
            destination_config=WebhookDestinationConfig(
                url="https://hooks.example.com/parcels"
            ).to_config_dict(),
            format="GeoJSON",
            schedule="0 2 * * *",
        )
    )

    run = admin.schedules.trigger(schedule.export_id)
    history = admin.schedules.list_runs(schedule.export_id, ScheduledExportRunsQuery(limit=10))
    print("Triggered run:", run.run_id, "history count:", len(history.items))

    admin.schedules.pause(schedule.export_id)
    admin.schedules.resume(schedule.export_id)
```

## Dataset import and layer export (`import_dataset` / `export_layer`)

`import_dataset()` accepts either a local file (`FileImportSource`) or a remote URL
(`UrlImportSource`) and optionally polls background jobs to completion when `poll=TransferPollOptions(...)`
is passed. `export_layer()` handles both direct bounded streaming responses and HTTP `202`
asynchronous export jobs:

```python
import os
from pathlib import Path

from honua_admin import (
    DatasetImportRequest,
    FileImportSource,
    HonuaAdminClient,
    LayerExportRequest,
    TransferPollOptions,
)

with HonuaAdminClient("https://your-honua-server.com", api_key=os.environ["HONUA_API_KEY"]) as admin:
    import_outcome = admin.import_dataset(
        DatasetImportRequest(
            source=FileImportSource(
                file=Path("hydrants.geojson"),
                filename="hydrants.geojson",
                content_type="application/geo+json",
            ),
            table_name="hydrants",
            target_srid=4326,
            overwrite_existing=True,
        ),
        poll=TransferPollOptions(poll_interval=0.5, timeout=120.0),
    )
    print("Import status:", import_outcome.status, "receipt:", import_outcome.receipt)

    export_result = admin.export_layer(
        LayerExportRequest(
            service_name="parcels",
            layer_index=0,
            format="GeoJSON",
            where="status = 'active'",
            destination=Path("parcels_active.geojson"),
            max_bytes=50 * 1024 * 1024,
        ),
        poll=TransferPollOptions(poll_interval=0.5, timeout=120.0),
    )
    print("Export status:", export_result.status, "bytes:", export_result.bytes_written)
```

An export to a file path replaces the file only when the whole export has arrived. A download that
stops part-way raises an error and leaves the earlier file as it was. An export to an open stream
has no such protection.

`overwrite_existing=True` replaces a table that already exists. Without it the server refuses the
import. `source_layer` and `upload_id` apply to a file upload only: with a `UrlImportSource` they
raise `ValueError` before a request is sent.

## Runnable example

Run the offline alerts, webhook channels, schedules, and import/export walkthrough with zero
external server required:

```bash
python examples/admin_ops_and_transfer.py
```

See [`examples/admin_ops_and_transfer.py`](https://github.com/honua-io/honua-sdk-python/blob/trunk/examples/admin_ops_and_transfer.py).
