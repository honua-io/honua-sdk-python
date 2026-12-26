"""Reactive credential-refresh helpers for HTTP 401 and GeoServices 498/499 challenges."""

from __future__ import annotations

import inspect
import threading
import weakref
from collections.abc import Callable, Mapping
from functools import partial
from typing import Any

import anyio
import httpx
from anyio import to_thread

from ._http import CALL_CREDENTIALS_EXTENSION, _auth_provider_headers, _resolve_dynamic_auth_headers_async
from ._retry_core import AsyncAuthRefreshHook, AuthRefreshHook
from ._token_cache import AsyncTokenCache, TokenCache
from .auth import SENSITIVE_AUTH_HEADER_NAMES, AuthProvider

__all__ = [
    "build_auth_refresh_hook",
    "build_auth_refresh_hook_async",
    "refresh_auth_headers",
    "refresh_auth_headers_async",
]


def _replace_sensitive_auth_headers(request: httpx.Request, headers: Mapping[str, str]) -> bool:
    if not headers:
        return False
    stated = _stated_by_the_call(request)
    for name in SENSITIVE_AUTH_HEADER_NAMES.difference(stated):
        request.headers.pop(name, None)
    for name, value in headers.items():
        request.headers.setdefault(name, value)
    return True


def _stated_by_the_call(request: httpx.Request) -> tuple[str, ...]:
    return tuple(request.extensions.get(CALL_CREDENTIALS_EXTENSION, ()))


def _can_renew(request: httpx.Request, trusted_authority: tuple[str, str, int | None]) -> bool:
    """Whether *request* went to the trusted origin with a credential of the client."""
    if (request.url.scheme, request.url.host, request.url.port) != trusted_authority:
        return False
    stated = _stated_by_the_call(request)
    return not stated or any(name in request.headers for name in SENSITIVE_AUTH_HEADER_NAMES.difference(stated))


def _renewal_of(auth_provider: AuthProvider, rejected: str | None) -> Callable[[], Any] | None:
    """Return the call that renews the credentials, once for all the requests that were *rejected*."""
    replace_rejected = getattr(auth_provider, "replace_rejected", None)
    refresh = getattr(auth_provider, "refresh", None)
    has_own_refresh = isinstance(auth_provider, TokenCache | AsyncTokenCache) and (
        type(auth_provider).refresh not in (TokenCache.refresh, AsyncTokenCache.refresh)
    )
    if callable(replace_rejected) and not has_own_refresh:
        return partial(replace_rejected, rejected)
    return refresh if callable(refresh) else None


_SYNC_LOCKS_GUARD = threading.Lock()
_SYNC_FALLBACK_LOCK = threading.Lock()
_SYNC_LOCKS: weakref.WeakKeyDictionary[Any, threading.Lock] = weakref.WeakKeyDictionary()
_ASYNC_LOCKS_GUARD = threading.Lock()
_ASYNC_LOCKS: weakref.WeakKeyDictionary[Any, tuple[weakref.ReferenceType[Any] | None, anyio.Lock]] = (
    weakref.WeakKeyDictionary()
)
_ASYNC_FALLBACK_LOCKS: dict[int, tuple[weakref.ReferenceType[Any], anyio.Lock]] = {}


def _sync_lock_for(provider: AuthProvider) -> threading.Lock:
    with _SYNC_LOCKS_GUARD:
        try:
            lock = _SYNC_LOCKS.get(provider)
            if lock is None:
                lock = threading.Lock()
                _SYNC_LOCKS[provider] = lock
            return lock
        except TypeError:
            return _SYNC_FALLBACK_LOCK


def _weak_loop_ref(native: Any) -> weakref.ReferenceType[Any] | None:
    try:
        return weakref.ref(native)
    except TypeError:
        return None


def _async_fallback_lock(native: Any) -> anyio.Lock:
    loop_ref = _weak_loop_ref(native)
    if loop_ref is None:
        return anyio.Lock()
    key = id(native)
    entry = _ASYNC_FALLBACK_LOCKS.get(key)
    if entry is not None and entry[0]() is native:
        return entry[1]
    lock = anyio.Lock()
    # Prune dead loop references to keep the fallback table bounded.
    for stale_key in [k for k, (ref, _lk) in _ASYNC_FALLBACK_LOCKS.items() if ref() is None]:
        del _ASYNC_FALLBACK_LOCKS[stale_key]
    _ASYNC_FALLBACK_LOCKS[key] = (loop_ref, lock)
    return lock


def _async_lock_for(provider: AuthProvider) -> anyio.Lock:
    native = anyio.lowlevel.current_token().native_token
    with _ASYNC_LOCKS_GUARD:
        try:
            entry = _ASYNC_LOCKS.get(provider)
            if entry is not None and entry[0] is not None and entry[0]() is native:
                return entry[1]
            loop_ref = _weak_loop_ref(native)
            if loop_ref is None:
                return anyio.Lock()
            lock = anyio.Lock()
            _ASYNC_LOCKS[provider] = (loop_ref, lock)
            return lock
        except TypeError:
            return _async_fallback_lock(native)


def _invoke_provider_refresh(auth_provider: AuthProvider, rejected: str | None) -> bool:
    refresh_fn = _renewal_of(auth_provider, rejected)
    if refresh_fn is None:
        return False
    lock = _sync_lock_for(auth_provider)
    with lock:
        if rejected is not None:
            current = _auth_provider_headers(auth_provider).get("Authorization")
            if current and current != rejected:
                return True
        refresh_fn()
    return True


async def _invoke_provider_refresh_async(auth_provider: AuthProvider, rejected: str | None) -> bool:
    refresh_fn = _renewal_of(auth_provider, rejected)
    if refresh_fn is None:
        return False
    lock = _async_lock_for(auth_provider)
    async with lock:
        if rejected is not None:
            current = (await _resolve_dynamic_auth_headers_async(auth_provider)).get("Authorization")
            if current and current != rejected:
                return True
        if inspect.iscoroutinefunction(refresh_fn):
            await refresh_fn()
            return True
        result = await to_thread.run_sync(refresh_fn)
        if inspect.isawaitable(result):
            await result
    return True


def refresh_auth_headers(
    request: httpx.Request,
    *,
    trusted_authority: tuple[str, str, int | None] | None,
    auth_provider: AuthProvider | None = None,
) -> bool:
    """Force-refresh credentials on a trusted origin after an auth challenge."""
    if trusted_authority is None or auth_provider is None:
        return False
    if not _can_renew(request, trusted_authority):
        return False
    if not _invoke_provider_refresh(auth_provider, request.headers.get("Authorization")):
        return False
    return _replace_sensitive_auth_headers(request, _auth_provider_headers(auth_provider))


async def refresh_auth_headers_async(
    request: httpx.Request,
    *,
    trusted_authority: tuple[str, str, int | None] | None,
    auth_provider: AuthProvider | None = None,
) -> bool:
    """Async variant of :func:`refresh_auth_headers`."""
    if trusted_authority is None or auth_provider is None:
        return False
    if not _can_renew(request, trusted_authority):
        return False
    if not await _invoke_provider_refresh_async(auth_provider, request.headers.get("Authorization")):
        return False
    dynamic_headers = await _resolve_dynamic_auth_headers_async(auth_provider)
    return _replace_sensitive_auth_headers(request, dynamic_headers)


def build_auth_refresh_hook(
    trusted_authority: tuple[str, str, int | None] | None,
    auth_provider: AuthProvider | None,
) -> AuthRefreshHook | None:
    """Return a sync auth-refresh callback bound to *trusted_authority*, or ``None``."""
    if auth_provider is None:
        return None

    def _hook(request: httpx.Request) -> bool:
        return refresh_auth_headers(
            request,
            trusted_authority=trusted_authority,
            auth_provider=auth_provider,
        )

    return _hook


def build_auth_refresh_hook_async(
    trusted_authority: tuple[str, str, int | None] | None,
    auth_provider: AuthProvider | None,
) -> AsyncAuthRefreshHook | None:
    """Return an async auth-refresh callback bound to *trusted_authority*, or ``None``."""
    if auth_provider is None:
        return None

    async def _hook(request: httpx.Request) -> bool:
        return await refresh_auth_headers_async(
            request,
            trusted_authority=trusted_authority,
            auth_provider=auth_provider,
        )

    return _hook
