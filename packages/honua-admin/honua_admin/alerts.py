"""Typed sync and async sub-clients for Honua Admin alerts and incidents."""

from __future__ import annotations

from typing import Any, Unpack

from honua_sdk.http import decode_model, decode_model_list, with_rows

from ._alerts_async import (
    _ALERTS_BASE,
    _OBS_ALERTS_BASE,
    AsyncAlertsClient,
    _note_payload,
    _require_non_blank,
)
from ._alerts_models import (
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
    AlertSuppressRequest,
    AlertZone,
    AlertZoneRequest,
)
from ._subclient_options import AdminCallOptions, AdminWriteOptions
from ._transport import SupportsSyncAdminTransport


class AlertsClient:
    """Synchronous admin sub-client for alert zones, rules, and incident lifecycle."""

    def __init__(self, client: SupportsSyncAdminTransport) -> None:
        self._client = client

    def list_zones(self, service_id: str, **options: Unpack[AdminCallOptions]) -> list[AlertZone]:
        """List alert zones scoped to *service_id*."""
        sid = _require_non_blank(service_id, "service_id")
        payload = self._client._request_json("GET", f"{_ALERTS_BASE}/zones", params={"serviceId": sid}, **options)
        return decode_model_list(AlertZone.from_dict, payload)

    def get_zone(self, zone_id: int, **options: Unpack[AdminCallOptions]) -> AlertZone:
        """Fetch a single alert zone by ID."""
        payload = self._client._request_json("GET", f"{_ALERTS_BASE}/zones/{zone_id}", **options)
        return decode_model(AlertZone.from_dict, payload)

    def create_zone(self, request: AlertZoneRequest, **options: Unpack[AdminWriteOptions]) -> AlertZone:
        """Create an alert geofence zone."""
        payload = self._client._request_json("POST", f"{_ALERTS_BASE}/zones", json_body=request.to_dict(), **options)
        return decode_model(AlertZone.from_dict, payload)

    def update_zone(self, zone_id: int, request: AlertZoneRequest, **options: Unpack[AdminWriteOptions]) -> AlertZone:
        """Replace an existing alert geofence zone."""
        payload = self._client._request_json(
            "PUT", f"{_ALERTS_BASE}/zones/{zone_id}", json_body=request.to_dict(), **options
        )
        return decode_model(AlertZone.from_dict, payload)

    def delete_zone(self, zone_id: int, **options: Unpack[AdminWriteOptions]) -> None:
        """Delete an alert geofence zone."""
        self._client._request_json("DELETE", f"{_ALERTS_BASE}/zones/{zone_id}", **options)

    def list_rules(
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
        payload = self._client._request_json("GET", f"{_ALERTS_BASE}/rules", params=params, **options)
        return decode_model_list(AlertRule.from_dict, payload)

    def get_rule(self, rule_id: int, **options: Unpack[AdminCallOptions]) -> AlertRule:
        """Fetch a single alert rule by ID."""
        payload = self._client._request_json("GET", f"{_ALERTS_BASE}/rules/{rule_id}", **options)
        return decode_model(AlertRule.from_dict, payload)

    def create_rule(self, request: AlertRuleRequest, **options: Unpack[AdminWriteOptions]) -> AlertRule:
        """Create an alert rule."""
        payload = self._client._request_json("POST", f"{_ALERTS_BASE}/rules", json_body=request.to_dict(), **options)
        return decode_model(AlertRule.from_dict, payload)

    def update_rule(self, rule_id: int, request: AlertRuleRequest, **options: Unpack[AdminWriteOptions]) -> AlertRule:
        """Replace an existing alert rule."""
        payload = self._client._request_json(
            "PUT", f"{_ALERTS_BASE}/rules/{rule_id}", json_body=request.to_dict(), **options
        )
        return decode_model(AlertRule.from_dict, payload)

    def delete_rule(self, rule_id: int, **options: Unpack[AdminWriteOptions]) -> None:
        """Remove the alert rule identified by *rule_id* and retain historical evidence."""
        self._client._request_json("DELETE", f"{_ALERTS_BASE}/rules/{rule_id}", **options)

    def test_rule(self, request: AlertRuleTestRequest, **options: Unpack[AdminCallOptions]) -> AlertRuleTestResult:
        """Validate a draft alert rule and check channel delivery readiness."""
        payload = self._client._request_json(
            "POST", f"{_ALERTS_BASE}/rules/test", json_body=request.to_dict(), **options
        )
        return decode_model(AlertRuleTestResult.from_dict, payload)

    def enable_rule(self, rule_id: int, **options: Unpack[AdminWriteOptions]) -> AlertRule:
        """Enable an alert rule for background evaluation."""
        payload = self._client._request_json(
            "PUT", f"{_ALERTS_BASE}/rules/{rule_id}/enabled", json_body={"enabled": True}, **options
        )
        return decode_model(AlertRule.from_dict, payload)

    def disable_rule(self, rule_id: int, **options: Unpack[AdminWriteOptions]) -> AlertRule:
        """Disable an alert rule without deleting its configuration."""
        payload = self._client._request_json(
            "PUT", f"{_ALERTS_BASE}/rules/{rule_id}/enabled", json_body={"enabled": False}, **options
        )
        return decode_model(AlertRule.from_dict, payload)

    def get_rule_health(self, rule_id: int, **options: Unpack[AdminCallOptions]) -> AlertRuleHealth:
        """Fetch operational delivery and trigger health for *rule_id*."""
        payload = self._client._request_json("GET", f"{_ALERTS_BASE}/rules/{rule_id}/health", **options)
        return decode_model(AlertRuleHealth.from_dict, payload)

    def list_rule_events(
        self,
        rule_id: int,
        query: AlertRuleEventsQuery | None = None,
        **options: Unpack[AdminCallOptions],
    ) -> AlertRuleEventPage:
        """List paginated trigger events emitted by *rule_id*."""
        params = query.to_params() if query is not None else None
        payload = self._client._request_json("GET", f"{_ALERTS_BASE}/rules/{rule_id}/events", params=params, **options)
        return decode_model(AlertRuleEventPage.from_dict, with_rows(payload, "items"))

    def redrive_dead_letters(
        self,
        *,
        max_count: int | None = None,
        **options: Unpack[AdminWriteOptions],
    ) -> AlertDispatchRedriveResult:
        """Requeue dead-lettered alert notifications for delivery."""
        params = {"maxCount": max_count} if max_count is not None else None
        payload = self._client._request_json("POST", f"{_ALERTS_BASE}/dispatch/redrive", params=params, **options)
        return decode_model(AlertDispatchRedriveResult.from_dict, payload)

    def list_events(
        self,
        query: AlertEventQuery | None = None,
        **options: Unpack[AdminCallOptions],
    ) -> AlertEventPage:
        """List observability alert events matching optional filter criteria."""
        params = query.to_params() if query is not None else None
        payload = self._client._request_json("GET", _OBS_ALERTS_BASE, params=params, **options)
        return decode_model(AlertEventPage.from_dict, with_rows(payload, "items"))

    def get_event(self, event_id: int, **options: Unpack[AdminCallOptions]) -> AlertEvent:
        """Fetch a single observability alert event."""
        payload = self._client._request_json("GET", f"{_OBS_ALERTS_BASE}/{event_id}", **options)
        return decode_model(AlertEvent.from_dict, payload)

    def acknowledge_event(
        self,
        event_id: int,
        *,
        note: str | None = None,
        **options: Unpack[AdminWriteOptions],
    ) -> AlertEvent:
        """Acknowledge an active observability alert event."""
        payload = self._client._request_json(
            "POST", f"{_OBS_ALERTS_BASE}/{event_id}/acknowledge", json_body=_note_payload(note), **options
        )
        return decode_model(AlertEvent.from_dict, payload)

    def suppress_event(
        self,
        event_id: int,
        request: AlertSuppressRequest,
        **options: Unpack[AdminWriteOptions],
    ) -> AlertEvent:
        """Suppress an alert event until ``request.suppress_until``."""
        payload = self._client._request_json(
            "POST", f"{_OBS_ALERTS_BASE}/{event_id}/suppress", json_body=request.to_dict(), **options
        )
        return decode_model(AlertEvent.from_dict, payload)

    def resolve_event(
        self,
        event_id: int,
        *,
        note: str | None = None,
        **options: Unpack[AdminWriteOptions],
    ) -> AlertEvent:
        """Resolve an observability alert event."""
        payload = self._client._request_json(
            "POST", f"{_OBS_ALERTS_BASE}/{event_id}/resolve", json_body=_note_payload(note), **options
        )
        return decode_model(AlertEvent.from_dict, payload)


__all__ = [
    "AlertChannelValidation",
    "AlertDispatchRedriveResult",
    "AlertEvent",
    "AlertEventPage",
    "AlertEventQuery",
    "AlertRule",
    "AlertRuleDeliveryHealth",
    "AlertRuleEventPage",
    "AlertRuleEventsQuery",
    "AlertRuleHealth",
    "AlertRuleRequest",
    "AlertRuleTestRequest",
    "AlertRuleTestResult",
    "AlertRuleTriggerEvent",
    "AlertSuppressRequest",
    "AlertZone",
    "AlertZoneRequest",
    "AlertsClient",
    "AsyncAlertsClient",
]
