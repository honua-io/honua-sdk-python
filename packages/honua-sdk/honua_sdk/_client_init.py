"""Shared initialization, event-hook, and cloning helpers for sync/async clients."""

from __future__ import annotations

import copy
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, TypeVar

import httpx

from ._http import (
    _ensure_secure_credential_transport,
    _validate_auth_configuration,
    _validate_external_client_auth_configuration,
)

if TYPE_CHECKING:
    from .auth import AuthProvider
    from .models import DataPlaneCapabilities

_ClientT = TypeVar("_ClientT", bound="_HonuaClientState")


@dataclass(frozen=True, slots=True)
class ClientInitSpec:
    """Validated constructor inputs shared between sync and async clients."""

    base_url: str
    timeout: float
    api_key: str | None
    bearer_token: str | None
    auth_provider: Any
    follow_redirects: bool
    transport: Any
    max_retries: int
    allow_insecure_http: bool
    external_client: Any = None


@dataclass(frozen=True, slots=True)
class ClientCloneOverrides:
    """Option overrides passed to ``with_options``."""

    timeout: float | None = None
    max_retries: int | None = None
    base_url: str | None = None
    client_label: str = "httpx.Client"


class _HonuaClientState:
    """Internal state declarations shared by ``HonuaClient`` and ``AsyncHonuaClient``."""

    _init_base_url: str
    _init_timeout: float
    _init_api_key: str | None
    _init_bearer_token: str | None
    _init_auth_provider: AuthProvider | None
    _init_follow_redirects: bool
    _init_max_retries: int
    _init_allow_insecure_http: bool
    _init_event_hooks: dict[str, tuple[Callable[..., Any], ...]] | None
    _owns_client: bool
    _options_timeout: float | None
    _options_max_retries: int | None
    _discovered_capabilities: DataPlaneCapabilities | None
    _default_grpc_target: str | None
    _retry_methods: frozenset[str]
    _base_url: httpx.URL


def extract_event_hooks(
    options: Mapping[str, Any],
    *,
    external_client: object | None,
) -> dict[str, tuple[Callable[..., Any], ...]] | None:
    """Validate and freeze caller-supplied ``event_hooks`` kwargs for client init."""
    unexpected = sorted(set(options) - {"event_hooks"})
    if unexpected:
        raise TypeError(f"Unexpected keyword argument {unexpected[0]!r}")
    raw = options.get("event_hooks")
    if raw is None:
        return None
    if external_client is not None:
        raise ValueError("Provide `event_hooks` only when not passing a pre-built `client`.")
    normalized: dict[str, tuple[Callable[..., Any], ...]] = {}
    for hook_name, callbacks in raw.items():
        if hook_name not in ("request", "response"):
            raise ValueError(f"Unsupported event_hooks key {hook_name!r}; expected 'request' or 'response'.")
        normalized[hook_name] = tuple(callbacks)
    return normalized


def merge_event_hooks(
    sdk_request_hook: Callable[..., Any],
    user_hooks: Mapping[str, Sequence[Callable[..., Any]]] | None,
) -> dict[str, list[Callable[..., Any]]]:
    """Merge SDK auth request hook ahead of any user-supplied httpx event hooks."""
    merged: dict[str, list[Callable[..., Any]]] = {"request": [sdk_request_hook]}
    if user_hooks:
        for hook_name, callbacks in user_hooks.items():
            merged.setdefault(hook_name, []).extend(callbacks)
    return merged


def apply_client_init(
    target: _HonuaClientState,
    spec: ClientInitSpec,
    options: Mapping[str, Any],
) -> None:
    """Validate constructor inputs and populate shared state on *target*."""
    if spec.external_client is not None and spec.transport is not None:
        raise ValueError("Provide either `client` or `transport`, not both.")
    event_hooks = extract_event_hooks(options, external_client=spec.external_client)
    _validate_auth_configuration(bearer_token=spec.bearer_token, auth_provider=spec.auth_provider)
    _validate_external_client_auth_configuration(
        client=spec.external_client,
        api_key=spec.api_key,
        bearer_token=spec.bearer_token,
        auth_provider=spec.auth_provider,
    )
    _ensure_secure_credential_transport(
        spec.base_url,
        has_credentials=bool(spec.api_key) or bool(spec.bearer_token) or spec.auth_provider is not None,
        allow_insecure_http=spec.allow_insecure_http,
    )

    target._init_base_url = spec.base_url
    target._init_timeout = spec.timeout
    target._init_api_key = spec.api_key
    target._init_bearer_token = spec.bearer_token
    target._init_auth_provider = spec.auth_provider
    target._init_follow_redirects = spec.follow_redirects
    target._init_max_retries = spec.max_retries
    target._init_allow_insecure_http = spec.allow_insecure_http
    target._init_event_hooks = event_hooks
    target._owns_client = spec.external_client is None
    target._options_timeout = None
    target._options_max_retries = None
    target._discovered_capabilities = None
    target._default_grpc_target = None
    target._retry_methods = frozenset()


def clone_client_with_options(
    source: _ClientT,
    overrides: ClientCloneOverrides,
    wrap_transport: Callable[[Any], Any],
) -> _ClientT:
    """Return a transport-sharing or independent clone with *overrides* applied."""
    base_url = overrides.base_url
    timeout = overrides.timeout
    max_retries = overrides.max_retries
    if source._init_base_url is None and base_url is None and source._base_url is None:
        raise ValueError(
            "with_options() requires base_url when the original client was "
            f"constructed with a pre-built {overrides.client_label}."
        )
    needs_independent_clone = base_url is not None or (
        timeout is not None and timeout < source._init_timeout
    )
    if needs_independent_clone:
        effective_timeout = (
            timeout
            if (timeout is not None and timeout < source._init_timeout)
            else source._init_timeout
        )
        source_transport = getattr(source, "_init_transport", None)
        clone_transport = wrap_transport(source_transport) if source_transport is not None else None
        cls: Any = source.__class__
        clone: _ClientT = cls(
            base_url if base_url is not None else source._init_base_url,
            timeout=effective_timeout,
            api_key=source._init_api_key,
            bearer_token=source._init_bearer_token,
            auth_provider=source._init_auth_provider,
            follow_redirects=source._init_follow_redirects,
            transport=clone_transport,
            max_retries=source._init_max_retries,
            allow_insecure_http=source._init_allow_insecure_http,
            event_hooks=source._init_event_hooks,
        )
        clone._options_timeout = timeout if timeout is not None else source._options_timeout
        clone._options_max_retries = (
            max_retries if max_retries is not None else source._options_max_retries
        )
        if base_url is None:
            clone._discovered_capabilities = source._discovered_capabilities
            clone._default_grpc_target = source._default_grpc_target
        return clone

    clone = copy.copy(source)
    clone._owns_client = False
    clone._options_timeout = timeout if timeout is not None else source._options_timeout
    clone._options_max_retries = (
        max_retries if max_retries is not None else source._options_max_retries
    )
    return clone
