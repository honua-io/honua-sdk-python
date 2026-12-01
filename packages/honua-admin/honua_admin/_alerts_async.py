"""Asynchronous admin sub-client for alert zones, rules, and incident lifecycle."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol, Unpack

from ._alerts_models import (
    AlertDispatchRedriveResult,
    AlertEvent,
    AlertEventPage,
    AlertEventQuery,
    AlertRule,
    AlertRuleEventPage,
    AlertRuleEventsQuery,
    AlertRuleHealth,
    AlertRuleRequest,
    AlertRuleTestRequest,
    AlertRuleTestResult,
    AlertSuppressRequest,
    AlertZone,
    AlertZoneRequest,
)
from ._subclient_options import AdminCallOptions, AdminWriteOptions

_ALERTS_BASE = "/api/v1/admin/alerts"
_OBS_ALERTS_BASE = "/api/v1/admin/observability/alerts"


class _AdminRequestKwargs(AdminWriteOptions, total=False):
    params: Mapping[str, Any] | None
    json_body: Any | None


class _SyncAdminRequestClient(Protocol):
    def _request_json(self, method: str, path: str, **kwargs: Unpack[_AdminRequestKwargs]) -> Any: ...


class _AsyncAdminRequestClient(Protocol):
    async def _request_json(self, method: str, path: str, **kwargs: Unpack[_AdminRequestKwargs]) -> Any: ...


def _require_non_blank(value: str, field_name: str) -> str:
    trimmed = value.strip()
    if not trimmed:
        raise ValueError(f"{field_name} must not be empty.")
    return trimmed


def _note_payload(note: str | None) -> dict[str, Any]:
    return {"note": note} if note is not None else {}


class AsyncAlertsClient:
    """Asynchronous admin sub-client for alert zones, rules, and incident lifecycle."""

    def __init__(self, client: _AsyncAdminRequestClient) -> None:
        self._client = client

    async def list_zones(self, service_id: str, **options: Unpack[AdminCallOptions]) -> list[AlertZone]:
        """List alert zones scoped to *service_id*."""
        sid = _require_non_blank(service_id, "service_id")
        payload = await self._client._request_json("GET", f"{_ALERTS_BASE}/zones", params={"serviceId": sid}, **options)
        return [AlertZone.from_dict(item) for item in payload or ()]

    async def get_zone(self, zone_id: int, **options: Unpack[AdminCallOptions]) -> AlertZone:
        """Fetch a single alert zone by ID."""
        payload = await self._client._request_json("GET", f"{_ALERTS_BASE}/zones/{zone_id}", **options)
        return AlertZone.from_dict(payload)

    async def create_zone(self, request: AlertZoneRequest, **options: Unpack[AdminWriteOptions]) -> AlertZone:
        """Create an alert geofence zone."""
        payload = await self._client._request_json(
            "POST", f"{_ALERTS_BASE}/zones", json_body=request.to_dict(), **options
        )
        return AlertZone.from_dict(payload)

    async def update_zone(
        self, zone_id: int, request: AlertZoneRequest, **options: Unpack[AdminWriteOptions]
    ) -> AlertZone:
        """Replace an existing alert geofence zone."""
        payload = await self._client._request_json(
            "PUT", f"{_ALERTS_BASE}/zones/{zone_id}", json_body=request.to_dict(), **options
        )
        return AlertZone.from_dict(payload)

    async def delete_zone(self, zone_id: int, **options: Unpack[AdminWriteOptions]) -> None:
        """Delete an alert geofence zone."""
        await self._client._request_json("DELETE", f"{_ALERTS_BASE}/zones/{zone_id}", **options)

    async def list_rules(
        self,
        service_id: str,
        *,
        layer_id: int | None = None,
        **options: Unpack[AdminCallOptions],
    ) -> list[AlertRule]:
        """List alert rules for *service_id*, optionally filtered by *layer_id*."""
        params: dict[str, Any] = {"serviceId": _require_non_blank(service_id, "service_id")}
        if layer_id is not None:
            params["layerId"] = layer_id
        payload = await self._client._request_json("GET", f"{_ALERTS_BASE}/rules", params=params, **options)
        return [AlertRule.from_dict(item) for item in payload or ()]

    async def get_rule(self, rule_id: int, **options: Unpack[AdminCallOptions]) -> AlertRule:
        """Fetch a single alert rule by ID."""
        payload = await self._client._request_json("GET", f"{_ALERTS_BASE}/rules/{rule_id}", **options)
        return AlertRule.from_dict(payload)

    async def create_rule(self, request: AlertRuleRequest, **options: Unpack[AdminWriteOptions]) -> AlertRule:
        """Create an alert rule."""
        payload = await self._client._request_json(
            "POST", f"{_ALERTS_BASE}/rules", json_body=request.to_dict(), **options
        )
        return AlertRule.from_dict(payload)

    async def update_rule(
        self, rule_id: int, request: AlertRuleRequest, **options: Unpack[AdminWriteOptions]
    ) -> AlertRule:
        """Replace an existing alert rule."""
        payload = await self._client._request_json(
            "PUT", f"{_ALERTS_BASE}/rules/{rule_id}", json_body=request.to_dict(), **options
        )
        return AlertRule.from_dict(payload)

    async def delete_rule(self, rule_id: int, **options: Unpack[AdminWriteOptions]) -> None:
        """Remove the alert rule identified by *rule_id* and retain historical evidence."""
        await self._client._request_json("DELETE", f"{_ALERTS_BASE}/rules/{rule_id}", **options)

    async def test_rule(
        self,
        request: AlertRuleTestRequest,
        **options: Unpack[AdminCallOptions],
    ) -> AlertRuleTestResult:
        """Validate a draft alert rule and check channel delivery readiness."""
        payload = await self._client._request_json(
            "POST", f"{_ALERTS_BASE}/rules/test", json_body=request.to_dict(), **options
        )
        return AlertRuleTestResult.from_dict(payload)

    async def enable_rule(self, rule_id: int, **options: Unpack[AdminWriteOptions]) -> AlertRule:
        """Enable an alert rule for background evaluation."""
        payload = await self._client._request_json(
            "PUT", f"{_ALERTS_BASE}/rules/{rule_id}/enabled", json_body={"enabled": True}, **options
        )
        return AlertRule.from_dict(payload)

    async def disable_rule(self, rule_id: int, **options: Unpack[AdminWriteOptions]) -> AlertRule:
        """Disable an alert rule without deleting its configuration."""
        payload = await self._client._request_json(
            "PUT", f"{_ALERTS_BASE}/rules/{rule_id}/enabled", json_body={"enabled": False}, **options
        )
        return AlertRule.from_dict(payload)

    async def get_rule_health(self, rule_id: int, **options: Unpack[AdminCallOptions]) -> AlertRuleHealth:
        """Fetch operational delivery and trigger health for *rule_id*."""
        payload = await self._client._request_json("GET", f"{_ALERTS_BASE}/rules/{rule_id}/health", **options)
        return AlertRuleHealth.from_dict(payload)

    async def list_rule_events(
        self,
        rule_id: int,
        query: AlertRuleEventsQuery | None = None,
        **options: Unpack[AdminCallOptions],
    ) -> AlertRuleEventPage:
        """List paginated trigger events emitted by *rule_id*."""
        params = query.to_params() if query is not None else None
        payload = await self._client._request_json(
            "GET", f"{_ALERTS_BASE}/rules/{rule_id}/events", params=params, **options
        )
        return AlertRuleEventPage.from_dict(payload)

    async def redrive_dead_letters(
        self,
        *,
        max_count: int | None = None,
        **options: Unpack[AdminWriteOptions],
    ) -> AlertDispatchRedriveResult:
        """Requeue dead-lettered alert notifications for delivery."""
        params = {"maxCount": max_count} if max_count is not None else None
        payload = await self._client._request_json("POST", f"{_ALERTS_BASE}/dispatch/redrive", params=params, **options)
        return AlertDispatchRedriveResult.from_dict(payload)

    async def list_events(
        self,
        query: AlertEventQuery | None = None,
        **options: Unpack[AdminCallOptions],
    ) -> AlertEventPage:
        """List observability alert events matching optional filter criteria."""
        params = query.to_params() if query is not None else None
        payload = await self._client._request_json("GET", _OBS_ALERTS_BASE, params=params, **options)
        return AlertEventPage.from_dict(payload)

    async def get_event(self, event_id: int, **options: Unpack[AdminCallOptions]) -> AlertEvent:
        """Fetch a single observability alert event."""
        payload = await self._client._request_json("GET", f"{_OBS_ALERTS_BASE}/{event_id}", **options)
        return AlertEvent.from_dict(payload)

    async def acknowledge_event(
        self,
        event_id: int,
        *,
        note: str | None = None,
        **options: Unpack[AdminWriteOptions],
    ) -> AlertEvent:
        """Acknowledge an active observability alert event."""
        payload = await self._client._request_json(
            "POST", f"{_OBS_ALERTS_BASE}/{event_id}/acknowledge", json_body=_note_payload(note), **options
        )
        return AlertEvent.from_dict(payload)

    async def suppress_event(
        self,
        event_id: int,
        request: AlertSuppressRequest,
        **options: Unpack[AdminWriteOptions],
    ) -> AlertEvent:
        """Suppress an alert event until ``request.suppress_until``."""
        payload = await self._client._request_json(
            "POST", f"{_OBS_ALERTS_BASE}/{event_id}/suppress", json_body=request.to_dict(), **options
        )
        return AlertEvent.from_dict(payload)

    async def resolve_event(
        self,
        event_id: int,
        *,
        note: str | None = None,
        **options: Unpack[AdminWriteOptions],
    ) -> AlertEvent:
        """Resolve an observability alert event."""
        payload = await self._client._request_json(
            "POST", f"{_OBS_ALERTS_BASE}/{event_id}/resolve", json_body=_note_payload(note), **options
        )
        return AlertEvent.from_dict(payload)
