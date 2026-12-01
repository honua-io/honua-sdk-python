"""Subscription filters, reconnect policy, and capability models for FeatureStream."""

from __future__ import annotations

import math
import random
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal, TypedDict

import httpx

from honua_sdk.auth import AsyncAuthProvider, AuthProvider

from ._events import DEFAULT_MAX_CONTROL_FRAME_BYTES, DEFAULT_MAX_MESSAGE_BYTES
from ._transport import (
    CredentialMode,
    InsecurePolicy,
    WebSocketConnectionFactory,
    resolve_stream_endpoints,
)

BBOX_COORD_COUNT = 4
DEFAULT_OPEN_TIMEOUT_SECONDS = 30.0
DEFAULT_HEARTBEAT_INTERVAL_SECONDS = 30.0
DEFAULT_HEARTBEAT_TIMEOUT_SECONDS = 90.0

SubscriptionMode = Literal["delta", "snapshot", "snapshot-then-delta"]
FilterLanguage = Literal["cql2-text", "cql2-json"]

_VALID_MODES = frozenset({"delta", "snapshot", "snapshot-then-delta"})
_VALID_FILTER_LANGS = frozenset({"cql2-text", "cql2-json"})


def _validate_non_negative_finite(value: float, field_name: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value) or value < 0:
        raise ValueError(f"{field_name} must be a non-negative finite number.")


def _validate_positive_optional(value: float | None, field_name: str) -> None:
    if value is None:
        return
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value) or value <= 0:
        raise ValueError(f"{field_name} must be a positive finite number or None.")


def _str_tuple(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(str(item) for item in value if isinstance(item, str))


def _opt_str(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


@dataclass(frozen=True)
class SubscriptionFilter:
    """Structured FeatureStream subscription filter matching honua-server."""

    service_id: str | None = None
    layer_ids: tuple[int, ...] = ()
    bbox: tuple[float, float, float, float] | None = None
    bbox_crs: str | None = None
    filter: str | None = None
    filter_lang: FilterLanguage = "cql2-text"
    datetime: str | None = None
    mode: SubscriptionMode = "delta"
    cursor: str | None = None

    def __post_init__(self) -> None:
        if self.mode not in _VALID_MODES:
            raise ValueError(f"Unsupported subscription mode {self.mode!r}.")
        if self.filter_lang not in _VALID_FILTER_LANGS:
            raise ValueError(f"Unsupported filter_lang {self.filter_lang!r}.")
        if self.layer_ids:
            normalized = tuple(self._validate_layer_id(layer_id) for layer_id in self.layer_ids)
            object.__setattr__(self, "layer_ids", normalized)
        if self.bbox is not None:
            self._validate_bbox(self.bbox)
        if self.cursor is not None and not self.cursor.strip():
            raise ValueError("cursor must be a non-empty string when provided.")

    @staticmethod
    def _validate_layer_id(layer_id: int) -> int:
        if isinstance(layer_id, bool) or not isinstance(layer_id, int) or layer_id < 0:
            raise ValueError("layer_ids must contain non-negative integers.")
        return layer_id

    @staticmethod
    def _validate_bbox(bbox: tuple[float, float, float, float]) -> None:
        if len(bbox) != BBOX_COORD_COUNT:
            raise ValueError("bbox must contain exactly 4 coordinates (minx, miny, maxx, maxy).")
        for coord in bbox:
            if isinstance(coord, bool) or not isinstance(coord, int | float) or not math.isfinite(coord):
                raise ValueError("bbox coordinates must be finite numbers.")
        if bbox[0] > bbox[2] or bbox[1] > bbox[3]:
            raise ValueError("bbox min coordinates must not exceed max coordinates.")

    def to_query_params(
        self,
        *,
        cursor_override: str | None = None,
        client_label: str | None = None,
    ) -> dict[str, str]:
        """Serialize filter fields into honua-server query parameters."""
        params: dict[str, str] = {}
        if self.service_id:
            params["serviceId"] = self.service_id
        if self.layer_ids:
            params["layers"] = ",".join(str(layer_id) for layer_id in self.layer_ids)
        if self.bbox is not None:
            params["bbox"] = ",".join(str(coord) for coord in self.bbox)
        if self.bbox_crs:
            params["bboxCrs"] = self.bbox_crs
        if self.filter:
            params["filter"] = self.filter
            params["filter-lang"] = self.filter_lang
        if self.datetime:
            params["datetime"] = self.datetime
        if self.mode != "delta":
            params["mode"] = self.mode
        cursor = cursor_override if cursor_override is not None else self.cursor
        if cursor:
            params["cursor"] = cursor
        if client_label:
            params["clientLabel"] = client_label
        return params

    def to_subscribe_frame(
        self,
        *,
        subscription_id: str | None = None,
        cursor_override: str | None = None,
    ) -> dict[str, Any]:
        """Serialize into a honua-server WebSocket ``subscribe`` control frame."""
        frame: dict[str, Any] = {"type": "subscribe"}
        if subscription_id:
            frame["subscriptionId"] = subscription_id
        if self.service_id:
            frame["serviceId"] = self.service_id
        if self.layer_ids:
            frame["layers"] = list(self.layer_ids)
        if self.bbox is not None:
            frame["bbox"] = list(self.bbox)
        if self.bbox_crs:
            frame["bboxCrs"] = self.bbox_crs
        if self.filter:
            frame["filter"] = self.filter
            frame["filterLang"] = self.filter_lang
        if self.datetime:
            frame["datetime"] = self.datetime
        if self.mode != "delta":
            frame["mode"] = self.mode
        cursor = cursor_override if cursor_override is not None else self.cursor
        if cursor:
            frame["cursor"] = cursor
        return frame


@dataclass(frozen=True)
class ReconnectPolicy:
    """Exponential backoff and jitter policy for transient stream disconnects."""

    enabled: bool = True
    max_attempts: int | None = None
    initial_delay_seconds: float = 0.5
    max_delay_seconds: float = 30.0
    multiplier: float = 2.0
    jitter_ratio: float = 0.2

    def __post_init__(self) -> None:
        if self.max_attempts is not None and (isinstance(self.max_attempts, bool) or self.max_attempts < 0):
            raise ValueError("max_attempts must be a non-negative integer or None.")
        _validate_non_negative_finite(self.initial_delay_seconds, "initial_delay_seconds")
        _validate_non_negative_finite(self.max_delay_seconds, "max_delay_seconds")
        if self.max_delay_seconds < self.initial_delay_seconds:
            raise ValueError("max_delay_seconds must be >= initial_delay_seconds.")
        if isinstance(self.multiplier, bool) or not math.isfinite(self.multiplier) or self.multiplier < 1.0:
            raise ValueError("multiplier must be a finite number >= 1.0.")
        if isinstance(self.jitter_ratio, bool) or not (0.0 <= self.jitter_ratio <= 1.0):
            raise ValueError("jitter_ratio must be between 0.0 and 1.0.")

    def can_retry(self, attempt: int) -> bool:
        if not self.enabled:
            return False
        return self.max_attempts is None or attempt <= self.max_attempts

    def delay_for_attempt(self, attempt: int, *, rng: Callable[[], float] | None = None) -> float:
        if self.initial_delay_seconds == 0.0 or self.max_delay_seconds == 0.0:
            return 0.0
        exponent = max(0, attempt - 1)
        if self.multiplier == 1.0 or exponent == 0:
            base = min(self.max_delay_seconds, self.initial_delay_seconds)
        else:
            ratio = self.max_delay_seconds / self.initial_delay_seconds
            max_exponent = math.ceil(math.log(ratio, self.multiplier))
            if exponent >= max_exponent:
                base = self.max_delay_seconds
            else:
                base = min(self.max_delay_seconds, self.initial_delay_seconds * (self.multiplier**exponent))
        if self.jitter_ratio == 0.0 or base == 0.0:
            return base
        draw = (rng or random.random)()
        spread = base * self.jitter_ratio
        return max(0.0, base + ((draw * 2.0) - 1.0) * spread)


@dataclass(frozen=True)
class FeatureStreamConfig:
    """Configuration for :class:`AsyncFeatureStreamClient`."""

    base_url: str
    subscription: SubscriptionFilter | None = None
    client_label: str | None = None
    api_key: str | None = field(default=None, repr=False)
    auth_provider: AuthProvider | AsyncAuthProvider | None = field(default=None, repr=False)
    allow_insecure_http: bool = False
    max_message_bytes: int = DEFAULT_MAX_MESSAGE_BYTES
    max_control_frame_bytes: int = DEFAULT_MAX_CONTROL_FRAME_BYTES
    open_timeout_seconds: float = DEFAULT_OPEN_TIMEOUT_SECONDS
    heartbeat_interval_seconds: float | None = DEFAULT_HEARTBEAT_INTERVAL_SECONDS
    heartbeat_timeout_seconds: float | None = DEFAULT_HEARTBEAT_TIMEOUT_SECONDS
    reconnect: ReconnectPolicy = field(default_factory=ReconnectPolicy)
    extra_headers: Mapping[str, str] = field(default_factory=dict)
    connection_factory: WebSocketConnectionFactory | None = field(default=None, repr=False)
    http_client: httpx.AsyncClient | None = field(default=None, repr=False)
    sleep: Callable[[float], Awaitable[None]] | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        if isinstance(self.max_message_bytes, bool) or self.max_message_bytes <= 0:
            raise ValueError("max_message_bytes must be a positive integer.")
        if isinstance(self.max_control_frame_bytes, bool) or self.max_control_frame_bytes <= 0:
            raise ValueError("max_control_frame_bytes must be a positive integer.")
        _validate_positive_optional(self.open_timeout_seconds, "open_timeout_seconds")
        _validate_positive_optional(self.heartbeat_interval_seconds, "heartbeat_interval_seconds")
        _validate_positive_optional(self.heartbeat_timeout_seconds, "heartbeat_timeout_seconds")
        if (
            self.heartbeat_interval_seconds is not None
            and self.heartbeat_timeout_seconds is not None
            and self.heartbeat_timeout_seconds < self.heartbeat_interval_seconds
        ):
            raise ValueError("heartbeat_timeout_seconds must be >= heartbeat_interval_seconds.")
        resolve_stream_endpoints(
            self.base_url,
            credential_mode=self.credential_mode,
            insecure_policy=self.insecure_policy,
        )

    @property
    def credential_mode(self) -> CredentialMode:
        return "authenticated" if (self.api_key or self.auth_provider is not None) else "anonymous"

    @property
    def insecure_policy(self) -> InsecurePolicy:
        return "allow" if self.allow_insecure_http else "forbid"


class FeatureStreamOptions(TypedDict, total=False):
    """Optional keyword arguments accepted by ``AsyncHonuaClient.feature_stream(...)``."""

    client_label: str | None
    reconnect: ReconnectPolicy | None
    extra_headers: Mapping[str, str] | None
    connection_factory: WebSocketConnectionFactory | None


class _StaticBearerAuthProvider:
    """Internal AuthProvider adapter forwarding a host client's static bearer token."""

    def __init__(self, token: str) -> None:
        self._headers = {"Authorization": f"Bearer {token}"}

    def auth_headers(self) -> Mapping[str, str]:
        return dict(self._headers)


def build_feature_stream_config(
    host_config: Any,
    http_client: httpx.AsyncClient,
    options: Mapping[str, Any],
) -> FeatureStreamConfig:
    """Build a :class:`FeatureStreamConfig` from a host client's configuration snapshot."""
    auth_provider = host_config.auth_provider
    if auth_provider is None and host_config.bearer_token:
        auth_provider = _StaticBearerAuthProvider(host_config.bearer_token)
    reconnect = options.get("reconnect")
    extra_headers = options.get("extra_headers")
    return FeatureStreamConfig(
        base_url=str(host_config.base_url),
        subscription=options.get("subscription"),
        client_label=options.get("client_label"),
        api_key=host_config.api_key,
        auth_provider=auth_provider,
        allow_insecure_http=host_config.allow_insecure_http,
        reconnect=reconnect if reconnect is not None else ReconnectPolicy(),
        extra_headers=dict(extra_headers) if extra_headers is not None else {},
        connection_factory=options.get("connection_factory"),
        http_client=http_client,
    )


@dataclass(frozen=True)
class FeatureStreamLayerCapability:
    """Per-layer streaming capability metadata from ``/features/capabilities``."""

    layer_id: int
    name: str
    can_subscribe: bool
    can_complete_baseline: bool | None
    supports_spatial_filters: bool
    supports_temporal_filters: bool
    temporal_fields: tuple[str, ...]
    crs: str

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> FeatureStreamLayerCapability:
        baseline = data.get("canCompleteBaseline")
        return cls(
            layer_id=int(data.get("layerId", 0)),
            name=str(data.get("name", "")),
            can_subscribe=bool(data.get("canSubscribe", False)),
            can_complete_baseline=bool(baseline) if isinstance(baseline, bool) else None,
            supports_spatial_filters=bool(data.get("supportsSpatialFilters", False)),
            supports_temporal_filters=bool(data.get("supportsTemporalFilters", False)),
            temporal_fields=_str_tuple(data.get("temporalFields")),
            crs=str(data.get("crs", "EPSG:4326")),
        )


@dataclass(frozen=True)
class FeatureStreamCapabilities:
    """Edition-aware capability metadata from ``GET /api/v1/streaming/features/capabilities``."""

    enabled: bool
    edition: str
    minimum_edition: str
    transports: tuple[str, ...]
    filter_families: tuple[str, ...]
    replay_supported: bool
    cursor_retention_limit: int
    heartbeat_interval_seconds: float
    max_concurrent_sessions: int
    delete_before_images: bool
    modes: tuple[str, ...]
    subscription_sequence: bool
    max_snapshot_features: int
    max_snapshot_scan_rows: int
    max_snapshot_bytes: int
    server_version: str
    deployment_revision: str | None = None
    layers: tuple[FeatureStreamLayerCapability, ...] = ()
    raw: Mapping[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> FeatureStreamCapabilities:
        nested = payload.get("data")
        data: Mapping[str, Any] = nested if isinstance(nested, Mapping) else payload
        layers_raw = data.get("layers")
        layers = (
            tuple(
                FeatureStreamLayerCapability.from_dict(item)
                for item in layers_raw
                if isinstance(item, Mapping)
            )
            if isinstance(layers_raw, list)
            else ()
        )
        return cls(
            enabled=bool(data.get("enabled", False)),
            edition=str(data.get("edition", "")),
            minimum_edition=str(data.get("minimumEdition", "")),
            transports=_str_tuple(data.get("transports")),
            filter_families=_str_tuple(data.get("filterFamilies")),
            replay_supported=bool(data.get("replaySupported", False)),
            cursor_retention_limit=int(data.get("cursorRetentionLimit", 0)),
            heartbeat_interval_seconds=float(data.get("heartbeatIntervalSeconds", 30.0)),
            max_concurrent_sessions=int(data.get("maxConcurrentSessions", 0)),
            delete_before_images=bool(data.get("deleteBeforeImages", False)),
            modes=_str_tuple(data.get("modes")),
            subscription_sequence=bool(data.get("subscriptionSequence", False)),
            max_snapshot_features=int(data.get("maxSnapshotFeatures", 0)),
            max_snapshot_scan_rows=int(data.get("maxSnapshotScanRows", 0)),
            max_snapshot_bytes=int(data.get("maxSnapshotBytes", 0)),
            server_version=str(data.get("serverVersion", "")),
            deployment_revision=_opt_str(data.get("deploymentRevision") or data.get("serverRevision")),
            layers=layers,
            raw=dict(data),
        )
