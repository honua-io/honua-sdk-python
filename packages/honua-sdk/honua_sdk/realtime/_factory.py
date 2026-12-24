"""Host-client factory helpers for constructing :class:`FeatureStreamConfig`."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypedDict

import httpx

from honua_sdk.auth import AsyncAuthProvider, AuthProvider

from ._models import FeatureStreamConfig, ReconnectPolicy, SubscriptionFilter
from ._transport import WebSocketConnectionFactory


class FeatureStreamOptions(TypedDict, total=False):
    """Optional keyword arguments accepted by ``AsyncHonuaClient.feature_stream(...)``."""

    client_label: str | None
    reconnect: ReconnectPolicy | None
    extra_headers: Mapping[str, str] | None
    connection_factory: WebSocketConnectionFactory | None


class _StaticAuthHeadersProvider:
    """Internal AuthProvider adapter forwarding static auth headers to FeatureStream."""

    def __init__(self, headers: Mapping[str, str]) -> None:
        self._headers = dict(headers)

    def auth_headers(self) -> Mapping[str, str]:
        return dict(self._headers)


def _resolve_external_http_auth(
    http_client: httpx.AsyncClient,
    api_key: str | None,
    auth_provider: AuthProvider | AsyncAuthProvider | None,
) -> tuple[str | None, AuthProvider | AsyncAuthProvider | None]:
    if api_key is not None or auth_provider is not None:
        return api_key, auth_provider
    if http_client.auth is not None:
        raise ValueError(
            "Cannot forward custom httpx.Auth on a caller-supplied client to WebSocket FeatureStream; "
            "pass auth_provider or extra_headers on FeatureStreamConfig instead."
        )
    ext_key = http_client.headers.get("x-api-key")
    ext_auth = http_client.headers.get("authorization")
    if ext_key and ext_auth:
        return None, _StaticAuthHeadersProvider({"X-API-Key": ext_key, "Authorization": ext_auth})
    return ext_key, _StaticAuthHeadersProvider({"Authorization": ext_auth}) if ext_auth else None


def build_feature_stream_config(
    host_config: Any,
    http_client: httpx.AsyncClient,
    options: Mapping[str, Any],
) -> FeatureStreamConfig:
    """Build a :class:`FeatureStreamConfig` from a host client's configuration snapshot."""
    auth_provider = host_config.auth_provider
    if auth_provider is None and host_config.bearer_token:
        auth_provider = _StaticAuthHeadersProvider({"Authorization": f"Bearer {host_config.bearer_token}"})
    api_key, auth_provider = _resolve_external_http_auth(http_client, host_config.api_key, auth_provider)
    reconnect = options.get("reconnect")
    extra_headers = options.get("extra_headers")
    return FeatureStreamConfig(
        base_url=str(host_config.base_url),
        subscription=options.get("subscription"),
        client_label=options.get("client_label"),
        api_key=api_key,
        auth_provider=auth_provider,
        allow_insecure_http=host_config.allow_insecure_http,
        reconnect=reconnect if reconnect is not None else ReconnectPolicy(),
        extra_headers=dict(extra_headers) if extra_headers is not None else {},
        connection_factory=options.get("connection_factory"),
        http_client=http_client,
    )


__all__ = [
    "FeatureStreamOptions",
    "SubscriptionFilter",
    "build_feature_stream_config",
]
