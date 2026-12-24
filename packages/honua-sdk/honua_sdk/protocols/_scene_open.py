"""Ergonomic scene opener managing resolution, optional scoped access sessions, and cleanup."""

from __future__ import annotations

import html
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import httpx

from honua_sdk._masked_printing import print_without_credentials
from honua_sdk._redaction import redact_url

from ._base import BinaryResponse, JsonObject
from ._scene_access import AsyncSceneAccessSession, SceneAccessSession
from ._scene_contracts import (
    HonuaSceneServingFormats,
    SceneAccessFetchOptions,
    SceneAccessSessionOptions,
    SceneEndpointFetchOptions,
)
from ._typed_responses import TilesetDocument

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .scenes import (
        AsyncSceneClient,
        HonuaSceneEndpoint,
        HonuaSceneResolution,
        SceneClient,
    )


@print_without_credentials
@dataclass(frozen=True)
class OpenSceneOptions:
    """Configuration for :meth:`SceneClient.open_scene` and :meth:`AsyncSceneClient.open_scene`."""

    endpoint_kind: str | None = None
    endpoint_format: str | None = None
    required_capabilities: Sequence[str] | None = None
    include_terrain: bool = True
    session_options: SceneAccessSessionOptions | None = None
    timeout: float | httpx.Timeout | None = None
    extra_headers: Mapping[str, str] | None = None


def _format_of(endpoint: "HonuaSceneEndpoint") -> str:
    return (endpoint.endpoint_format or endpoint.format or endpoint.kind).strip().lower()


def _serves_3d_tiles(endpoint: "HonuaSceneEndpoint") -> bool:
    stated = {str(name).strip().lower() for name in (endpoint.endpoint_format, endpoint.format, endpoint.kind)}
    return not stated.isdisjoint({HonuaSceneServingFormats.THREE_D_TILES, "tileset"})


def _select_open_endpoint(
    resolution: "HonuaSceneResolution",
    options: OpenSceneOptions,
    config: Mapping[str, Any],
) -> "HonuaSceneEndpoint | None":
    endpoint_cls: type[HonuaSceneEndpoint] = config["endpoint_cls"]
    error_cls: type[Exception] = config["error_cls"]
    if options.endpoint_kind is not None or options.endpoint_format is not None:
        selected = resolution.select_endpoint(kind=options.endpoint_kind, endpoint_format=options.endpoint_format)
        if selected is not None:
            return selected
        raise error_cls(
            f"Scene {resolution.scene_id!r} has no endpoint matching "
            f"kind={options.endpoint_kind!r}, format={options.endpoint_format!r}."
        )
    if resolution.endpoints:
        tilesets = (endpoint for endpoint in resolution.endpoints if _serves_3d_tiles(endpoint))
        return next(tilesets, resolution.endpoints[0])
    if resolution.tileset_url:
        return endpoint_cls(
            kind="tileset",
            url=resolution.tileset_url,
            format=resolution.serving_format,
            endpoint_format=resolution.serving_format,
            requires_authentication=resolution.auth.requires_authentication,
        )
    return None


def _needs_access_session(endpoint: "HonuaSceneEndpoint | None") -> bool:
    if endpoint is None:
        return False
    return endpoint.access_session is not None or endpoint.requires_authentication


def _opened_scene_html(state: _OpenedState, session: object | None) -> str:
    endpoint = state.endpoint
    protected = session is not None or (endpoint is not None and endpoint.requires_authentication)
    rows = (
        ("Scene", state.resolution.scene_id),
        (
            "Format",
            (endpoint.endpoint_format or endpoint.format or state.resolution.serving_format or "unknown")
            if endpoint
            else (state.resolution.serving_format or "unknown"),
        ),
        ("Endpoint", redact_url(endpoint.url) if endpoint else "none"),
        ("Access", "protected (scoped session)" if protected else "public"),
    )
    body = "".join(
        f"<tr><th style='text-align:left;padding:2px 8px'>{html.escape(k)}</th>"
        f"<td style='padding:2px 8px'>{html.escape(v)}</td></tr>"
        for k, v in rows
    )
    return f"<div><strong>OpenedScene</strong><table><tbody>{body}</tbody></table></div>"


@dataclass(frozen=True)
class _OpenedState:
    resolution: "HonuaSceneResolution"
    endpoint: "HonuaSceneEndpoint | None"
    error_cls: type[Exception]
    enumerate_contents: Any


class _BaseOpenedScene:
    """Shared metadata properties and notebook representation for opened scenes."""

    def __init__(self, state: _OpenedState, session: SceneAccessSession | AsyncSceneAccessSession | None) -> None:
        self._state = state
        self._session = session

    @property
    def scene_id(self) -> str:
        """Resolved scene identifier."""
        return self._state.resolution.scene_id

    @property
    def resolution(self) -> "HonuaSceneResolution":
        """Underlying :class:`HonuaSceneResolution`."""
        return self._state.resolution

    @property
    def endpoint(self) -> "HonuaSceneEndpoint | None":
        """Selected render endpoint for asset and tileset reads."""
        return self._state.endpoint

    @property
    def is_protected(self) -> bool:
        """Whether this opened scene uses or requires a scoped access session."""
        return self._session is not None or (
            self._state.endpoint is not None and self._state.endpoint.requires_authentication
        )

    def _require_endpoint(self) -> "HonuaSceneEndpoint":
        if self._state.endpoint is None:
            raise self._state.error_cls(f"Scene {self.scene_id!r} resolved without a fetchable endpoint.")
        return self._state.endpoint

    def _require_tileset_endpoint(self) -> None:
        """Refuse an endpoint of terrain or another format, whose document would read as a tileset without tiles."""
        endpoint = self._state.endpoint
        if endpoint is None or _serves_3d_tiles(endpoint):
            return
        if HonuaSceneServingFormats.is_supported(_format_of(endpoint)) or _format_of(endpoint) == "terrain":
            raise self._state.error_cls(
                f"Scene {self.scene_id!r} is open on its {_format_of(endpoint)} endpoint, which has no tileset."
                " Open it with endpoint_format='3d-tiles'."
            )

    def _to_tileset_document(self, payload: Mapping[str, Any]) -> TilesetDocument:
        return TilesetDocument.from_dict(payload, contents=self._state.enumerate_contents(payload))

    def _repr_html_(self) -> str:
        return _opened_scene_html(self._state, self._session)


class OpenedScene(_BaseOpenedScene):
    """Synchronous opened scene handle managing optional scoped-session cleanup."""

    _session: SceneAccessSession | None

    def __init__(
        self,
        client: "SceneClient",
        state: _OpenedState,
        session: SceneAccessSession | None = None,
    ) -> None:
        super().__init__(state, session)
        self._client = client

    @property
    def session(self) -> SceneAccessSession | None:
        """Active scoped access session for protected scenes, or ``None`` for public scenes."""
        return self._session

    def __enter__(self) -> "OpenedScene":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        """Close any owned scoped access session."""
        if self._session is not None:
            self._session.close()

    def refresh_session(self, timeout: float | httpx.Timeout | None = None) -> None:
        """Refresh the scoped access session for a protected scene."""
        if self._session is None:
            raise self._state.error_cls(f"Scene {self.scene_id!r} has no scoped access session to refresh.")
        self._session.refresh(timeout=timeout)

    def fetch_asset(
        self,
        target_uri: str | None = None,
        *,
        fetch_options: SceneAccessFetchOptions | None = None,
    ) -> BinaryResponse:
        """Fetch the scene endpoint or a nested asset URI under the active access boundary."""
        endpoint = self._require_endpoint()
        opts = SceneEndpointFetchOptions(target_uri=target_uri, session=self._session, fetch_options=fetch_options)
        return self._client.fetch_endpoint_asset(endpoint, opts)

    def fetch_endpoint_json(
        self,
        target_uri: str | None = None,
        *,
        fetch_options: SceneAccessFetchOptions | None = None,
    ) -> JsonObject:
        """Fetch and decode a JSON document from the resolved scene endpoint or a nested URI."""
        endpoint = self._require_endpoint()
        opts = SceneEndpointFetchOptions(target_uri=target_uri, session=self._session, fetch_options=fetch_options)
        return self._client.fetch_endpoint_json(endpoint, opts)

    def fetch_tileset(self, fetch_options: SceneAccessFetchOptions | None = None) -> TilesetDocument:
        """Fetch and parse the scene's 3D Tiles root as a typed :class:`TilesetDocument`."""
        self._require_tileset_endpoint()
        payload = (
            self.fetch_endpoint_json(fetch_options=fetch_options)
            if self._state.endpoint is not None
            else self._client.get_tileset(self.scene_id)
        )
        return self._to_tileset_document(payload)


class AsyncOpenedScene(_BaseOpenedScene):
    """Asynchronous opened scene handle managing optional scoped-session cleanup."""

    _session: AsyncSceneAccessSession | None

    def __init__(
        self,
        client: "AsyncSceneClient",
        state: _OpenedState,
        session: AsyncSceneAccessSession | None = None,
    ) -> None:
        super().__init__(state, session)
        self._client = client

    @property
    def session(self) -> AsyncSceneAccessSession | None:
        """Active async scoped access session for protected scenes, or ``None`` for public scenes."""
        return self._session

    async def __aenter__(self) -> "AsyncOpenedScene":
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.close()

    async def close(self) -> None:
        """Close any owned scoped access session."""
        if self._session is not None:
            await self._session.close()

    async def refresh_session(self, timeout: float | httpx.Timeout | None = None) -> None:
        """Refresh the scoped access session for a protected scene."""
        if self._session is None:
            raise self._state.error_cls(f"Scene {self.scene_id!r} has no scoped access session to refresh.")
        await self._session.refresh(timeout=timeout)

    async def fetch_asset(
        self,
        target_uri: str | None = None,
        *,
        fetch_options: SceneAccessFetchOptions | None = None,
    ) -> BinaryResponse:
        """Fetch the scene endpoint or a nested asset URI under the active access boundary."""
        endpoint = self._require_endpoint()
        opts = SceneEndpointFetchOptions(target_uri=target_uri, session=self._session, fetch_options=fetch_options)
        return await self._client.fetch_endpoint_asset(endpoint, opts)

    async def fetch_endpoint_json(
        self,
        target_uri: str | None = None,
        *,
        fetch_options: SceneAccessFetchOptions | None = None,
    ) -> JsonObject:
        """Fetch and decode a JSON document from the resolved scene endpoint or a nested URI."""
        endpoint = self._require_endpoint()
        opts = SceneEndpointFetchOptions(target_uri=target_uri, session=self._session, fetch_options=fetch_options)
        return await self._client.fetch_endpoint_json(endpoint, opts)

    async def fetch_tileset(self, fetch_options: SceneAccessFetchOptions | None = None) -> TilesetDocument:
        """Fetch and parse the scene's 3D Tiles root as a typed :class:`TilesetDocument`."""
        self._require_tileset_endpoint()
        payload = (
            await self.fetch_endpoint_json(fetch_options=fetch_options)
            if self._state.endpoint is not None
            else await self._client.get_tileset(self.scene_id)
        )
        return self._to_tileset_document(payload)


def open_scene_sync(
    client: "SceneClient",
    scene_id: str,
    config: Mapping[str, Any],
) -> OpenedScene:
    """Resolve *scene_id*, acquire a scoped session when required, and return :class:`OpenedScene`."""
    opts: OpenSceneOptions = config["options"] or OpenSceneOptions()
    resolution = client.resolve_scene(
        scene_id,
        required_capabilities=opts.required_capabilities,
        include_terrain=opts.include_terrain,
        timeout=opts.timeout,
        extra_headers=opts.extra_headers,
    )
    endpoint = _select_open_endpoint(resolution, opts, config)
    session: SceneAccessSession | None = None
    if _needs_access_session(endpoint):
        target = endpoint if endpoint is not None and endpoint.access_session is not None else resolution
        session = client.acquire_access_session(target, opts.session_options)
    state = _OpenedState(resolution, endpoint, config["error_cls"], config["enumerate_contents"])
    return OpenedScene(client, state, session=session)


async def open_scene_async(
    client: "AsyncSceneClient",
    scene_id: str,
    config: Mapping[str, Any],
) -> AsyncOpenedScene:
    """Resolve *scene_id* asynchronously, acquire a session when required, and return :class:`AsyncOpenedScene`."""
    opts: OpenSceneOptions = config["options"] or OpenSceneOptions()
    resolution = await client.resolve_scene(
        scene_id,
        required_capabilities=opts.required_capabilities,
        include_terrain=opts.include_terrain,
        timeout=opts.timeout,
        extra_headers=opts.extra_headers,
    )
    endpoint = _select_open_endpoint(resolution, opts, config)
    session: AsyncSceneAccessSession | None = None
    if _needs_access_session(endpoint):
        target = endpoint if endpoint is not None and endpoint.access_session is not None else resolution
        session = await client.acquire_access_session(target, opts.session_options)
    state = _OpenedState(resolution, endpoint, config["error_cls"], config["enumerate_contents"])
    return AsyncOpenedScene(client, state, session=session)
