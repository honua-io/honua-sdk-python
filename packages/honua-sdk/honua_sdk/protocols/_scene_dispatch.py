"""Protocol-level dispatch helpers connecting SceneClient to scoped access sessions."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import httpx

from honua_sdk.errors import HonuaError

from ._base import BinaryResponse, JsonObject
from ._scene_access import AsyncSceneAccessSession, SceneAccessSession, _select_transport, _SessionInitState
from ._scene_contracts import (
    HonuaSceneAccessSessionAffordance,
    SceneAccessFetchOptions,
    parse_access_envelope_payload,
)
from ._scene_scope import resolve_nested_scene_url
from ._scene_transport import (
    _fetch_public_endpoint_async,
    _fetch_public_endpoint_sync,
    async_scene_asset_client,
    scene_asset_client,
)


def _extract_affordance(target: Any, error_cls: type[HonuaError]) -> HonuaSceneAccessSessionAffordance:
    if isinstance(target, HonuaSceneAccessSessionAffordance):
        affordance: HonuaSceneAccessSessionAffordance | None = target
    elif hasattr(target, "access_session"):
        affordance = target.access_session
    elif hasattr(target, "endpoints"):
        affordance = next((ep.access_session for ep in target.endpoints if ep.access_session is not None), None)
    else:
        raise TypeError("Expected HonuaSceneEndpoint, HonuaSceneResolution, or HonuaSceneAccessSessionAffordance.")
    if affordance is None:
        raise error_cls("Resolved scene endpoint does not declare an accessSession affordance.")
    if affordance.method.strip().upper() != "POST":
        raise error_cls(f"Scene access-session acquisition requires POST, got {affordance.method!r}.")
    return affordance


def _resolve_endpoint_url(endpoint: Any, options: Any) -> str:
    if options is not None and options.target_uri is not None:
        return resolve_nested_scene_url(endpoint.url, options.target_uri)
    return str(endpoint.url)


def _acquire_sync_session_for_protocol(protocol: Any, target: Any, config: Mapping[str, Any]) -> SceneAccessSession:
    error_cls: type[HonuaError] = config["error_cls"]
    opts = config["options"]
    affordance = _extract_affordance(target, error_cls)
    payload = protocol._json(affordance.method.upper(), affordance.href, timeout=opts.timeout)
    envelope = parse_access_envelope_payload(payload, error_cls)
    selected = _select_transport(envelope.transports, opts.transport_kind, error_cls)
    http_client = scene_asset_client(protocol.client)
    return SceneAccessSession(
        _SessionInitState(
            envelope=envelope,
            affordance=affordance,
            selected_transport=selected,
            error_cls=error_cls,
            http_client=http_client,
            owns_http_client=True,
            refresh_callback=lambda aff, to: protocol._json(aff.method.upper(), aff.href, timeout=to),
            clock=opts.clock,
            allow_insecure_http=getattr(protocol.client, "_init_allow_insecure_http", False),
        )
    )


async def _acquire_async_session_for_protocol(
    protocol: Any,
    target: Any,
    config: Mapping[str, Any],
) -> AsyncSceneAccessSession:
    error_cls: type[HonuaError] = config["error_cls"]
    opts = config["options"]
    affordance = _extract_affordance(target, error_cls)
    payload = await protocol._json(affordance.method.upper(), affordance.href, timeout=opts.timeout)
    envelope = parse_access_envelope_payload(payload, error_cls)
    selected = _select_transport(envelope.transports, opts.transport_kind, error_cls)
    http_client = async_scene_asset_client(protocol.client)

    async def _refresh(aff: Any, timeout: float | httpx.Timeout | None) -> JsonObject:
        return dict(await protocol._json(aff.method.upper(), aff.href, timeout=timeout))

    return AsyncSceneAccessSession(
        _SessionInitState(
            envelope=envelope,
            affordance=affordance,
            selected_transport=selected,
            error_cls=error_cls,
            http_client=http_client,
            owns_http_client=True,
            refresh_callback=_refresh,
            clock=opts.clock,
            allow_insecure_http=getattr(protocol.client, "_init_allow_insecure_http", False),
        )
    )


def _fetch_scene_endpoint_sync(protocol: Any, endpoint: Any, config: Mapping[str, Any]) -> BinaryResponse:
    error_cls: type[HonuaError] = config["error_cls"]
    options = config["options"]
    target_url = _resolve_endpoint_url(endpoint, options)
    session = options.session if options is not None else None
    fetch_opts = options.fetch_options if options is not None else None
    if session is not None:
        if not isinstance(session, SceneAccessSession):
            raise TypeError("SceneClient.fetch_endpoint_asset requires a synchronous SceneAccessSession.")
        return session.fetch(target_url, fetch_opts)
    if endpoint.requires_authentication:
        raise error_cls("Protected scene endpoint requires a scoped access session from acquire_access_session().")
    return _fetch_public_endpoint_sync(
        protocol.client,
        target_url,
        {"error_cls": error_cls, "fetch_options": fetch_opts or SceneAccessFetchOptions()},
    )


async def _fetch_scene_endpoint_async(protocol: Any, endpoint: Any, config: Mapping[str, Any]) -> BinaryResponse:
    error_cls: type[HonuaError] = config["error_cls"]
    options = config["options"]
    target_url = _resolve_endpoint_url(endpoint, options)
    session = options.session if options is not None else None
    fetch_opts = options.fetch_options if options is not None else None
    if session is not None:
        if not isinstance(session, AsyncSceneAccessSession):
            raise TypeError("AsyncSceneClient.fetch_endpoint_asset requires an AsyncSceneAccessSession.")
        return await session.fetch(target_url, fetch_opts)
    if endpoint.requires_authentication:
        raise error_cls("Protected scene endpoint requires a scoped access session from acquire_access_session().")
    return await _fetch_public_endpoint_async(
        protocol.client,
        target_url,
        {"error_cls": error_cls, "fetch_options": fetch_opts or SceneAccessFetchOptions()},
    )
