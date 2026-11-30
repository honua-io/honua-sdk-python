"""Tests for data-plane ZarrClient / AsyncZarrClient tiles, metadata, and bounded chunks."""

from __future__ import annotations

import dataclasses
import gzip
import struct
import sys
import types
import zlib
from typing import Any, Literal

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk.errors import HonuaHttpError
from honua_sdk.protocols import (
    AsyncZarrClient,
    HonuaZarrError,
    ZarrArrayMetadata,
    ZarrChunkData,
    ZarrChunkRequest,
    ZarrClient,
    ZarrClientOptions,
    ZarrReadinessOptions,
    ZarrStoreRegistration,
    ZarrTileRequest,
    ZarrVariableMetadata,
    decode_zarr_chunk_numpy,
)
from honua_sdk.protocols._zarr_codec import (
    build_array_subpath,
    build_chunk_key,
    decompress_chunk_bytes,
    enforce_byte_limit,
    normalize_client_options,
    parse_array_metadata,
    parse_json_bytes,
    require_non_negative_int,
    require_text,
)
from honua_sdk.protocols._zarr_models import assess_registration

_V3_META = {
    "zarr_format": 3, "node_type": "array", "shape": [4, 4], "data_type": "float32",
    "chunk_grid": {"name": "regular", "configuration": {"chunk_shape": [2, 2]}},
    "chunk_key_encoding": {"name": "default", "configuration": {"separator": "/"}},
    "codecs": [{"name": "bytes"}, {"name": "gzip"}], "fill_value": 0.0, "dimension_names": ["y", "x"],
}
_V2_META = {
    "zarr_format": 2, "shape": [4, 4], "chunks": [2, 2], "dtype": "<f4",
    "compressor": {"id": "zlib", "level": 1}, "fill_value": 0.0, "order": "C",
}
_RAW_FLOATS = struct.pack("<4f", 1.0, 2.0, 3.0, 4.0)


def _scanned_registration(zarr_format: Literal[2, 3] = 3, srid: int = 4326) -> ZarrStoreRegistration:
    dtype = "float32" if zarr_format == 3 else "<f4"
    comp = "gzip" if zarr_format == 3 else "zlib"
    var = ZarrVariableMetadata("temp", (10, 256, 256), (1, 64, 64), dtype, comp, ("time", "lat", "lon"))
    return ZarrStoreRegistration(
        id=7, layer_id=42, name="sst", description="Sea surface temperature", provider="AwsS3",
        bucket="honua-datacubes", root_path="sst/v3.zarr", zarr_format=zarr_format, srid=srid,
        variable_count=1, primary_variable="temp", variables=(var,),
        metadata_scanned_at="2026-10-25T00:00:00Z", created_at="2026-10-25T00:00:00Z",
    )


def _pending_registration() -> ZarrStoreRegistration:
    return ZarrStoreRegistration(
        id=7, layer_id=42, name="sst", description="Sea surface temperature", provider="AwsS3",
        bucket="honua-datacubes", root_path="sst/v3.zarr", zarr_format=None, srid=None,
        variable_count=None, primary_variable=None, variables=None,
        metadata_scanned_at=None, created_at="2026-10-25T00:00:00Z",
    )


def _zarr_handler(request: httpx.Request) -> httpx.Response:
    routes: dict[tuple[str, str], httpx.Response] = {
        ("GET", "/api/v1/datacubes/42/tiles/WorldCRS84Quad/2/1/1"): httpx.Response(
            200, content=b"\x89PNG\r\n\x1a\npng", headers={"Content-Type": "image/png"}
        ),
        ("GET", "/api/v1/datacubes/42/tiles/WorldCRS84Quad/2/9/9"): httpx.Response(204),
        ("GET", "/api/v1/datacubes/42/tiles/WorldCRS84Quad/2/8/8"): httpx.Response(
            200, content=b"bad", headers={"Content-Type": "text/plain"}
        ),
        ("GET", "/api/v1/datacubes/42/tiles/WorldCRS84Quad/2/7/7"): httpx.Response(
            202, content=b"", headers={"Content-Type": "image/png"}
        ),
        ("GET", "/api/v1/datacubes/42/raw/temp/zarr.json"): httpx.Response(200, json=_V3_META),
        ("GET", "/api/v1/datacubes/42/raw/temp/c/0/0"): httpx.Response(200, content=gzip.compress(_RAW_FLOATS)),
        ("GET", "/api/v1/datacubes/42/raw/temp/c/1/1"): httpx.Response(200, content=gzip.compress(b"x" * 200)),
        ("GET", "/api/v1/datacubes/42/v2/temp/.zarray"): httpx.Response(200, json=_V2_META),
        ("GET", "/api/v1/datacubes/42/v2/temp/0.0"): httpx.Response(200, content=zlib.compress(_RAW_FLOATS)),
    }
    return routes.get((request.method, request.url.path), httpx.Response(404, json={"detail": "Not found"}))


def test_zarr_client_is_strictly_data_plane() -> None:
    admin_methods = ("register_store", "list_stores", "get_store", "refresh_store", "unregister_store")
    for name in admin_methods:
        assert not hasattr(ZarrClient, name)
        assert not hasattr(AsyncZarrClient, name)
    assert not hasattr(ZarrClientOptions(), "admin_base_path")


def test_sync_zarr_tiles_readiness_and_v2_v3_chunks() -> None:
    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(_zarr_handler)) as client:
        zarr = client.zarr()
        assert isinstance(zarr, ZarrClient)
        readiness = ZarrReadinessOptions((-180.0, -90.0, 180.0, 90.0), 4326)
        assert zarr.assess(_scanned_registration(), readiness).server_tile_handoff == "ready"
        zarr.assert_tile_ready(_scanned_registration(), readiness)

        tile_req = ZarrTileRequest(42, "WorldCRS84Quad", 2, 1, 1, "temp", "2026-10-25T00:00:00Z", 0)
        assert zarr.tile_url(tile_req).endswith(
            "/api/v1/datacubes/42/tiles/WorldCRS84Quad/2/1/1?variable=temp&datetime=2026-10-25T00%3A00%3A00Z&elevation=0"
        )
        tile = zarr.tile(tile_req)
        assert tile.status_code == 200 and tile.content_type == "image/png"
        empty = zarr.tile(ZarrTileRequest(42, "WorldCRS84Quad", 2, 9, 9))
        assert empty.status_code == 204 and empty.content == b"" and empty.content_type is None

        v3_meta = zarr.read_array_metadata("/api/v1/datacubes/42/raw", array_path="temp")
        assert v3_meta.zarr_format == 3 and v3_meta.chunks == (2, 2) and v3_meta.compressor == "gzip"
        chunk_v3 = zarr.read_chunk("/api/v1/datacubes/42/raw", ZarrChunkRequest((0, 0), "temp", v3_meta))
        assert struct.unpack("<4f", chunk_v3.content) == (1.0, 2.0, 3.0, 4.0)

        v2_meta = zarr.read_array_metadata("/api/v1/datacubes/42/v2", array_path="temp")
        assert v2_meta.zarr_format == 2 and v2_meta.compressor == "zlib"
        chunk_v2 = zarr.read_chunk("/api/v1/datacubes/42/v2", ZarrChunkRequest((0, 0), "temp", v2_meta))
        assert struct.unpack("<4f", chunk_v2.content) == (1.0, 2.0, 3.0, 4.0)


@pytest.mark.anyio
async def test_async_zarr_tiles_readiness_and_chunks() -> None:
    async with AsyncHonuaClient("https://demo.honua.io", transport=httpx.MockTransport(_zarr_handler)) as client:
        zarr = client.zarr()
        assert isinstance(zarr, AsyncZarrClient)
        zarr.assert_tile_ready(_scanned_registration(), ZarrReadinessOptions((-180.0, -90.0, 180.0, 90.0), 4326))
        assert "/api/v1/datacubes/42/tiles/" in zarr.tile_url(ZarrTileRequest(42, "WorldCRS84Quad", 2, 1, 1))
        assert (await zarr.tile(ZarrTileRequest(42, "WorldCRS84Quad", 2, 1, 1))).status_code == 200
        v2_meta = await zarr.read_array_metadata("/api/v1/datacubes/42/v2", "temp", zarr_format=2)
        chunk = await zarr.read_chunk("/api/v1/datacubes/42/v2", ZarrChunkRequest((0, 0), "temp", v2_meta))
        assert struct.unpack("<4f", chunk.content) == (1.0, 2.0, 3.0, 4.0)


def test_zarr_validation_and_tile_error_guards() -> None:
    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(_zarr_handler)) as client:
        with pytest.raises(HonuaZarrError, match="relative /api/v1/"):
            ZarrClient(client, ZarrClientOptions(datacube_base_path="/bad/path"))
        with pytest.raises(HonuaZarrError, match="disallowed path"):
            ZarrClient(client, ZarrClientOptions(datacube_base_path="/api/v1/bad?x=1"))
        with pytest.raises(HonuaZarrError) as exc_info:
            ZarrClient(client, ZarrClientOptions(max_tile_response_bytes=4)).tile(
                ZarrTileRequest(42, "WorldCRS84Quad", 2, 1, 1)
            )
        assert exc_info.value.code == "response-too-large"

        zarr = client.zarr()
        with pytest.raises(HonuaZarrError, match="image/png"):
            zarr.tile(ZarrTileRequest(42, "WorldCRS84Quad", 2, 8, 8))
        with pytest.raises(HonuaZarrError, match="unexpected status"):
            zarr.tile(ZarrTileRequest(42, "WorldCRS84Quad", 2, 7, 7))
        with pytest.raises(HonuaHttpError):
            zarr.read_array_metadata("/api/v1/datacubes/42/missing", zarr_format=3)
        with pytest.raises(HonuaZarrError, match="positive integer"):
            zarr.tile(ZarrTileRequest(42, "WorldCRS84Quad", 2, 1, 1, max_response_bytes=0))
        with pytest.raises(HonuaZarrError, match="positive integer"):
            zarr.read_chunk("/api/v1/datacubes/42/raw", ZarrChunkRequest((0, 0), "temp", max_response_bytes=0))

        tight = ZarrClient(client, ZarrClientOptions(max_chunk_response_bytes=50))
        v3_meta = parse_array_metadata(_V3_META)
        with pytest.raises(HonuaZarrError) as decomp_err:
            tight.read_chunk("/api/v1/datacubes/42/raw", ZarrChunkRequest((1, 1), "temp", v3_meta))
        assert decomp_err.value.code == "response-too-large"


def test_zarr_streaming_aborts_before_buffering_oversized_tile_or_chunk() -> None:
    consumed = {"chunks": 0}

    class _SyncOversizedStream(httpx.SyncByteStream):
        def __iter__(self) -> Any:
            consumed["chunks"] += 1
            yield b"a" * 32
            consumed["chunks"] += 1
            yield b"b" * 32

    def _handler(request: httpx.Request) -> httpx.Response:
        if "declared" in request.url.path:
            return httpx.Response(
                200, stream=_SyncOversizedStream(), headers={"Content-Type": "image/png", "Content-Length": "999"}
            )
        return httpx.Response(200, stream=_SyncOversizedStream(), headers={"Content-Type": "image/png"})

    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(_handler)) as client:
        zarr = client.zarr()
        with pytest.raises(HonuaZarrError) as err:
            zarr.read_chunk("/api/v1/datacubes/declared", ZarrChunkRequest((0,), max_response_bytes=16))
        assert err.value.code == "response-too-large" and consumed["chunks"] == 0
        with pytest.raises(HonuaZarrError) as err:
            zarr.tile(ZarrTileRequest(42, "WorldCRS84Quad", 2, 1, 1, max_response_bytes=16))
        assert err.value.code == "response-too-large" and consumed["chunks"] == 1


@pytest.mark.anyio
async def test_async_zarr_streaming_aborts_before_buffering_oversized_body() -> None:
    consumed = {"chunks": 0}

    class _AsyncOversizedStream(httpx.AsyncByteStream):
        async def __aiter__(self) -> Any:
            consumed["chunks"] += 1
            yield b"a" * 32
            consumed["chunks"] += 1
            yield b"b" * 32

    def _handler(request: httpx.Request) -> httpx.Response:
        if "missing" in request.url.path:
            return httpx.Response(404, json={"detail": "missing"})
        return httpx.Response(200, stream=_AsyncOversizedStream(), headers={"Content-Type": "application/octet-stream"})

    async with AsyncHonuaClient("https://demo.honua.io", transport=httpx.MockTransport(_handler)) as client:
        zarr = client.zarr()
        with pytest.raises(HonuaZarrError) as err:
            await zarr.read_chunk("/api/v1/datacubes/42/raw", ZarrChunkRequest((0,), max_response_bytes=16))
        assert err.value.code == "response-too-large" and consumed["chunks"] == 1
        with pytest.raises(HonuaHttpError):
            await zarr.read_chunk("/api/v1/datacubes/missing", ZarrChunkRequest((0,)))


def test_zarr_readiness_failures() -> None:
    pending = _pending_registration()
    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(_zarr_handler)) as client:
        with pytest.raises(HonuaZarrError) as pending_err:
            client.zarr().assert_tile_ready(pending, ZarrReadinessOptions((-10, -10, 10, 10), 4326))
        assert pending_err.value.code == "metadata-pending"

    reg = _scanned_registration(zarr_format=2, srid=4326)
    bad_assess = assess_registration(reg, ZarrReadinessOptions((10, 10, 5, 5), 3857, variable="missing"))
    assert {"spatial-reference-mismatch", "missing-spatial-extent", "no-tileable-variable"} <= {
        f.code for f in bad_assess.failures
    }

    bad_var = ZarrVariableMetadata("bad", (0, 2), (2,), ">f4", "blosc", ("z",))
    broken = dataclasses.replace(reg, variables=(bad_var,), primary_variable="bad")
    var_codes = {f.code for f in assess_registration(broken, ZarrReadinessOptions((-10, -10, 10, 10), 4326)).failures}
    assert var_codes == {"no-tileable-variable", "unsupported-codec", "unsupported-dtype", "ambiguous-dimensions"}
    no_srid = dataclasses.replace(reg, srid=None)
    assert assess_registration(no_srid, ZarrReadinessOptions((-10, -10, 10, 10), 4326)).failures[0].code == (
        "missing-spatial-reference"
    )


def test_zarr_numpy_decode_optional_dependency(monkeypatch: pytest.MonkeyPatch) -> None:
    chunk = ZarrChunkData(content=_RAW_FLOATS, coords=(0, 0), shape=(2, 2), dtype="<f4")
    monkeypatch.setitem(sys.modules, "numpy", None)
    with pytest.raises(ImportError, match="optional 'numpy' dependency"):
        chunk.to_numpy()

    class _FakeArray:
        def __init__(self, values: tuple[Any, ...], dtype: str) -> None:
            self.values, self.dtype, self.size, self.shape, self.order = values, dtype, len(values), (len(values),), "C"

        def reshape(self, shape: tuple[int, ...], order: str = "C") -> _FakeArray:
            self.shape, self.order = shape, order
            return self

    def _fake_frombuffer(buf: bytes, dtype: str) -> _FakeArray:
        fmt = ">4i" if dtype == ">i4" else "<4f"
        return _FakeArray(struct.unpack(fmt, buf), dtype)

    fake_np = types.ModuleType("numpy")
    fake_np.dtype = str  # type: ignore[attr-defined]
    fake_np.frombuffer = _fake_frombuffer  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "numpy", fake_np)

    decoded = chunk.to_numpy()
    assert decoded.shape == (2, 2) and decoded.dtype == "<f4" and decoded.values == (1.0, 2.0, 3.0, 4.0)
    big_chunk = ZarrChunkData(
        content=struct.pack(">4i", 10, 20, 30, 40), coords=(0, 0), shape=(2, 2), dtype="int32", byte_order="big"
    )
    big_decoded = big_chunk.to_numpy()
    assert big_decoded.dtype == ">i4" and big_decoded.values == (10, 20, 30, 40)
    assert decode_zarr_chunk_numpy(ZarrChunkData(content=_RAW_FLOATS, coords=(0,), dtype="<f4")).shape == (4,)
    with pytest.raises(HonuaZarrError, match="dtype"):
        decode_zarr_chunk_numpy(ZarrChunkData(content=_RAW_FLOATS, coords=(0,)))
    with pytest.raises(HonuaZarrError, match="does not match shape"):
        decode_zarr_chunk_numpy(ZarrChunkData(content=_RAW_FLOATS, coords=(0,), shape=(3, 3), dtype="<f4"))


def test_zarr_codec_limits_and_paths() -> None:
    with pytest.raises(HonuaZarrError, match="invalid JSON"):
        parse_json_bytes(b"{bad", 100)
    with pytest.raises(HonuaZarrError, match="non-integer"):
        enforce_byte_limit(b"ok", "abc", 100)
    with pytest.raises(HonuaZarrError, match="negative"):
        enforce_byte_limit(b"ok", "-1", 100)
    with pytest.raises(HonuaZarrError, match="exceeded"):
        enforce_byte_limit(b"ok", "500", 100)
    with pytest.raises(HonuaZarrError, match="traversal"):
        build_array_subpath("/api/v1/datacubes/1", "../bad", "zarr.json")
    with pytest.raises(HonuaZarrError, match="traversal"):
        build_array_subpath("/api/v1/../secret", "", "zarr.json")
    with pytest.raises(HonuaZarrError, match="disallowed"):
        build_array_subpath("/api/v1/datacubes/1?foo=bar", "", "zarr.json")
    with pytest.raises(HonuaZarrError, match="disallowed"):
        build_array_subpath("/api/v1/datacubes/1", "temp#frag", "zarr.json")
    with pytest.raises(HonuaZarrError, match="embed credentials"):
        build_array_subpath("https://user:secret@demo.honua.io/zarr", "", "zarr.json")
    with pytest.raises(HonuaZarrError, match="query or fragment"):
        build_array_subpath("https://demo.honua.io/zarr?sig=1", "", "zarr.json")
    with pytest.raises(HonuaZarrError, match="coords"):
        build_chunk_key(ZarrChunkRequest((-1, 0)))
    with pytest.raises(HonuaZarrError, match="positive integer"):
        normalize_client_options(ZarrClientOptions(max_tile_response_bytes=0))
    with pytest.raises(HonuaZarrError, match="non-empty string"):
        require_text("  ", "field")
    with pytest.raises(HonuaZarrError, match="non-negative integer"):
        require_non_negative_int(-1, "z")


def test_zarr_codec_v3_endianness_and_chunk_keys() -> None:
    with pytest.raises(HonuaZarrError, match="Unsupported Zarr chunk codec"):
        decompress_chunk_bytes(b"abc", "blosc", 100)
    with pytest.raises(HonuaZarrError, match="Failed to decompress"):
        decompress_chunk_bytes(b"not-gzip", "gzip", 100)
    with pytest.raises(HonuaZarrError, match="ceiling"):
        decompress_chunk_bytes(gzip.compress(b"x" * 200), "gzip", 50)
    assert decompress_chunk_bytes(b"raw", None, 100) == b"raw"
    meta = ZarrArrayMetadata(2, (4,), (2,), "<f4", None, 0.0, "C", (), "/", "", {})
    assert build_chunk_key(ZarrChunkRequest((1, 2), metadata=meta)) == "1/2"
    v3_dot = parse_array_metadata(
        {
            **_V3_META,
            "data_type": "int32",
            "codecs": [{"name": "bytes", "configuration": {"endian": "big"}}],
            "chunk_key_encoding": {"name": "default", "configuration": {"separator": "."}},
        }
    )
    assert v3_dot.byte_order == "big" and build_chunk_key(ZarrChunkRequest((0, 1), metadata=v3_dot)) == "c.0.1"
    v3_v2_enc = parse_array_metadata(
        {**_V3_META, "chunk_key_encoding": {"name": "v2", "configuration": {"separator": "."}}}
    )
    assert build_chunk_key(ZarrChunkRequest((0, 1), metadata=v3_v2_enc)) == "0.1"
    with pytest.raises(HonuaZarrError, match="endianness"):
        parse_array_metadata({**_V3_META, "codecs": [{"name": "bytes", "configuration": {"endian": "middle"}}]})
    with pytest.raises(HonuaZarrError, match="chunk_key_encoding"):
        parse_array_metadata({**_V3_META, "chunk_key_encoding": {"name": "custom"}})
    with pytest.raises(HonuaZarrError, match="Unsupported Zarr array metadata"):
        parse_array_metadata({"zarr_format": 4})
    with pytest.raises(HonuaZarrError, match="node_type"):
        parse_array_metadata({"zarr_format": 3, "node_type": "group"})


def test_zarr_stream_bounded_no_redirect_truncated_and_dtype_allowlist(monkeypatch: pytest.MonkeyPatch) -> None:
    seen_extensions: list[dict[str, Any]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        seen_extensions.append(dict(request.extensions))
        if request.url.path.endswith("zarr.json"):
            return httpx.Response(302, headers={"Location": "https://evil.example/zarr.json"})
        return httpx.Response(500, content=b"E" * 100_000)

    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(_handler), follow_redirects=True) as client:
        with pytest.raises(HonuaHttpError) as redir_err:
            client.zarr().read_array_metadata("/api/v1/datacubes/42/raw", "temp", zarr_format=3)
        assert redir_err.value.status_code == 302
        with pytest.raises(HonuaHttpError) as err500:
            client.zarr().read_chunk("/api/v1/datacubes/42/raw", ZarrChunkRequest((0, 0), "temp"))
        assert len(str(err500.value.body)) <= 65_536
    assert all(ext.get("honua_stream_bounded") is True for ext in seen_extensions)

    for codec, payload in (("zlib", zlib.compress(b"hello")[:-4]), ("gzip", gzip.compress(b"hello")[:-4])):
        with pytest.raises(HonuaZarrError) as trunc_err:
            decompress_chunk_bytes(payload, codec, 100)
        assert trunc_err.value.code == "invalid-response"

    fake_np = types.SimpleNamespace(dtype=lambda d: d, frombuffer=lambda buf, dtype=None: buf)
    monkeypatch.setitem(sys.modules, "numpy", fake_np)
    for bad_dtype in ("|O", "bogus", "<S10", "|f4"):
        with pytest.raises(HonuaZarrError) as dt_err:
            decode_zarr_chunk_numpy(ZarrChunkData(content=b"\x00" * 4, coords=(0,), dtype=bad_dtype))
        assert dt_err.value.code == "unsupported-dtype"
