"""Typed request and response models for Honua Admin alert management."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from honua_sdk._masked_printing import print_without_credentials

from ._models._base import _extract_fields, _model_list, _snake_keys


def _as_dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _as_str_tuple(value: Any) -> tuple[str, ...]:
    return tuple(str(item) for item in value) if isinstance(value, list | tuple) else ()


def _as_int_tuple(value: Any) -> tuple[int, ...]:
    return tuple(int(item) for item in value) if isinstance(value, list | tuple) else ()


@print_without_credentials
@dataclass(frozen=True, slots=True)
class AlertZoneRequest:
    """Payload for creating or updating an alert geofence zone."""

    service_id: str
    zone_name: str
    wkt: str | None = None
    srid: int | None = None
    metadata: Mapping[str, str | None] | None = None
    is_active: bool = True

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "serviceId": self.service_id,
            "zoneName": self.zone_name,
            "isActive": self.is_active,
        }
        if self.wkt is not None:
            payload["wkt"] = self.wkt
        if self.srid is not None:
            payload["srid"] = self.srid
        if self.metadata is not None:
            payload["metadata"] = dict(self.metadata)
        return payload


@print_without_credentials
@dataclass(frozen=True, slots=True)
class AlertZone:
    """Persisted alert geofence zone returned by the admin API."""

    zone_id: int
    service_id: str
    zone_name: str
    is_active: bool
    wkt: str | None = None
    srid: int | None = None
    metadata: Mapping[str, str | None] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "AlertZone":
        snaked = _snake_keys(dict(data))
        snaked["metadata"] = _as_dict(snaked.get("metadata"))
        return cls(**_extract_fields(cls, snaked))


@print_without_credentials
@dataclass(frozen=True, slots=True)
class AlertRuleRequest:
    """Payload for creating, updating, or testing an alert rule."""

    service_id: str
    layer_id: int
    rule_name: str
    trigger_type: str
    zone_id: int | None = None
    conditions_json: str = "{}"
    cooldown_seconds: int = 0
    severity: str = "warning"
    edition_required: str = "pro"
    channels: Sequence[str] = ()
    is_active: bool = True

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "serviceId": self.service_id,
            "layerId": self.layer_id,
            "ruleName": self.rule_name,
            "triggerType": self.trigger_type,
            "conditionsJson": self.conditions_json,
            "cooldownSeconds": self.cooldown_seconds,
            "severity": self.severity,
            "editionRequired": self.edition_required,
            "channels": list(self.channels),
            "isActive": self.is_active,
        }
        if self.zone_id is not None:
            payload["zoneId"] = self.zone_id
        return payload


@print_without_credentials
@dataclass(frozen=True, slots=True)
class AlertRule:
    """Persisted alert rule returned by the admin API."""

    rule_id: int
    service_id: str
    layer_id: int
    rule_name: str
    trigger_type: str
    conditions_json: str
    cooldown_seconds: int
    severity: str
    edition_required: str
    channels: tuple[str, ...]
    is_active: bool
    zone_id: int | None = None

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "AlertRule":
        snaked = _snake_keys(dict(data))
        snaked["channels"] = _as_str_tuple(snaked.get("channels"))
        return cls(**_extract_fields(cls, snaked))


@dataclass(frozen=True, slots=True)
class AlertRuleTestRequest:
    """Draft alert rule (and optional draft zone) submitted for dry-run validation."""

    rule: AlertRuleRequest
    zone: AlertZoneRequest | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"rule": self.rule.to_dict()}
        if self.zone is not None:
            payload["zone"] = self.zone.to_dict()
        return payload


@print_without_credentials
@dataclass(frozen=True, slots=True)
class AlertChannelValidation:
    """Per-channel readiness check returned by rule validation."""

    channel: str
    status: str
    is_allowed: bool
    is_configured: bool
    message: str

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "AlertChannelValidation":
        return cls(**_extract_fields(cls, _snake_keys(dict(data))))


@dataclass(frozen=True, slots=True)
class AlertRuleTestResult:
    """Validation result from ``POST /api/v1/admin/alerts/rules/test``."""

    is_valid: bool
    errors: tuple[str, ...]
    warnings: tuple[str, ...]
    delivery_channels: tuple[AlertChannelValidation, ...]
    evaluated_at: str

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "AlertRuleTestResult":
        snaked = _snake_keys(dict(data))
        snaked["errors"] = _as_str_tuple(snaked.get("errors"))
        snaked["warnings"] = _as_str_tuple(snaked.get("warnings"))
        snaked["delivery_channels"] = tuple(_model_list(AlertChannelValidation, snaked.get("delivery_channels")))
        return cls(**_extract_fields(cls, snaked))


@print_without_credentials
@dataclass(frozen=True, slots=True)
class AlertRuleDeliveryHealth:
    """Delivery queue health counters for one channel attached to a rule."""

    channel: str
    status: str
    pending_count: int
    processing_count: int
    delivered_count: int
    failed_count: int
    dead_letter_count: int
    last_attempt_at: str | None = None
    last_delivered_at: str | None = None
    last_error: str | None = None

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "AlertRuleDeliveryHealth":
        return cls(**_extract_fields(cls, _snake_keys(dict(data))))


@dataclass(frozen=True, slots=True)
class AlertRuleTriggerEvent:
    """Summary of a triggered alert event attached to a rule."""

    event_id: int
    trigger_type: str
    severity: str
    occurred_at: str
    incident_status: str
    lifecycle_status: str
    resource_ref: str

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "AlertRuleTriggerEvent":
        return cls(**_extract_fields(cls, _snake_keys(dict(data))))


@dataclass(frozen=True, slots=True)
class AlertRuleHealth:
    """Operational health snapshot for a single alert rule."""

    rule_id: int
    active_incident_count: int
    recent_trigger_count: int
    cooling_down_feature_count: int
    delivery_failure_count: int
    dead_letter_count: int
    linked_event_ids: tuple[int, ...]
    delivery_channels: tuple[AlertRuleDeliveryHealth, ...]
    recent_triggers: tuple[AlertRuleTriggerEvent, ...]
    last_evaluated_at: str | None = None
    last_triggered_at: str | None = None
    next_cooldown_expires_at: str | None = None

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "AlertRuleHealth":
        snaked = _snake_keys(dict(data))
        snaked["linked_event_ids"] = _as_int_tuple(snaked.get("linked_event_ids"))
        snaked["delivery_channels"] = tuple(_model_list(AlertRuleDeliveryHealth, snaked.get("delivery_channels")))
        snaked["recent_triggers"] = tuple(_model_list(AlertRuleTriggerEvent, snaked.get("recent_triggers")))
        return cls(**_extract_fields(cls, snaked))


@dataclass(frozen=True, slots=True)
class AlertRuleEventsQuery:
    """Query parameters for listing events emitted by a specific rule."""

    status: str | None = None
    limit: int | None = None
    before: str | None = None

    def to_params(self) -> dict[str, Any]:
        pairs = (("status", self.status), ("limit", self.limit), ("before", self.before))
        return {k: v for k, v in pairs if v is not None}


@dataclass(frozen=True, slots=True)
class AlertRuleEventPage:
    """Cursor-paginated page of trigger events for a single rule."""

    rule_id: int
    items: tuple[AlertRuleTriggerEvent, ...]
    next_cursor: str | None = None

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "AlertRuleEventPage":
        snaked = _snake_keys(dict(data))
        snaked["items"] = tuple(_model_list(AlertRuleTriggerEvent, snaked.get("items")))
        return cls(**_extract_fields(cls, snaked))


@dataclass(frozen=True, slots=True)
class AlertDispatchRedriveResult:
    """Result returned after redriving dead-lettered alert dispatches."""

    redriven: int

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "AlertDispatchRedriveResult":
        return cls(**_extract_fields(cls, _snake_keys(dict(data))))


@dataclass(frozen=True, slots=True)
class AlertEventQuery:
    """Filter parameters for ``GET /api/v1/admin/observability/alerts``."""

    from_time: str | None = None
    to_time: str | None = None
    service_id: str | None = None
    layer_id: int | None = None
    object_id: int | None = None
    rule_id: int | None = None
    severity: Sequence[str] = ()
    incident_status: Sequence[str] = ()
    lifecycle_status: Sequence[str] = ()
    page_size: int | None = None
    cursor: str | None = None

    def to_params(self) -> dict[str, Any]:
        scalar_fields = (
            ("from", self.from_time),
            ("to", self.to_time),
            ("serviceId", self.service_id),
            ("layerId", self.layer_id),
            ("objectId", self.object_id),
            ("ruleId", self.rule_id),
            ("pageSize", self.page_size),
            ("cursor", self.cursor),
        )
        params: dict[str, Any] = {k: v for k, v in scalar_fields if v is not None}
        if self.severity:
            params["severity"] = ",".join(self.severity)
        if self.incident_status:
            params["incidentStatus"] = ",".join(self.incident_status)
        if self.lifecycle_status:
            params["lifecycleStatus"] = ",".join(self.lifecycle_status)
        return params


@dataclass(frozen=True, slots=True)
class AlertEvent:
    """Full observability alert event with lifecycle audit fields."""

    event_id: int
    service_id: str
    layer_id: int
    object_id: int
    trigger_type: str
    severity: str
    occurred_at: str
    incident_status: str
    incident_duration_ms: int
    lifecycle_status: str
    resource_ref: str
    rule_id: int | None = None
    rule_name: str | None = None
    zone_id: int | None = None
    acknowledged_at: str | None = None
    acknowledged_by: str | None = None
    suppressed_until: str | None = None
    resolved_at: str | None = None
    resolved_by: str | None = None

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "AlertEvent":
        return cls(**_extract_fields(cls, _snake_keys(dict(data))))


@print_without_credentials
@dataclass(frozen=True, slots=True)
class AlertEventPage:
    """Cursor-paginated page of observability alert events."""

    items: tuple[AlertEvent, ...]
    next_cursor: str | None = None
    evidence_posture: Mapping[str, Any] | None = None

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "AlertEventPage":
        snaked = _snake_keys(dict(data))
        snaked["items"] = tuple(_model_list(AlertEvent, snaked.get("items")))
        posture = snaked.get("evidence_posture")
        snaked["evidence_posture"] = dict(posture) if isinstance(posture, Mapping) else None
        return cls(**_extract_fields(cls, snaked))


@dataclass(frozen=True, slots=True)
class AlertSuppressRequest:
    """Payload for suppressing an alert event until a target UTC timestamp."""

    suppress_until: str
    note: str | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"suppressUntil": self.suppress_until}
        if self.note is not None:
            payload["note"] = self.note
        return payload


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
]
