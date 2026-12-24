"""Typed sync and async sub-clients for Honua Admin webhook and alert delivery channels."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Unpack

from honua_sdk._masked_printing import print_without_credentials
from honua_sdk.http import decode_model, decode_model_list, encode_path_segment

from ._alerts_models import (
    AlertChannelValidation,
    AlertDispatchRedriveResult,
    AlertRuleTestRequest,
)
from ._models._base import _extract_fields, _snake_keys
from ._subclient_options import AdminCallOptions, AdminWriteOptions
from ._transport import SupportsAsyncAdminTransport, SupportsSyncAdminTransport
from .alerts import AlertsClient, AsyncAlertsClient

_CHANNELS_BASE = "/api/v1/admin/alerts/channels"


class AlertChannelType(StrEnum):
    """Canonical alert notification channel identifiers supported by Honua Server."""

    WEBHOOK = "webhook"
    WEBSOCKET = "websocket"
    EMAIL = "email"
    DIGEST = "digest"
    AWS_SNS = "aws_sns"
    AZURE_EVENTGRID = "azure_eventgrid"
    SLACK = "slack"
    MICROSOFT_TEAMS = "microsoft_teams"
    AWS_SQS = "aws_sqs"
    AZURE_EVENTHUB = "azure_eventhub"


@print_without_credentials
@dataclass(frozen=True, slots=True)
class AlertChannelState:
    """Pause/resume delivery state for an alert notification channel."""

    channel: str
    paused: bool

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "AlertChannelState":
        return cls(**_extract_fields(cls, _snake_keys(dict(data))))


@print_without_credentials
@dataclass(frozen=True, slots=True)
class WebhookDestinationConfig:
    """Typed helper for building webhook destination configuration dictionaries."""

    url: str
    secret: str | None = None
    content_type: str | None = None

    def to_config_dict(self) -> dict[str, str]:
        url = self.url.strip()
        if not url:
            raise ValueError("Webhook destination url must not be empty.")
        config: dict[str, str] = {"url": url}
        if self.secret is not None:
            config["secret"] = self.secret
        if self.content_type is not None:
            config["contentType"] = self.content_type
        return config


def _normalize_channel(channel: AlertChannelType | str) -> str:
    value = channel.value if isinstance(channel, AlertChannelType) else channel.strip()
    if not value:
        raise ValueError("channel must not be empty.")
    return value


def _find_channel(states: list[AlertChannelState], channel: str) -> AlertChannelState | None:
    target = channel.lower()
    for state in states:
        if state.channel.lower() == target:
            return state
    return None


# gen_sync: begin WebhookChannelsClient from AsyncWebhookChannelsClient
# AUTO-GENERATED from AsyncWebhookChannelsClient by scripts/gen_sync.py — do not edit by hand.
class WebhookChannelsClient:
    """Synchronous admin sub-client for alert webhook and notification channels."""

    def __init__(self, client: SupportsSyncAdminTransport) -> None:
        self._client = client

    def list(self, **options: Unpack[AdminCallOptions]) -> list[AlertChannelState]:
        """List delivery pause states for all configured alert channels."""
        payload = self._client._request_json("GET", _CHANNELS_BASE, **options)
        return decode_model_list(AlertChannelState.from_dict, payload)

    def get(
        self,
        channel: AlertChannelType | str,
        **options: Unpack[AdminCallOptions],
    ) -> AlertChannelState | None:
        """Fetch the current pause state for a single alert channel, or ``None`` if absent."""
        normalized = _normalize_channel(channel)
        return _find_channel(self.list(**options), normalized)

    def pause(self, channel: AlertChannelType | str, **options: Unpack[AdminWriteOptions]) -> AlertChannelState:
        """Pause alert notification dispatch for *channel*."""
        segment = encode_path_segment(_normalize_channel(channel))
        payload = self._client._request_json("POST", f"{_CHANNELS_BASE}/{segment}/pause", **options)
        return decode_model(AlertChannelState.from_dict, payload)

    def resume(self, channel: AlertChannelType | str, **options: Unpack[AdminWriteOptions]) -> AlertChannelState:
        """Resume alert notification dispatch for *channel*."""
        segment = encode_path_segment(_normalize_channel(channel))
        payload = self._client._request_json("POST", f"{_CHANNELS_BASE}/{segment}/resume", **options)
        return decode_model(AlertChannelState.from_dict, payload)

    def validate_channels(
        self,
        request: AlertRuleTestRequest,
        **options: Unpack[AdminCallOptions],
    ) -> tuple[AlertChannelValidation, ...]:
        """Validate channel configuration and entitlements against a draft alert rule."""
        return (AlertsClient(self._client).test_rule(request, **options)).delivery_channels

    def redrive_dead_letters(
        self,
        *,
        max_count: int | None = None,
        **options: Unpack[AdminWriteOptions],
    ) -> AlertDispatchRedriveResult:
        """Redrive dead-lettered channel notifications back into the dispatch queue."""
        return AlertsClient(self._client).redrive_dead_letters(max_count=max_count, **options)
# gen_sync: end WebhookChannelsClient


class AsyncWebhookChannelsClient:
    """Asynchronous admin sub-client for alert webhook and notification channels."""

    def __init__(self, client: SupportsAsyncAdminTransport) -> None:
        self._client = client

    async def list(self, **options: Unpack[AdminCallOptions]) -> list[AlertChannelState]:
        """List delivery pause states for all configured alert channels."""
        payload = await self._client._request_json("GET", _CHANNELS_BASE, **options)
        return decode_model_list(AlertChannelState.from_dict, payload)

    async def get(
        self,
        channel: AlertChannelType | str,
        **options: Unpack[AdminCallOptions],
    ) -> AlertChannelState | None:
        """Fetch the current pause state for a single alert channel, or ``None`` if absent."""
        normalized = _normalize_channel(channel)
        return _find_channel(await self.list(**options), normalized)

    async def pause(self, channel: AlertChannelType | str, **options: Unpack[AdminWriteOptions]) -> AlertChannelState:
        """Pause alert notification dispatch for *channel*."""
        segment = encode_path_segment(_normalize_channel(channel))
        payload = await self._client._request_json("POST", f"{_CHANNELS_BASE}/{segment}/pause", **options)
        return decode_model(AlertChannelState.from_dict, payload)

    async def resume(self, channel: AlertChannelType | str, **options: Unpack[AdminWriteOptions]) -> AlertChannelState:
        """Resume alert notification dispatch for *channel*."""
        segment = encode_path_segment(_normalize_channel(channel))
        payload = await self._client._request_json("POST", f"{_CHANNELS_BASE}/{segment}/resume", **options)
        return decode_model(AlertChannelState.from_dict, payload)

    async def validate_channels(
        self,
        request: AlertRuleTestRequest,
        **options: Unpack[AdminCallOptions],
    ) -> tuple[AlertChannelValidation, ...]:
        """Validate channel configuration and entitlements against a draft alert rule."""
        return (await AsyncAlertsClient(self._client).test_rule(request, **options)).delivery_channels

    async def redrive_dead_letters(
        self,
        *,
        max_count: int | None = None,
        **options: Unpack[AdminWriteOptions],
    ) -> AlertDispatchRedriveResult:
        """Redrive dead-lettered channel notifications back into the dispatch queue."""
        return await AsyncAlertsClient(self._client).redrive_dead_letters(max_count=max_count, **options)


__all__ = [
    "AlertChannelState",
    "AlertChannelType",
    "AsyncWebhookChannelsClient",
    "WebhookChannelsClient",
    "WebhookDestinationConfig",
]
