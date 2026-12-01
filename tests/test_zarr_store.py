"""Tests for HonuaZarrStore and ZarrClient/AsyncZarrClient.to_xarray."""

from __future__ import annotations

import builtins
import importlib
import json
import sys
import types
from typing import Any

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk.errors import HonuaHttpError, HonuaTransportError
from honua_sdk.protocols.zarr import (
    AsyncZarrClient,
    HonuaZarrError,
    HonuaZarrStore,
    ZarrClient,
    ZarrClientOptions,
)


def _build_range_response(payload: bytes, range_header: str | None) -> httpx.Response:
    if not range_header:
        return httpx.Response(200, content=payload)
    spec = range_header.removeprefix("bytes=")
    if spec.startswith("-"):
        suffix = int(spec[1:])
        return httpx.Response(206, content=payload[-suffix:])
    start_s, end_s = spec.split("-", 1)
    start = int(start_s)
    end = len(payload) - 1 if not end_s else int(end_s)
    return httpx.Response(206, content=payload[start : end + 1])


_STORE_PREFIX = "/api/v1/datacubes/42/raw"


def _make_store_transport(
    objects: dict[str, bytes],
    *,
    ignore_range: bool = False,
    extra_routes: dict[str, httpx.Response] | None = None,
) -> tuple[httpx.MockTransport, list[httpx.Request]]:
    seen: list[httpx.Request] = []
    routes = extra_routes or {}

    def _handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path in routes:
            return routes[request.url.path]
        rel = request.url.path.removeprefix(_STORE_PREFIX).lstrip("/")
        if rel not in objects:
            return httpx.Response(404, text="not found")
        if ignore_range:
            return httpx.Response(200, content=objects[rel])
        return _build_range_response(objects[rel], request.headers.get("range"))

    return httpx.MockTransport(_handler), seen


class _FakeBuffer:
    def __init__(self, data: bytes) -> None:
        self._data = data

    def to_bytes(self) -> bytes:
        return self._data


class _FakePrototype:
    class buffer:
        @staticmethod
        def from_bytes(data: bytes) -> _FakeBuffer:
            return _FakeBuffer(data)


class _RangeReq:
    def __init__(self, start: Any, end: Any) -> None:
        self.start = start
        self.end = end


class _OffsetReq:
    def __init__(self, offset: Any) -> None:
        self.offset = offset


class _SuffixReq:
    def __init__(self, suffix: Any) -> None:
        self.suffix = suffix


def _block_imports(monkeypatch: pytest.MonkeyPatch, blocked: set[str]) -> None:
    real_import_module = importlib.import_module
    real_import = builtins.__import__

    def _fake_import_module(name: str, package: str | None = None) -> Any:
        if name.split(".", 1)[0] in blocked:
            raise ImportError(f"blocked {name}")
        return real_import_module(name, package)

    def _fake_import(name: str, *args: Any, **kwargs: Any) -> Any:
        if name.split(".", 1)[0] in blocked:
            raise ImportError(f"blocked {name}")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(importlib, "import_module", _fake_import_module)
    monkeypatch.setattr(builtins, "__import__", _fake_import)


def test_sync_store_mapping_ranges_and_read_only_guards() -> None:
    payload = b"0123456789abcdef"
    objects = {"zarr.json": b'{"zarr_format":3}', "temp/c/0/0": payload}
    transport, seen = _make_store_transport(objects)
    with HonuaClient("https://demo.honua.io", transport=transport) as client:
        store = HonuaZarrStore(client.zarr(), "/api/v1/datacubes/42/raw/")
        assert store.store_path == "/api/v1/datacubes/42/raw"
        assert store.read_only is True
        assert store.supports_writes is False
        assert store.supports_deletes is False
        assert store.supports_listing is False
        assert list(store) == []
        assert len(store) == 0

        with store as entered:
            assert entered is store
            assert store["zarr.json"] == b'{"zarr_format":3}'
            assert "temp/c/0/0" in store
            assert "missing" not in store
            assert 123 not in store
            assert store.read_bytes("temp/c/0/0", byte_range=(2, 6)) == b"2345"
            assert store.read_bytes("temp/c/0/0", byte_range=_RangeReq(4, 10)) == b"456789"
            assert store.read_bytes("temp/c/0/0", byte_range=_OffsetReq(12)) == b"cdef"
            assert store.read_bytes("temp/c/0/0", byte_range=_SuffixReq(4)) == b"cdef"
            assert store.read_bytes("missing", byte_range=(0, 4)) is None

        assert any(r.headers.get("range") == "bytes=2-5" for r in seen)
        assert any(r.headers.get("range") == "bytes=12-" for r in seen)
        assert any(r.headers.get("range") == "bytes=-4" for r in seen)

        with pytest.raises(KeyError):
            _ = store["missing"]
        with pytest.raises(TypeError, match="read-only"):
            store["zarr.json"] = b"{}"
        with pytest.raises(TypeError, match="read-only"):
            del store["zarr.json"]

        same = HonuaZarrStore(client.zarr(), "/api/v1/datacubes/42/raw")
        other = HonuaZarrStore(client.zarr(), "/api/v1/datacubes/99/raw")
        assert store == same
        assert hash(store) == hash(same)
        assert store != other
        assert store != "not-a-store"


def test_sync_store_200_fallback_slice_and_validation_errors() -> None:
    payload = b"abcdefghij"
    transport, _ = _make_store_transport(
        {"chunk": payload},
        ignore_range=True,
        extra_routes={"/api/v1/datacubes/42/raw/boom": httpx.Response(500, text="server error")},
    )
    with HonuaClient("https://demo.honua.io", transport=transport) as client:
        store = HonuaZarrStore(client.zarr(), "/api/v1/datacubes/42/raw", max_bytes=16)
        assert store.read_bytes("chunk", byte_range=(2, 5)) == b"cde"
        assert store.read_bytes("chunk", byte_range=_OffsetReq(7)) == b"hij"
        assert store.read_bytes("chunk", byte_range=_SuffixReq(3)) == b"hij"

        with pytest.raises(HonuaHttpError) as err:
            store.read_bytes("boom")
        assert err.value.status_code == 500
        with pytest.raises(HonuaHttpError) as range_err:
            store.read_bytes("boom", byte_range=(0, 4))
        assert range_err.value.status_code == 500

        for bad_range in [(3, 3), (-1, 2), (True, 2), _OffsetReq(-1), _SuffixReq(0), "bad"]:
            with pytest.raises(ValueError):
                store.read_bytes("chunk", byte_range=bad_range)

        for bad_key in ["", "/", "../secret", "a\\b", 42]:
            with pytest.raises(HonuaZarrError) as kerr:
                store.read_bytes(bad_key)  # type: ignore[arg-type]
            assert kerr.value.code == "invalid-request"


def test_sync_store_bounds_transport_error_and_fallback_client() -> None:
    class _ChunkedStream(httpx.SyncByteStream):
        def __iter__(self):
            yield b"aaaa"
            yield b"bbbb"

    def _oversize_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/transport-err"):
            raise httpx.ConnectError("boom", request=request)
        return httpx.Response(206, stream=_ChunkedStream())

    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(_oversize_handler)) as client:
        store = HonuaZarrStore(client.zarr(), "/api/v1/datacubes/42/raw", max_bytes=6)
        with pytest.raises(HonuaZarrError) as err:
            store.read_bytes("big", byte_range=(0, 8))
        assert err.value.code == "response-too-large"
        with pytest.raises(HonuaTransportError):
            store.read_bytes("transport-err", byte_range=(0, 4))

    class _FallbackSyncClient:
        _base_url = httpx.URL("https://demo.honua.io")

        def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
            return httpx.Response(206, content=b"xyz", request=httpx.Request(method, f"https://demo.honua.io{path}"))

    zarr_client = ZarrClient(_FallbackSyncClient(), ZarrClientOptions(max_chunk_response_bytes=10))  # type: ignore[arg-type]
    fallback_store = HonuaZarrStore(zarr_client, "/api/v1/datacubes/42/raw")
    assert fallback_store.read_bytes("chunk", byte_range=(0, 3)) == b"xyz"


@pytest.mark.anyio
async def test_async_store_operations_guards_and_fallback_client() -> None:
    payload = b"0123456789"
    transport, _ = _make_store_transport(
        {"zarr.json": b"{}", "chunk": payload},
        extra_routes={"/api/v1/datacubes/42/raw/err": httpx.Response(503, text="unavailable")},
    )
    async with AsyncHonuaClient("https://demo.honua.io", transport=transport) as client:
        store = HonuaZarrStore(client.zarr(), "/api/v1/datacubes/42/raw")
        with pytest.raises(TypeError, match="ZarrClient"):
            store.read_bytes("zarr.json")

        buf = await store.get("chunk", _FakePrototype(), byte_range=(1, 4))
        assert buf.to_bytes() == b"123"
        assert await store.get("missing", _FakePrototype()) is None
        batch = await store.get_partial_values(_FakePrototype(), [("chunk", (0, 2)), ("missing", None)])
        assert [b.to_bytes() if b is not None else None for b in batch] == [b"01", None]
        assert await store.exists("zarr.json") is True
        assert await store.exists("missing") is False
        assert await store.aread_bytes("missing", byte_range=(0, 2)) is None

        with pytest.raises(HonuaHttpError) as err:
            await store.aread_bytes("err")
        assert err.value.status_code == 503
        with pytest.raises(HonuaHttpError) as range_err:
            await store.aread_bytes("err", byte_range=(0, 2))
        assert range_err.value.status_code == 503

        with pytest.raises(NotImplementedError):
            await store.set("a", b"b")
        with pytest.raises(NotImplementedError):
            await store.delete("a")
        with pytest.raises(NotImplementedError):
            store.list()
        with pytest.raises(NotImplementedError):
            store.list_prefix("a")
        with pytest.raises(NotImplementedError):
            store.list_dir("a")

    class _AsyncChunkStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"aaaa"
            yield b"bbbb"

    def _async_err_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/net"):
            raise httpx.ConnectError("down", request=request)
        return httpx.Response(206, stream=_AsyncChunkStream())

    async with AsyncHonuaClient("https://demo.honua.io", transport=httpx.MockTransport(_async_err_handler)) as client:
        store = HonuaZarrStore(client.zarr(), "/api/v1/datacubes/42/raw", max_bytes=6)
        with pytest.raises(HonuaZarrError) as oerr:
            await store.aread_bytes("big", byte_range=(0, 8))
        assert oerr.value.code == "response-too-large"
        with pytest.raises(HonuaTransportError):
            await store.aread_bytes("net", byte_range=(0, 2))

    class _FallbackAsyncClient:
        _base_url = httpx.URL("https://demo.honua.io")

        async def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
            return httpx.Response(200, content=b"abcdef", request=httpx.Request(method, f"https://demo.honua.io{path}"))

    azarr = AsyncZarrClient(_FallbackAsyncClient())  # type: ignore[arg-type]
    fstore = HonuaZarrStore(azarr, "/api/v1/datacubes/42/raw")
    assert await fstore.aread_bytes("chunk", byte_range=(1, 4)) == b"bcd"


@pytest.mark.anyio
async def test_sync_store_async_get_uses_thread_bridge() -> None:
    transport, _ = _make_store_transport({"zarr.json": b'{"zarr_format":3}'})
    with HonuaClient("https://demo.honua.io", transport=transport) as client:
        store = HonuaZarrStore(client.zarr(), "/api/v1/datacubes/42/raw")
        buf = await store.get("zarr.json", _FakePrototype())
        assert buf.to_bytes() == b'{"zarr_format":3}'
        assert await store.exists("zarr.json") is True


@pytest.mark.anyio
async def test_to_xarray_missing_deps_and_fake_adapter(monkeypatch: pytest.MonkeyPatch) -> None:
    transport, _ = _make_store_transport({"zarr.json": b"{}"})
    with HonuaClient("https://demo.honua.io", transport=transport) as client:
        _block_imports(monkeypatch, {"zarr"})
        with pytest.raises(ImportError, match=r"honua-sdk\[zarr\]"):
            client.zarr().to_xarray("/api/v1/datacubes/42/raw")
        with pytest.raises(ImportError, match=r"honua-sdk\[zarr\]"):
            HonuaZarrStore(client.zarr(), "/api/v1/datacubes/42/raw").to_zarr_store()

    async with AsyncHonuaClient("https://demo.honua.io", transport=transport) as aclient:
        with pytest.raises(ImportError, match=r"honua-sdk\[zarr\]"):
            await aclient.zarr().to_xarray("/api/v1/datacubes/42/raw")

    # Inject a fresh fake zarr.abc.store.Store class not in HonuaZarrStore.__mro__
    # so the dynamic adapter wrapper path and fake xarray.open_zarr run even without real deps.
    class _FakeZarrStoreABC:
        def __init__(self, *, read_only: bool = False) -> None:
            self._read_only = read_only

    fake_zarr = types.ModuleType("zarr")
    fake_zarr_abc = types.ModuleType("zarr.abc")
    fake_zarr_store_mod = types.ModuleType("zarr.abc.store")
    fake_zarr_store_mod.Store = _FakeZarrStoreABC  # type: ignore[attr-defined]

    opened: dict[str, Any] = {}
    fake_xarray = types.ModuleType("xarray")

    def _fake_open_zarr(store: Any, **kwargs: Any) -> dict[str, Any]:
        opened["store"] = store
        opened["kwargs"] = kwargs
        return {"ok": True}

    fake_xarray.open_zarr = _fake_open_zarr  # type: ignore[attr-defined]

    real_import_module = importlib.import_module

    def _patched_import_module(name: str, package: str | None = None) -> Any:
        mapping = {
            "zarr": fake_zarr,
            "zarr.abc": fake_zarr_abc,
            "zarr.abc.store": fake_zarr_store_mod,
            "xarray": fake_xarray,
        }
        if name in mapping:
            return mapping[name]
        return real_import_module(name, package)

    monkeypatch.setattr(importlib, "import_module", _patched_import_module)
    with HonuaClient("https://demo.honua.io", transport=transport) as client:
        res = client.zarr().to_xarray("/api/v1/datacubes/42/raw", group="sub", consolidated=True)
        assert res == {"ok": True}
        adapter = opened["store"]
        assert isinstance(adapter, _FakeZarrStoreABC)
        assert opened["kwargs"] == {"group": "sub", "consolidated": True}
        peer = HonuaZarrStore(client.zarr(), "/api/v1/datacubes/42/raw")
        assert adapter == peer
        assert adapter == peer.to_zarr_store()
        assert hash(adapter) == hash(peer)
        assert (await adapter.get("zarr.json", _FakePrototype())).to_bytes() == b"{}"
        assert len(await adapter.get_partial_values(_FakePrototype(), [("zarr.json", None)])) == 1
        assert await adapter.exists("zarr.json") is True
        with pytest.raises(NotImplementedError):
            await adapter.set("a", b"b")
        with pytest.raises(NotImplementedError):
            await adapter.delete("a")
        with pytest.raises(NotImplementedError):
            adapter.list()
        with pytest.raises(NotImplementedError):
            adapter.list_prefix("")
        with pytest.raises(NotImplementedError):
            adapter.list_dir("")

    # Also test v2-style zarr (no zarr.abc.store) returns HonuaZarrStore directly
    def _patched_v2(name: str, package: str | None = None) -> Any:
        if name == "zarr":
            return fake_zarr
        if name == "zarr.abc.store":
            raise ImportError("no v3 store")
        if name == "xarray":
            raise ImportError("no xarray")
        return real_import_module(name, package)

    monkeypatch.setattr(importlib, "import_module", _patched_v2)
    with HonuaClient("https://demo.honua.io", transport=transport) as client:
        store = HonuaZarrStore(client.zarr(), "/api/v1/datacubes/42/raw")
        assert store.to_zarr_store() is store
        with pytest.raises(ImportError, match=r"honua-sdk\[zarr\]"):
            client.zarr().to_xarray("/api/v1/datacubes/42/raw")


def _make_memory_zarr_objects(zarr_format: int) -> dict[str, bytes]:
    zarr = pytest.importorskip("zarr")
    ms = zarr.storage.MemoryStore()
    grp = zarr.open_group(store=ms, mode="w", zarr_format=zarr_format)
    if zarr_format == 3:
        arr = grp.create_array("temp", shape=(4, 4), chunks=(2, 2), dtype="float32", dimension_names=("y", "x"))
    else:
        arr = grp.create_array(
            "temp",
            shape=(4, 4),
            chunks=(2, 2),
            dtype="float32",
            attributes={"_ARRAY_DIMENSIONS": ["y", "x"]},
        )
    arr[:] = 12.5
    zarr.consolidate_metadata(ms)
    return {k: v.to_bytes() for k, v in ms._store_dict.items()}


@pytest.mark.parametrize("zarr_format", [2, 3])
def test_real_zarr_and_xarray_sync_roundtrip(zarr_format: int) -> None:
    zarr = pytest.importorskip("zarr")
    xr = pytest.importorskip("xarray")
    objects = _make_memory_zarr_objects(zarr_format)
    transport, _ = _make_store_transport(objects)
    with HonuaClient("https://demo.honua.io", transport=transport) as client:
        store = HonuaZarrStore(client.zarr(), "/api/v1/datacubes/42/raw")
        assert store.to_zarr_store() is store
        grp = zarr.open_group(store=store, mode="r")
        assert float(grp["temp"][0, 0]) == pytest.approx(12.5)
        ds_direct = xr.open_zarr(store)
        assert float(ds_direct["temp"].values[1, 2]) == pytest.approx(12.5)
        ds = client.zarr().to_xarray("/api/v1/datacubes/42/raw")
        assert list(ds.data_vars) == ["temp"]
        assert ds["temp"].shape == (4, 4)
        assert float(ds["temp"].values[3, 3]) == pytest.approx(12.5)


@pytest.mark.anyio
async def test_real_zarr_and_xarray_async_roundtrip() -> None:
    pytest.importorskip("zarr")
    pytest.importorskip("xarray")
    objects = _make_memory_zarr_objects(3)
    transport, _ = _make_store_transport(objects)
    async with AsyncHonuaClient("https://demo.honua.io", transport=transport) as client:
        ds = await client.zarr().to_xarray("/api/v1/datacubes/42/raw")
        assert list(ds.data_vars) == ["temp"]
        assert float(ds["temp"].values[0, 0]) == pytest.approx(12.5)
