"""Read-only Zarr store / mapping backed by Honua ZarrClient bounded fetches."""

from __future__ import annotations

import asyncio
import importlib
import inspect
from collections.abc import AsyncIterator, Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Any

import httpx
from anyio import to_thread

from honua_sdk._http import _to_http_error, _to_transport_error
from honua_sdk._stream_bounds import _read_error_body, _read_error_body_async
from honua_sdk.errors import HonuaHttpError

from ._zarr_codec import (
    HTTP_NOT_FOUND,
    HTTP_OK,
    _reject_unsafe_path,
    build_array_subpath,
    enforce_byte_limit,
    require_positive_int,
    require_text,
)
from ._zarr_models import HonuaZarrError

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .zarr import AsyncZarrClient, ZarrClient

    class _StoreBase:
        _read_only: bool
        _is_open: bool

    _STORE_BASE_INIT: Any = None
else:
    try:
        from zarr.abc.store import Store as _StoreBase

        _STORE_BASE_INIT = _StoreBase.__init__
    except ImportError:  # pragma: no cover - exercised when zarr extra is absent
        _StoreBase = object
        _STORE_BASE_INIT = None

__all__ = ["HonuaZarrStore", "open_zarr_dataset", "open_zarr_dataset_async"]

_HTTP_SUCCESS_MIN = 200
_HTTP_SUCCESS_MAX = 300
_RANGE_TUPLE_LEN = 2
_METADATA_LEAVES = frozenset({"zarr.json", ".zarray", ".zgroup", ".zattrs", ".zmetadata"})
_ZARR_EXTRA_HINT = (
    "xarray and zarr are required for Zarr-to-xarray loading. "
    "Install them with:  pip install honua-sdk[zarr]"
)


@dataclass(frozen=True, slots=True)
class _FetchRequest:
    accept: str
    limit: int
    range_header: str | None
    fallback_slice: Callable[[bytes], bytes] | None


def _require_non_bool_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"Byte range {name} must be an integer.")
    return value


def _range_spec_bounds(start: Any, end: Any) -> tuple[str, Callable[[bytes], bytes]]:
    lo = _require_non_bool_int(start, "start")
    hi = _require_non_bool_int(end, "end")
    if lo < 0 or hi <= lo:
        raise ValueError(f"Invalid byte range ({lo}, {hi}); expected 0 <= start < end.")
    return f"bytes={lo}-{hi - 1}", lambda data: data[lo:hi]


def _parse_byte_range(byte_range: Any) -> tuple[str | None, Callable[[bytes], bytes] | None]:
    if byte_range is None:
        return None, None
    if isinstance(byte_range, tuple) and len(byte_range) == _RANGE_TUPLE_LEN:
        return _range_spec_bounds(byte_range[0], byte_range[1])
    if hasattr(byte_range, "start") and hasattr(byte_range, "end"):
        return _range_spec_bounds(byte_range.start, byte_range.end)
    if hasattr(byte_range, "offset"):
        offset = _require_non_bool_int(byte_range.offset, "offset")
        if offset < 0:
            raise ValueError(f"Invalid offset byte range: {offset}.")
        return f"bytes={offset}-", lambda data: data[offset:]
    if hasattr(byte_range, "suffix"):
        suffix = _require_non_bool_int(byte_range.suffix, "suffix")
        if suffix <= 0:
            raise ValueError(f"Invalid suffix byte range: {suffix}.")
        return f"bytes=-{suffix}", lambda data: data[-suffix:]
    raise ValueError(f"Unsupported byte range specification: {byte_range!r}.")


def _resolve_key_path(store_path: str, key: str) -> str:
    if not isinstance(key, str):
        raise HonuaZarrError("invalid-request", "Zarr store key must be a string.")
    normalized = key.lstrip("/")
    if not normalized:
        raise HonuaZarrError("invalid-request", "Zarr store key must be non-empty.")
    _reject_unsafe_path(normalized, "key")
    head, sep, leaf = normalized.rpartition("/")
    return build_array_subpath(store_path, head if sep else "", leaf)


def _make_fetch_request(client: Any, key: str, spec: tuple[int | None, Any]) -> _FetchRequest:
    max_bytes, byte_range = spec
    is_meta = key.rsplit("/", 1)[-1] in _METADATA_LEAVES
    accept = "application/json" if is_meta else "application/octet-stream"
    opts = client.options
    default_limit = opts.max_metadata_response_bytes if is_meta else opts.max_chunk_response_bytes
    range_header, fallback_slice = _parse_byte_range(byte_range)
    return _FetchRequest(
        accept=accept,
        limit=default_limit if max_bytes is None else max_bytes,
        range_header=range_header,
        fallback_slice=fallback_slice,
    )


def _range_kwargs(client: Any, path: str, fetch: _FetchRequest) -> tuple[Any, dict[str, Any]]:
    zarr_mod = importlib.import_module("honua_sdk.protocols.zarr")
    kwargs: dict[str, Any] = zarr_mod._zarr_stream_kwargs(client.client, path, fetch.accept)
    kwargs["headers"] = {"Accept": fetch.accept, "Range": fetch.range_header}
    return zarr_mod, kwargs


def _stream_range_sync(client: Any, path: str, fetch: _FetchRequest) -> tuple[int, bytes]:
    http_client = getattr(client.client, "_client", None)
    if not isinstance(http_client, httpx.Client):
        resp = client.client._request("GET", path, headers={"Accept": fetch.accept, "Range": fetch.range_header})
        return resp.status_code, enforce_byte_limit(resp.content, resp.headers.get("content-length"), fetch.limit)
    zarr_mod, kwargs = _range_kwargs(client, path, fetch)
    try:
        with http_client.stream(**kwargs) as resp:
            if not (_HTTP_SUCCESS_MIN <= resp.status_code < _HTTP_SUCCESS_MAX):
                _read_error_body(resp)
                raise _to_http_error(resp)
            status, _, _ = zarr_mod._stream_meta(resp, fetch.limit)
            buf = bytearray()
            for chunk in resp.iter_bytes():
                zarr_mod._append_bounded_zarr(buf, chunk, fetch.limit)
            return status, bytes(buf)
    except httpx.HTTPError as exc:
        raise _to_transport_error(exc) from exc


async def _stream_range_async(client: Any, path: str, fetch: _FetchRequest) -> tuple[int, bytes]:
    http_client = getattr(client.client, "_client", None)
    if not isinstance(http_client, httpx.AsyncClient):
        resp = await client.client._request("GET", path, headers={"Accept": fetch.accept, "Range": fetch.range_header})
        return resp.status_code, enforce_byte_limit(resp.content, resp.headers.get("content-length"), fetch.limit)
    zarr_mod, kwargs = _range_kwargs(client, path, fetch)
    try:
        async with http_client.stream(**kwargs) as resp:
            if not (_HTTP_SUCCESS_MIN <= resp.status_code < _HTTP_SUCCESS_MAX):
                await _read_error_body_async(resp)
                raise _to_http_error(resp)
            status, _, _ = zarr_mod._stream_meta(resp, fetch.limit)
            buf = bytearray()
            async for chunk in resp.aiter_bytes():
                zarr_mod._append_bounded_zarr(buf, chunk, fetch.limit)
            return status, bytes(buf)
    except httpx.HTTPError as exc:
        raise _to_transport_error(exc) from exc


def _fetch_sync(client: Any, path: str, fetch: _FetchRequest) -> bytes | None:
    try:
        if fetch.range_header is None:
            _, _, body, _ = client._stream_get(path, fetch.accept, fetch.limit)
            return bytes(body)
        status, body = _stream_range_sync(client, path, fetch)
    except HonuaHttpError as exc:
        if exc.status_code == HTTP_NOT_FOUND:
            return None
        raise
    return fetch.fallback_slice(body) if status == HTTP_OK and fetch.fallback_slice is not None else body


async def _fetch_async(client: Any, path: str, fetch: _FetchRequest) -> bytes | None:
    try:
        if fetch.range_header is None:
            _, _, body, _ = await client._stream_get(path, fetch.accept, fetch.limit)
            return bytes(body)
        status, body = await _stream_range_async(client, path, fetch)
    except HonuaHttpError as exc:
        if exc.status_code == HTTP_NOT_FOUND:
            return None
        raise
    return fetch.fallback_slice(body) if status == HTTP_OK and fetch.fallback_slice is not None else body


def _require_optional_module(module_name: str) -> Any:
    try:
        return importlib.import_module(module_name)
    except ImportError as exc:
        raise ImportError(_ZARR_EXTRA_HINT) from exc


def _resolve_zarr_store_abc() -> type[Any] | None:
    try:
        store_mod = importlib.import_module("zarr.abc.store")
    except ImportError:
        return None
    store_cls = getattr(store_mod, "Store", None)
    return store_cls if isinstance(store_cls, type) else None


def _adapter_eq(self: Any, value: object) -> bool:
    return bool(self._inner == getattr(value, "_inner", value))


def _wrap_zarr_v3_store(store: HonuaZarrStore, store_abc: type[Any]) -> Any:
    def _init(self: Any, inner: HonuaZarrStore) -> None:
        store_abc.__init__(self, read_only=True)
        self._inner = inner

    attrs: dict[str, Any] = {
        "supports_writes": False,
        "supports_deletes": False,
        "supports_listing": False,
        "__init__": _init,
        "__eq__": _adapter_eq,
        "__hash__": lambda self: hash(self._inner),
        "get": lambda self, key, prototype, byte_range=None: self._inner.get(key, prototype, byte_range),
        "get_partial_values": lambda self, prototype, key_ranges: self._inner.get_partial_values(prototype, key_ranges),
        "exists": lambda self, key: self._inner.exists(key),
        "set": lambda self, key, value: self._inner.set(key, value),
        "delete": lambda self, key: self._inner.delete(key),
        "list": lambda self: self._inner.list(),
        "list_prefix": lambda self, prefix: self._inner.list_prefix(prefix),
        "list_dir": lambda self, prefix: self._inner.list_dir(prefix),
    }
    return type("_HonuaZarrV3StoreAdapter", (store_abc,), attrs)(store)


class HonuaZarrStore(_StoreBase):
    """Read-only Zarr store and mapping layered over Honua ZarrClient bounded fetches."""

    supports_writes = False
    supports_deletes = False
    supports_listing = False

    def __init__(self, client: ZarrClient | AsyncZarrClient, store_path: str, *, max_bytes: int | None = None) -> None:
        if _STORE_BASE_INIT is not None:
            _STORE_BASE_INIT(self, read_only=True)
        else:  # pragma: no cover - exercised when zarr extra is absent
            self._read_only = True
            self._is_open = False
        validated_root = require_text(store_path, "store_path").rstrip("/")
        build_array_subpath(validated_root, "", "zarr.json")
        self._client = client
        self._store_path = validated_root
        self._is_async = inspect.iscoroutinefunction(getattr(client, "_stream_get", None))
        self._max_bytes = None if max_bytes is None else require_positive_int(max_bytes, "max_bytes")

    @property
    def store_path(self) -> str:
        return self._store_path

    @property
    def read_only(self) -> bool:
        return True

    def close(self) -> None:
        self._is_open = False

    def __enter__(self) -> HonuaZarrStore:
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()

    def __eq__(self, value: object) -> bool:
        return (
            isinstance(value, HonuaZarrStore)
            and self._client.client is value._client.client
            and self._client.options == value._client.options
            and self._store_path == value._store_path
            and self._max_bytes == value._max_bytes
        )

    def __hash__(self) -> int:
        return hash((id(self._client.client), self._client.options, self._store_path, self._max_bytes))

    def read_bytes(self, key: str, byte_range: Any = None) -> bytes | None:
        """Fetch raw bytes (or a bounded byte range) for ``key`` synchronously."""
        if self._is_async:
            raise TypeError(
                "Synchronous mapping access requires a ZarrClient; "
                "use async Store methods or AsyncZarrClient.to_xarray()."
            )
        path = _resolve_key_path(self._store_path, key)
        return _fetch_sync(self._client, path, _make_fetch_request(self._client, key, (self._max_bytes, byte_range)))

    async def aread_bytes(self, key: str, byte_range: Any = None) -> bytes | None:
        """Fetch raw bytes (or a bounded byte range) for ``key`` asynchronously."""
        path = _resolve_key_path(self._store_path, key)
        fetch = _make_fetch_request(self._client, key, (self._max_bytes, byte_range))
        if self._is_async:
            return await _fetch_async(self._client, path, fetch)
        return await asyncio.to_thread(_fetch_sync, self._client, path, fetch)

    def __getitem__(self, key: str) -> bytes:
        data = self.read_bytes(key)
        if data is None:
            raise KeyError(key)
        return data

    def __contains__(self, key: object) -> bool:
        return isinstance(key, str) and self.read_bytes(key) is not None

    def __iter__(self) -> Iterator[str]:
        return iter(())

    def __len__(self) -> int:
        return 0

    def __setitem__(self, key: str, value: bytes) -> None:
        raise TypeError("HonuaZarrStore is read-only.")

    def __delitem__(self, key: str) -> None:
        raise TypeError("HonuaZarrStore is read-only.")

    async def get(self, key: str, prototype: Any, byte_range: Any = None) -> Any:
        """Read ``key`` into a Zarr ``Buffer`` via ``prototype``."""
        raw = await self.aread_bytes(key, byte_range=byte_range)
        return None if raw is None else prototype.buffer.from_bytes(raw)

    async def get_partial_values(self, prototype: Any, key_ranges: Iterable[tuple[str, Any]]) -> list[Any]:
        """Read a batch of ``(key, byte_range)`` pairs into Zarr buffers."""
        return [await self.get(key, prototype, byte_range=byte_range) for key, byte_range in key_ranges]

    async def exists(self, key: str) -> bool:
        """Return ``True`` when ``key`` exists in the store."""
        return (await self.aread_bytes(key)) is not None

    async def set(self, key: str, value: Any) -> None:
        raise NotImplementedError("HonuaZarrStore is read-only.")

    async def delete(self, key: str) -> None:
        raise NotImplementedError("HonuaZarrStore is read-only.")

    def list(self) -> AsyncIterator[str]:
        raise NotImplementedError("HonuaZarrStore does not support listing.")

    def list_prefix(self, prefix: str) -> AsyncIterator[str]:
        raise NotImplementedError("HonuaZarrStore does not support listing.")

    def list_dir(self, prefix: str) -> AsyncIterator[str]:
        raise NotImplementedError("HonuaZarrStore does not support listing.")

    def to_zarr_store(self) -> Any:
        """Return a ``zarr``-compatible store object, verifying ``zarr`` is installed."""
        _require_optional_module("zarr")
        store_abc = _resolve_zarr_store_abc()
        if store_abc is None or isinstance(self, store_abc):
            return self
        return _wrap_zarr_v3_store(self, store_abc)


def open_zarr_dataset(
    store: HonuaZarrStore,
    *,
    group: str | None = None,
    open_kwargs: Mapping[str, Any] | None = None,
) -> Any:
    """Open a consolidated ``HonuaZarrStore`` as an ``xarray.Dataset``."""
    kwargs = dict(open_kwargs or {})
    if kwargs.get("consolidated") is False:
        raise ValueError("HonuaZarrStore does not support listing; consolidated metadata is required.")
    kwargs.setdefault("consolidated", True)
    zarr_store = store.to_zarr_store()
    xarray = _require_optional_module("xarray")
    if group is not None:
        kwargs["group"] = group
    return xarray.open_zarr(zarr_store, **kwargs)


async def open_zarr_dataset_async(
    store: HonuaZarrStore,
    *,
    group: str | None = None,
    open_kwargs: Mapping[str, Any] | None = None,
) -> Any:
    """Open ``store`` as an ``xarray.Dataset`` without blocking the active event loop."""
    return await to_thread.run_sync(partial(open_zarr_dataset, store, group=group, open_kwargs=open_kwargs))
