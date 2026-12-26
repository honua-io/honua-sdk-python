"""Lazy gRPC channel pool and client factory helpers for ``HonuaClient`` / ``AsyncHonuaClient``."""

from __future__ import annotations

import contextlib
import weakref
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, cast

import httpx

from ._arguments import read_limit
from ._async_retry import AsyncRetryTransport
from ._credential_headers import carry_credential
from ._grpc_address import grpc_target_for
from ._http import _ensure_grpc_credential_target, _insecure_http_opted_in_by_env
from ._masked_printing import print_without_credentials
from ._retry import RetryTransport

if TYPE_CHECKING:
    from .grpc._client import GrpcTransport

#: The attribute that holds the pool on its scope. A registry of pools would keep every scope alive, because the
#: channels of a pool send through the scope.
_POOL_ATTRIBUTE = "_honua_grpc_pool"


@print_without_credentials
@dataclass(frozen=True, slots=True)
class GrpcHostConfig:
    """Explicit host client configuration snapshot used to build a gRPC channel."""

    base_url: httpx.URL
    api_key: str | None
    bearer_token: str | None
    auth_provider: Any
    allow_insecure_http: bool
    grpc_target: str | None = None
    web_transport: Any = None


@dataclass(frozen=True, slots=True)
class GrpcPoolBinding:
    """Ownership and sharing key describing how a client participates in gRPC channel pooling."""

    owner: Any
    scope: Any
    owns_scope: bool


class _ChannelUnderPath:
    """A gRPC channel to a server that is published under a path."""

    def __init__(self, channel: Any, path_prefix: str) -> None:
        self._channel = channel
        self._path_prefix = path_prefix

    def unary_unary(self, method: str, *serializers: Any, **options: Any) -> Any:
        return self._channel.unary_unary(self._path_prefix + method, *serializers, **options)

    def unary_stream(self, method: str, *serializers: Any, **options: Any) -> Any:
        return self._channel.unary_stream(self._path_prefix + method, *serializers, **options)


class GrpcChannelPool:
    """Owner-scoped lazy pool of gRPC channels keyed by ``(target, insecure, credentials, transport)``."""

    def __init__(self, owner: Any) -> None:
        # Clients dropped without closing are collected automatically along with their channels.
        self._owners: weakref.WeakSet[Any] = weakref.WeakSet([owner])
        self._channels: list[tuple[tuple[str, bool, Any, str, int | None], Any]] = []
        self._tracked_channels: list[Any] = []

    def is_owned_by(self, client: Any) -> bool:
        """Return whether *client* is currently registered as an owner of this pool."""
        return client in self._owners

    def adopt(self, client: Any) -> None:
        """Register *client* as an active owner keeping this pool open."""
        self._owners.add(client)

    def release(self, client: Any) -> bool:
        """Unregister *client* and return whether no active owners remain."""
        self._owners.discard(client)
        return not self._owners

    def acquire(
        self,
        target: str,
        options: Any,
        opener: Callable[[str, Any], Any],
    ) -> Any:
        """Return a channel for ``(target, options)``, whose calls go under the path prefix of *options*."""
        channel = self._acquire_origin(target, options, opener)
        return _ChannelUnderPath(channel, options.path_prefix) if options.path_prefix else channel

    def _acquire_origin(self, target: str, options: Any, opener: Callable[[str, Any], Any]) -> Any:
        """Return a cached channel for ``(target, options)`` or open and pool a new one."""
        if getattr(options, "interceptors", ()):
            channel = opener(target, options)
            self._tracked_channels.append(channel)
            return channel
        max_recv = getattr(options, "max_receive_message_length", None)
        key = (target, options.insecure, options.credentials, options.transport, max_recv)
        for (
            cached_target,
            cached_insecure,
            cached_creds,
            cached_transport,
            cached_max_recv,
        ), channel in self._channels:
            if (
                cached_target == target
                and cached_insecure is options.insecure
                and cached_creds is options.credentials
                and cached_transport == options.transport
                and cached_max_recv == max_recv
            ):
                return channel
        channel = opener(target, options)
        self._channels.append((key, channel))
        return channel

    def close(self) -> None:
        """Close every pooled sync channel, ensuring all channels close even if one raises."""
        channels = [channel for _key, channel in self._channels]
        channels.extend(self._tracked_channels)
        self._channels.clear()
        self._tracked_channels.clear()
        with contextlib.ExitStack() as stack:
            for channel in channels:
                stack.callback(channel.close)

    async def aclose(self) -> None:
        """Close every pooled async channel, ensuring all channels close even if one raises."""
        channels = [channel for _key, channel in self._channels]
        channels.extend(self._tracked_channels)
        self._channels.clear()
        self._tracked_channels.clear()
        async with contextlib.AsyncExitStack() as stack:
            for channel in channels:
                stack.push_async_callback(channel.close)


_HTTPS_DEFAULT_PORT = 443
_HTTP_DEFAULT_PORT = 80


def grpc_target_from_base_url(base_url: httpx.URL) -> str:
    """Derive a gRPC ``host:port`` dial target from an HTTP base URL."""
    host = base_url.raw_host.decode("ascii")
    if not host:
        raise ValueError("Cannot derive a gRPC target: the client base_url has no host.")
    port = base_url.port
    if port is None:
        port = _HTTPS_DEFAULT_PORT if base_url.scheme == "https" else _HTTP_DEFAULT_PORT
    return grpc_target_for(host, port)


def default_grpc_transport(base_url: httpx.URL) -> "GrpcTransport":
    """Pick gRPC-Web for HTTPS servers, whose CDN edge may downgrade native gRPC to HTTP/1.1."""
    return "grpc-web" if base_url.scheme == "https" else "grpc"


def _resolve_transport(requested: Any, default: "GrpcTransport") -> "GrpcTransport":
    transport = requested or default
    if transport not in ("grpc", "grpc-web"):
        raise ValueError(f"Unsupported gRPC transport {transport!r}; use 'grpc' or 'grpc-web'.")
    return cast("GrpcTransport", transport)


def import_grpc_module() -> Any:
    """Import ``honua_sdk.grpc``, raising a clear install command if ``grpcio`` is absent."""
    try:
        import importlib  # noqa: PLC0415

        return importlib.import_module("honua_sdk.grpc")
    except ModuleNotFoundError as exc:
        if exc.name == "grpc" or (exc.name is not None and exc.name.startswith("grpc.")):
            raise ImportError(
                "The 'grpc' extra is required for gRPC calls. Install it with: pip install \"honua-sdk[grpc]\""
            ) from exc
        raise


def resolve_client_grpc_config(
    config: GrpcHostConfig,
    overrides: Mapping[str, Any],
) -> tuple[str, list[tuple[str, str]], Any]:
    """Validate and resolve ``(target, metadata, channel_options)`` for ``client.grpc(...)``."""
    grpc_mod = import_grpc_module()
    build_grpc_metadata = grpc_mod.build_grpc_metadata
    from .grpc._client import DEFAULT_MAX_RECEIVE_MESSAGE_LENGTH, _ChannelOptions  # noqa: PLC0415

    target = overrides.get("target")
    insecure = overrides.get("insecure")
    credentials = overrides.get("credentials")
    extra_metadata = overrides.get("extra_metadata") or {}
    raw_options = overrides.get("options") or {}
    unexpected_options = sorted(set(raw_options) - {"interceptors", "transport", "max_receive_message_length"})
    if unexpected_options:
        raise TypeError(f"Unexpected keyword argument {unexpected_options[0]!r}")
    interceptors = tuple(raw_options.get("interceptors") or ())
    max_recv = raw_options.get("max_receive_message_length", DEFAULT_MAX_RECEIVE_MESSAGE_LENGTH)
    explicit_target = target or config.grpc_target
    native_only = bool(interceptors) or credentials is not None or explicit_target is not None
    transport = _resolve_transport(
        raw_options.get("transport"), "grpc" if native_only else default_grpc_transport(config.base_url)
    )

    resolved_target = (explicit_target or grpc_target_from_base_url(config.base_url)).strip()
    has_credentials = (
        bool(config.api_key)
        or bool(config.bearer_token)
        or config.auth_provider is not None
        or carry_credential(extra_metadata)
    )
    configured_target = config.grpc_target or grpc_target_from_base_url(config.base_url)
    use_insecure = insecure if insecure is not None else (config.base_url.scheme != "https")
    if has_credentials or (extra_metadata and resolved_target != configured_target.strip()):
        allow_plaintext = config.allow_insecure_http or _insecure_http_opted_in_by_env()
        _ensure_grpc_credential_target(
            resolved_target,
            configured_target=configured_target,
            refuse_plaintext=has_credentials and use_insecure and not allow_plaintext,
        )
    metadata = build_grpc_metadata(
        api_key=config.api_key,
        bearer_token=config.bearer_token,
        extra_metadata=extra_metadata,
    )
    return (
        resolved_target,
        metadata,
        _ChannelOptions(
            credentials=credentials, insecure=use_insecure, interceptors=interceptors, transport=transport,
            path_prefix="" if explicit_target else _encoded_path(config.base_url),
            web_transport=config.web_transport,
            max_receive_message_length=max_recv,
        ),
    )


def _encoded_path(base_url: httpx.URL) -> str:
    return base_url.raw_path.partition(b"?")[0].decode("ascii").rstrip("/")


def grpc_call_seconds(client: Any, timeout: float | httpx.Timeout | None) -> float | None:
    """Return how long a call may wait for the server: *timeout*, or else the timeout of *client*."""
    if timeout is None:
        timeout = client._options_timeout
    if timeout is None:
        timeout = client._client.timeout
    return read_limit(timeout)


def _is_sdk_managed_http_client(http_client: Any) -> bool:
    transport = getattr(http_client, "_transport", None)
    return isinstance(transport, (RetryTransport, AsyncRetryTransport))


def get_or_create_grpc_pool(binding: GrpcPoolBinding) -> GrpcChannelPool:
    """Return the gRPC channel pool shared across *binding.owner* and its transport-sharing clones."""
    pool_key = binding.scope if binding.scope is not None else binding.owner
    pool = _pool_of(pool_key)
    if pool is None:
        pool = GrpcChannelPool(owner=binding.owner)
        setattr(pool_key, _POOL_ATTRIBUTE, pool)
    pool.adopt(binding.owner)
    return pool


def _pool_of(scope: Any) -> GrpcChannelPool | None:
    pool = getattr(scope, _POOL_ATTRIBUTE, None)
    return pool if isinstance(pool, GrpcChannelPool) else None


def _pop_pool(scope: Any) -> GrpcChannelPool | None:
    pool = _pool_of(scope)
    if pool is not None:
        delattr(scope, _POOL_ATTRIBUTE)
    return pool


def pop_owned_grpc_pool(binding: GrpcPoolBinding) -> GrpcChannelPool | None:
    """Pop and return the gRPC channel pool once no active client still uses it."""
    scope = binding.scope if binding.scope is not None else binding.owner
    pool = _pool_of(scope)
    if pool is None:
        return None
    if pool.release(binding.owner):
        return _pop_pool(scope)
    return None
