"""Lazy gRPC channel pool and client factory helpers for ``HonuaClient`` / ``AsyncHonuaClient``."""

from __future__ import annotations

import contextlib
import weakref
from collections.abc import Callable, Mapping
from typing import Any

from ._async_retry import AsyncRetryTransport
from ._http import _ensure_grpc_credential_target, _insecure_http_opted_in_by_env
from ._retry import RetryTransport

_POOLS_BY_HTTP_CLIENT: weakref.WeakKeyDictionary[Any, "GrpcChannelPool"] = weakref.WeakKeyDictionary()


class GrpcChannelPool:
    """Owner-scoped lazy pool of gRPC channels keyed by ``(target, insecure, credentials)``."""

    def __init__(self, owner: Any) -> None:
        self.owner: Any = owner
        self._channels: list[tuple[str, bool, Any, Any]] = []

    def acquire(
        self,
        target: str,
        options: Any,
        opener: Callable[[str, Any], Any],
    ) -> Any:
        """Return a cached channel for ``(target, options)`` or open and pool a new one."""
        for cached_target, cached_insecure, cached_creds, channel in self._channels:
            if (
                cached_target == target
                and cached_insecure is options.insecure
                and cached_creds is options.credentials
            ):
                return channel
        channel = opener(target, options)
        self._channels.append((target, options.insecure, options.credentials, channel))
        return channel

    def close(self) -> None:
        """Close every pooled sync channel, ensuring all channels close even if one raises."""
        channels = list(self._channels)
        self._channels.clear()
        with contextlib.ExitStack() as stack:
            for _target, _insecure, _creds, channel in channels:
                stack.callback(channel.close)

    async def aclose(self) -> None:
        """Close every pooled async channel, ensuring all channels close even if one raises."""
        channels = list(self._channels)
        self._channels.clear()
        async with contextlib.AsyncExitStack() as stack:
            for _target, _insecure, _creds, channel in channels:
                stack.push_async_callback(channel.close)


def resolve_client_grpc_config(
    client: Any,
    target_resolver: Callable[[Any], str],
    overrides: Mapping[str, Any],
) -> tuple[str, list[tuple[str, str]], Any]:
    """Validate and resolve ``(target, metadata, channel_options)`` for ``client.grpc(...)``."""
    from .grpc import build_grpc_metadata  # noqa: PLC0415
    from .grpc._client import _ChannelOptions  # noqa: PLC0415

    target = overrides.get("target")
    insecure = overrides.get("insecure")
    credentials = overrides.get("credentials")
    extra_metadata = overrides.get("extra_metadata")

    resolved_target = target or target_resolver(client._base_url)
    has_credentials = (
        bool(client._init_api_key)
        or bool(client._init_bearer_token)
        or client._init_auth_provider is not None
        or any(key.lower() in {"authorization", "x-api-key"} for key in (extra_metadata or {}))
    )
    use_insecure = insecure if insecure is not None else (client._base_url.scheme != "https")
    if has_credentials:
        allow_plaintext = client._init_allow_insecure_http or _insecure_http_opted_in_by_env()
        _ensure_grpc_credential_target(
            resolved_target,
            configured_host=client._base_url.host if target is not None else None,
            refuse_plaintext=use_insecure and not allow_plaintext,
        )
    metadata = build_grpc_metadata(
        api_key=client._init_api_key,
        bearer_token=client._init_bearer_token,
        extra_metadata=extra_metadata,
    )
    return resolved_target, metadata, _ChannelOptions(credentials=credentials, insecure=use_insecure)


def _is_sdk_managed_http_client(http_client: Any) -> bool:
    transport = getattr(http_client, "_transport", None)
    return isinstance(transport, (RetryTransport, AsyncRetryTransport))


def get_or_create_grpc_pool(client: Any) -> GrpcChannelPool:
    """Return the gRPC channel pool shared across *client* and its transport-sharing clones."""
    http_client = getattr(client, "_client", None)
    if http_client is not None:
        pool = _POOLS_BY_HTTP_CLIENT.get(http_client)
        if pool is None:
            pool = GrpcChannelPool(owner=client)
            _POOLS_BY_HTTP_CLIENT[http_client] = pool
        return pool
    pool = getattr(client, "_grpc_pool_state", None)
    if not isinstance(pool, GrpcChannelPool):
        pool = GrpcChannelPool(owner=client)
        client._grpc_pool_state = pool
    return pool


def pop_owned_grpc_pool(client: Any) -> GrpcChannelPool | None:
    """Pop and return *client*'s gRPC channel pool if *client* is responsible for closing it."""
    http_client = getattr(client, "_client", None)
    if http_client is not None:
        if getattr(client, "_owns_client", False):
            return _POOLS_BY_HTTP_CLIENT.pop(http_client, None)
        if _is_sdk_managed_http_client(http_client):
            return None
        pool = _POOLS_BY_HTTP_CLIENT.get(http_client)
        if pool is not None and pool.owner is client:
            return _POOLS_BY_HTTP_CLIENT.pop(http_client, None)
        return None
    pool = getattr(client, "_grpc_pool_state", None)
    if isinstance(pool, GrpcChannelPool) and pool.owner is client:
        client._grpc_pool_state = None
        return pool
    return None
