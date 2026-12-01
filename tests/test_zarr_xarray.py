"""Tests for ZarrClient/AsyncZarrClient.to_xarray and HonuaZarrStore zarr/xarray adapters."""

from __future__ import annotations

import builtins
import importlib
import types
from typing import Any

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk.protocols.zarr import HonuaZarrStore

_STORE_PREFIX = "/api/v1/datacubes/42/raw"


def _build_range_response(payload: bytes, range_header: str | None) -> httpx.Response:
    if not range_header:
        return httpx.Response(200, content=payload)
    spec = range_header.removeprefix("bytes=")
    if spec.startswith("-"):
        return httpx.Response(206, content=payload[-int(spec[1:]) :])
    start_s, end_s = spec.split("-", 1)
    start = int(start_s)
    end = len(payload) - 1 if not end_s else int(end_s)
    return httpx.Response(206, content=payload[start : end + 1])


def _make_store_transport(objects: dict[str, bytes]) -> httpx.MockTransport:
    def _handler(request: httpx.Request) -> httpx.Response:
        rel = request.url.path.removeprefix(_STORE_PREFIX).lstrip("/")
        if rel not in objects:
            return httpx.Response(404, text="not found")
        return _build_range_response(objects[rel], request.headers.get("range"))

    return httpx.MockTransport(_handler)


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


@pytest.mark.anyio
async def test_to_xarray_missing_deps_raises_actionable_error(monkeypatch: pytest.MonkeyPatch) -> None:
    transport = _make_store_transport({"zarr.json": b"{}"})
    with HonuaClient("https://demo.honua.io", transport=transport) as client:
        _block_imports(monkeypatch, {"zarr"})
        with pytest.raises(ImportError, match=r"honua-sdk\[zarr\]"):
            client.zarr().to_xarray(_STORE_PREFIX)
        with pytest.raises(ImportError, match=r"honua-sdk\[zarr\]"):
            HonuaZarrStore(client.zarr(), _STORE_PREFIX).to_zarr_store()

    async with AsyncHonuaClient("https://demo.honua.io", transport=transport) as aclient:
        with pytest.raises(ImportError, match=r"honua-sdk\[zarr\]"):
            await aclient.zarr().to_xarray(_STORE_PREFIX)


def _build_fake_zarr_xarray_modules(opened: dict[str, Any]) -> tuple[type[Any], dict[str, types.ModuleType]]:
    class _FakeZarrStoreABC:
        def __init__(self, *, read_only: bool = False) -> None:
            self._read_only = read_only

    fake_zarr = types.ModuleType("zarr")
    fake_zarr_abc = types.ModuleType("zarr.abc")
    fake_zarr_store_mod = types.ModuleType("zarr.abc.store")
    fake_zarr_store_mod.Store = _FakeZarrStoreABC  # type: ignore[attr-defined]
    fake_xarray = types.ModuleType("xarray")

    def _fake_open_zarr(store: Any, **kwargs: Any) -> dict[str, Any]:
        opened["store"] = store
        opened["kwargs"] = kwargs
        return {"ok": True}

    fake_xarray.open_zarr = _fake_open_zarr  # type: ignore[attr-defined]
    modules = {
        "zarr": fake_zarr,
        "zarr.abc": fake_zarr_abc,
        "zarr.abc.store": fake_zarr_store_mod,
        "xarray": fake_xarray,
    }
    return _FakeZarrStoreABC, modules


@pytest.mark.anyio
async def test_to_xarray_v3_adapter_wrapping_and_read_only_guards(monkeypatch: pytest.MonkeyPatch) -> None:
    transport = _make_store_transport({"zarr.json": b"{}"})
    opened: dict[str, Any] = {}
    fake_abc, mapping = _build_fake_zarr_xarray_modules(opened)
    real_import_module = importlib.import_module
    monkeypatch.setattr(
        importlib,
        "import_module",
        lambda name, package=None: mapping[name] if name in mapping else real_import_module(name, package),
    )

    with HonuaClient("https://demo.honua.io", transport=transport) as client:
        with pytest.raises(ValueError, match="consolidated metadata is required"):
            client.zarr().to_xarray(_STORE_PREFIX, consolidated=False)
        assert client.zarr().to_xarray(_STORE_PREFIX, group="sub") == {"ok": True}
        adapter = opened["store"]
        assert isinstance(adapter, fake_abc)
        assert opened["kwargs"] == {"group": "sub", "consolidated": True}
        peer = HonuaZarrStore(client.zarr(), _STORE_PREFIX)
        assert adapter == peer and adapter == peer.to_zarr_store() and hash(adapter) == hash(peer)
        assert (await adapter.get("zarr.json", _FakePrototype())).to_bytes() == b"{}"
        assert len(await adapter.get_partial_values(_FakePrototype(), [("zarr.json", None)])) == 1
        assert await adapter.exists("zarr.json") is True
        with pytest.raises(NotImplementedError):
            await adapter.set("a", b"b")
        with pytest.raises(NotImplementedError):
            await adapter.delete("a")
        for method in (adapter.list, lambda: adapter.list_prefix(""), lambda: adapter.list_dir("")):
            with pytest.raises(NotImplementedError):
                method()


def test_to_xarray_v2_store_passthrough_and_missing_xarray(monkeypatch: pytest.MonkeyPatch) -> None:
    transport = _make_store_transport({"zarr.json": b"{}"})
    fake_zarr = types.ModuleType("zarr")
    real_import_module = importlib.import_module

    def _patched_v2(name: str, package: str | None = None) -> Any:
        if name == "zarr":
            return fake_zarr
        if name in {"zarr.abc.store", "xarray"}:
            raise ImportError(f"missing {name}")
        return real_import_module(name, package)

    monkeypatch.setattr(importlib, "import_module", _patched_v2)
    with HonuaClient("https://demo.honua.io", transport=transport) as client:
        store = HonuaZarrStore(client.zarr(), _STORE_PREFIX)
        assert store.to_zarr_store() is store
        with pytest.raises(ImportError, match=r"honua-sdk\[zarr\]"):
            client.zarr().to_xarray(_STORE_PREFIX)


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
    transport = _make_store_transport(_make_memory_zarr_objects(zarr_format))
    with HonuaClient("https://demo.honua.io", transport=transport) as client:
        store = HonuaZarrStore(client.zarr(), _STORE_PREFIX)
        assert store.to_zarr_store() is store
        assert float(zarr.open_group(store=store, mode="r")["temp"][0, 0]) == pytest.approx(12.5)
        assert float(xr.open_zarr(store)["temp"].values[1, 2]) == pytest.approx(12.5)
        ds = client.zarr().to_xarray(_STORE_PREFIX)
        assert list(ds.data_vars) == ["temp"]
        assert ds["temp"].shape == (4, 4)
        assert float(ds["temp"].values[3, 3]) == pytest.approx(12.5)


@pytest.mark.anyio
async def test_real_zarr_and_xarray_async_roundtrip() -> None:
    pytest.importorskip("zarr")
    pytest.importorskip("xarray")
    transport = _make_store_transport(_make_memory_zarr_objects(3))
    async with AsyncHonuaClient("https://demo.honua.io", transport=transport) as client:
        ds = await client.zarr().to_xarray(_STORE_PREFIX)
        assert list(ds.data_vars) == ["temp"]
        assert float(ds["temp"].values[0, 0]) == pytest.approx(12.5)
