"""Opaque, non-serializable scoped access sessions for protected Honua scenes."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, NoReturn, TypeAlias
from urllib.parse import parse_qsl, quote, urlsplit, urlunsplit

import httpx

from honua_sdk._followed_addresses import FollowedAddresses
from honua_sdk._http import HTTP_LIBRARY_ERRORS, ensure_secure_credential_transport
from honua_sdk._redaction import REDACTED
from honua_sdk.errors import HonuaError

from ._base import BinaryResponse, JsonObject
from ._scene_contracts import (
    HonuaSceneAccessSessionAffordance,
    HonuaSceneCredentialTransport,
    SceneAccessFetchOptions,
    _ParsedAccessEnvelope,
    parse_access_envelope_payload,
)
from ._scene_scope import (
    HonuaSceneAssetScope,
    canonicalize_scene_request_url,
    has_url_userinfo,
    is_url_in_asset_scope,
    resolve_nested_scene_url,
    sanitize_scene_headers,
    strip_credential_query_params,
)
from ._scene_transport import (
    HTTP_SEE_OTHER,
    HTTP_SUCCESS_MAX,
    HTTP_SUCCESS_MIN,
    REDIRECT_STATUS_CODES,
    _next_redirect_step,
    _parse_json_document,
    _sanitize_binary_response,
    _sanitize_http_error,
    _sanitize_transport_error,
    _send_session_request_async,
    _send_session_request_sync,
    request_timeout,
)

SceneRequestHook: TypeAlias = Callable[[httpx.Request], None]
AsyncSceneRequestHook: TypeAlias = Callable[[httpx.Request], Awaitable[None]]

_TOKEN_PLACEHOLDER = "{token}"  # noqa: S105 -- template placeholder, not a secret


@dataclass(frozen=True)
class _SessionInitState:
    envelope: _ParsedAccessEnvelope
    affordance: HonuaSceneAccessSessionAffordance | None
    selected_transport: HonuaSceneCredentialTransport
    error_cls: type[HonuaError]
    http_client: Any
    owns_http_client: bool
    refresh_callback: Any
    clock: Callable[[], datetime] | None = None
    allow_insecure_http: bool = False


def _select_transport(
    transports: tuple[HonuaSceneCredentialTransport, ...],
    preferred_kind: str | None,
    error_cls: type[HonuaError],
) -> HonuaSceneCredentialTransport:
    if preferred_kind is not None:
        normalized = preferred_kind.strip().lower()
        matches = [item for item in transports if item.kind == normalized]
        if not matches:
            raise error_cls(f"Scene access envelope does not advertise credential transport {preferred_kind!r}.")
        return next((item for item in matches if item.preferred), matches[0])
    header_transports = [item for item in transports if item.kind == "header"]
    pool = header_transports or list(transports)
    return next((item for item in pool if item.preferred), pool[0])


def _attach_query_param(url: httpx.URL, name: str, value: str) -> httpx.URL:
    split = urlsplit(str(url))
    pairs = [(k, v) for k, v in parse_qsl(split.query, keep_blank_values=True) if k.lower() != name.lower()]
    pairs.append((name, value))
    encoded = "&".join(f"{quote(k, safe='')}={quote(v, safe='')}" for k, v in pairs)
    return httpx.URL(urlunsplit(split._replace(query=encoded)))


class _BaseSceneAccessSession:
    """Shared opaque, non-serializable scoped credential boundary."""

    __slots__ = (
        "_affordance",
        "_allow_insecure_http",
        "_allowed_methods",
        "_asset_scopes",
        "_clock",
        "_contract_version",
        "_error_cls",
        "_expires_at",
        "_http_client",
        "_owns_http_client",
        "_refresh_after",
        "_refresh_callback",
        "_scene_id",
        "_secret_token",
        "_selected_transport",
        "_transports",
    )

    def __init__(self, state: _SessionInitState) -> None:
        self._affordance = state.affordance
        self._allow_insecure_http = state.allow_insecure_http
        self._clock = state.clock
        self._error_cls = state.error_cls
        self._http_client = state.http_client
        self._owns_http_client = state.owns_http_client
        self._refresh_callback = state.refresh_callback
        self._apply_envelope(state.envelope, state.selected_transport)

    def _apply_envelope(
        self,
        envelope: _ParsedAccessEnvelope,
        selected_transport: HonuaSceneCredentialTransport,
    ) -> None:
        self._scene_id = envelope.scene_id
        self._secret_token = envelope._secret_token
        self._expires_at = envelope.expires_at
        self._refresh_after = envelope.refresh_after
        self._allowed_methods = envelope.allowed_methods
        self._contract_version = envelope.contract_version
        self._transports = envelope.transports
        self._asset_scopes = envelope.asset_scopes
        self._selected_transport = selected_transport

    @property
    def scene_id(self) -> str:
        return self._scene_id

    @property
    def contract_version(self) -> str:
        return self._contract_version

    @property
    def expires_at(self) -> datetime:
        return self._expires_at

    @property
    def refresh_after(self) -> datetime:
        return self._refresh_after

    @property
    def allowed_methods(self) -> tuple[str, ...]:
        return self._allowed_methods

    @property
    def transports(self) -> tuple[HonuaSceneCredentialTransport, ...]:
        return self._transports

    @property
    def asset_scopes(self) -> tuple[HonuaSceneAssetScope, ...]:
        return self._asset_scopes

    @property
    def selected_transport(self) -> HonuaSceneCredentialTransport:
        return self._selected_transport

    def _header_transport_names(self) -> tuple[str, ...]:
        return tuple(item.name for item in self._transports if item.kind == "header")

    def _query_transport_names(self) -> tuple[str, ...]:
        return tuple(item.name for item in self._transports if item.kind == "query")

    def _now(self, utc_now: datetime | None = None) -> datetime:
        if utc_now is not None:
            return utc_now
        return self._clock() if self._clock is not None else datetime.now(tz=UTC)

    def is_expired(self, utc_now: datetime | None = None) -> bool:
        return self._now(utc_now) >= self._expires_at

    def should_refresh(self, utc_now: datetime | None = None) -> bool:
        return self._now(utc_now) >= self._refresh_after

    def is_in_scope(self, url: str) -> bool:
        return is_url_in_asset_scope(url, self._asset_scopes)

    def canonical_cache_key(self, url: str) -> str:
        return strip_credential_query_params(url, self._query_transport_names())

    def apply_to_request(self, request: httpx.Request, *, utc_now: datetime | None = None) -> bool:
        """Strip credentials first, canonicalize, then attach only when *request* is strictly in scope.

        Raises:
            ValueError: The scope of the server allows plain HTTP to a host that is not
                loopback, and the client was not created with ``allow_insecure_http=True``.
        """
        self._strip_request_credentials(request)
        if request.method.upper() not in self._allowed_methods or self.is_expired(utc_now):
            return False
        canonical_url = canonicalize_scene_request_url(str(request.url), self._query_transport_names())
        if canonical_url is None or not self.is_in_scope(canonical_url):
            return False
        ensure_secure_credential_transport(
            canonical_url, has_credentials=True, allow_insecure_http=self._allow_insecure_http
        )
        if canonical_url != str(request.url):
            request.url = httpx.URL(canonical_url)
        value = self._selected_transport.value_template.replace(_TOKEN_PLACEHOLDER, self._secret_token)
        if self._selected_transport.kind == "header":
            request.headers[self._selected_transport.name] = value
            return True
        request.url = _attach_query_param(request.url, self._selected_transport.name, value)
        return True

    def _strip_request_credentials(self, request: httpx.Request) -> None:
        blocked = {
            "authorization",
            "cookie",
            "proxy-authorization",
            "set-cookie",
            "x-api-key",
            "x-honua-token",
            *(name.lower() for name in self._header_transport_names()),
        }
        for key in list(request.headers.keys()):
            if key.lower() in blocked:
                del request.headers[key]
        cleaned_url = strip_credential_query_params(str(request.url), self._query_transport_names())
        if cleaned_url != str(request.url):
            request.url = httpx.URL(cleaned_url)

    def _prepare_initial_request(
        self,
        url: str,
        options: SceneAccessFetchOptions,
    ) -> tuple[str, str, dict[str, str], bool]:
        method = options.method.strip().upper()
        if method not in self._allowed_methods:
            raise self._error_cls(f"HTTP method {method!r} is not permitted by scene access session.")
        if self.is_expired():
            raise self._error_cls("Scene access session has expired; refresh before fetching assets.")
        if has_url_userinfo(url):
            raise self._error_cls("Refusing scene asset URL containing user-info credentials.")
        canonical_url = canonicalize_scene_request_url(url, self._query_transport_names())
        clean_url = canonical_url or strip_credential_query_params(url, self._query_transport_names())
        safe_headers = sanitize_scene_headers(options.headers or {}, self._header_transport_names())
        return method, clean_url, safe_headers, canonical_url is not None

    def _evaluate_hop(
        self,
        current: tuple[str, str],
        response: httpx.Response,
    ) -> tuple[tuple[str, str, bool] | None, BinaryResponse | None]:
        if response.status_code in REDIRECT_STATUS_CODES:
            method, current_url = current
            next_url, location = _next_redirect_step(current_url, response, self._query_transport_names())
            if location is None:
                raise self._error_cls("Scene asset redirect response is missing a Location header.")
            if has_url_userinfo(next_url):
                raise self._error_cls("Refusing scene asset redirect to a URL containing user-info.")
            next_method = "GET" if response.status_code == HTTP_SEE_OTHER and method != "HEAD" else method
            if next_method not in self._allowed_methods:
                raise self._error_cls(f"Redirect method {next_method!r} is not permitted by scene access session.")
            canonical_next = canonicalize_scene_request_url(next_url, self._query_transport_names())
            next_clean = canonical_next or strip_credential_query_params(next_url, self._query_transport_names())
            return (next_method, next_clean, canonical_next is not None), None
        if not HTTP_SUCCESS_MIN <= response.status_code < HTTP_SUCCESS_MAX:
            raise _sanitize_http_error(response, self._secret_token, self._header_transport_names())
        return None, _sanitize_binary_response(response, self._header_transport_names())

    def _apply_refreshed_payload(self, payload: Mapping[str, Any]) -> None:
        envelope = parse_access_envelope_payload(payload, self._error_cls)
        selected = _select_transport(envelope.transports, self._selected_transport.kind, self._error_cls)
        self._apply_envelope(envelope, selected)

    def __repr__(self) -> str:
        return (
            f"{type(self).__name__}(scene_id={self._scene_id!r}, contract_version={self._contract_version!r}, "
            f"transport={self._selected_transport.kind!r}, scopes={len(self._asset_scopes)}, "
            f"token={REDACTED!r}, expires_at={self._expires_at.isoformat()!r})"
        )

    def __str__(self) -> str:
        return self.__repr__()

    def __getstate__(self) -> NoReturn:
        raise TypeError(f"{type(self).__name__} is opaque and cannot be serialized.")

    def __reduce__(self) -> NoReturn:
        raise TypeError(f"{type(self).__name__} is opaque and cannot be serialized.")

    def __reduce_ex__(self, protocol: object) -> NoReturn:
        raise TypeError(f"{type(self).__name__} is opaque and cannot be serialized.")

    def __copy__(self) -> NoReturn:
        raise TypeError(f"{type(self).__name__} is opaque and cannot be copied.")

    def __deepcopy__(self, memo: object) -> NoReturn:
        raise TypeError(f"{type(self).__name__} is opaque and cannot be copied.")


class SceneAccessSession(_BaseSceneAccessSession):
    """Synchronous opaque, non-serializable scoped scene access session."""

    @property
    def request_hook(self) -> SceneRequestHook:
        def _hook(request: httpx.Request) -> None:
            self.apply_to_request(request)

        return _hook

    def __enter__(self) -> "SceneAccessSession":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        if self._owns_http_client:
            self._http_client.close()

    def refresh(self, timeout: float | httpx.Timeout | None = None) -> None:
        if self._refresh_callback is None or self._affordance is None:
            raise self._error_cls("Scene access session cannot refresh without an acquisition affordance.")
        self._apply_refreshed_payload(self._refresh_callback(self._affordance, timeout))

    def fetch(self, url: str, options: SceneAccessFetchOptions | None = None) -> BinaryResponse:
        opts = options or SceneAccessFetchOptions()
        method, current_url, safe_headers, can_authorize = self._prepare_initial_request(url, opts)
        followed = FollowedAddresses(self._allow_insecure_http)
        for _ in range(max(0, opts.max_redirects) + 1):
            followed.check(current_url)
            request = self._http_client.build_request(
                method, current_url, headers=safe_headers, timeout=request_timeout(opts.timeout)
            )
            if can_authorize and self.apply_to_request(request):
                followed.remember(current_url, frozenset({self._secret_token}))
            elif not can_authorize:
                self._strip_request_credentials(request)
            try:
                response = _send_session_request_sync(
                    self._http_client, request, max_bytes=opts.max_response_bytes
                )
            except HTTP_LIBRARY_ERRORS as exc:
                raise _sanitize_transport_error(exc, self._secret_token) from None
            redirect, result = self._evaluate_hop((method, current_url), response)
            if result is not None:
                return result
            if redirect is None:
                break
            method, current_url, can_authorize = redirect
        raise self._error_cls("Scene asset request exceeded maximum redirects.")

    def fetch_json(self, url: str, options: SceneAccessFetchOptions | None = None) -> JsonObject:
        return _parse_json_document(self.fetch(url, options).content, self._error_cls)

    def fetch_nested(self, base_url: str, target_uri: str) -> BinaryResponse:
        return self.fetch(resolve_nested_scene_url(base_url, target_uri))


class AsyncSceneAccessSession(_BaseSceneAccessSession):
    """Asynchronous opaque, non-serializable scoped scene access session."""

    @property
    def request_hook(self) -> AsyncSceneRequestHook:
        async def _hook(request: httpx.Request) -> None:
            self.apply_to_request(request)

        return _hook

    async def __aenter__(self) -> "AsyncSceneAccessSession":
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.close()

    async def close(self) -> None:
        if self._owns_http_client:
            await self._http_client.aclose()

    async def refresh(self, timeout: float | httpx.Timeout | None = None) -> None:
        if self._refresh_callback is None or self._affordance is None:
            raise self._error_cls("Scene access session cannot refresh without an acquisition affordance.")
        self._apply_refreshed_payload(await self._refresh_callback(self._affordance, timeout))

    async def fetch(self, url: str, options: SceneAccessFetchOptions | None = None) -> BinaryResponse:
        opts = options or SceneAccessFetchOptions()
        method, current_url, safe_headers, can_authorize = self._prepare_initial_request(url, opts)
        followed = FollowedAddresses(self._allow_insecure_http)
        for _ in range(max(0, opts.max_redirects) + 1):
            followed.check(current_url)
            request = self._http_client.build_request(
                method, current_url, headers=safe_headers, timeout=request_timeout(opts.timeout)
            )
            if can_authorize and self.apply_to_request(request):
                followed.remember(current_url, frozenset({self._secret_token}))
            elif not can_authorize:
                self._strip_request_credentials(request)
            try:
                response = await _send_session_request_async(
                    self._http_client, request, max_bytes=opts.max_response_bytes
                )
            except HTTP_LIBRARY_ERRORS as exc:
                raise _sanitize_transport_error(exc, self._secret_token) from None
            redirect, result = self._evaluate_hop((method, current_url), response)
            if result is not None:
                return result
            if redirect is None:
                break
            method, current_url, can_authorize = redirect
        raise self._error_cls("Scene asset request exceeded maximum redirects.")

    async def fetch_json(self, url: str, options: SceneAccessFetchOptions | None = None) -> JsonObject:
        return _parse_json_document((await self.fetch(url, options)).content, self._error_cls)

    async def fetch_nested(self, base_url: str, target_uri: str) -> BinaryResponse:
        return await self.fetch(resolve_nested_scene_url(base_url, target_uri))
