"""Tests for ZarrClient / AsyncZarrClient store, tile, and array/chunk operations."""

from __future__ import annotations

import dataclasses
import gzip
import struct
import sys
import types
import zlib
from typing import Any

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk.errors import HonuaHttpError
from honua_sdk.protocols import (
    AsyncZarrClient,
    HonuaZarrError,
    RegisterZarrStoreRequest,
    ZarrArrayMetadata,
    ZarrChunkData,
    ZarrChunkRequest,
    ZarrClient,
    ZarrClientOptions,
    ZarrReadinessOptions,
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
    parse_registration,
    parse_registration_list,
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


def _scanned_registration(zarr_format: int = 3, srid: int = 4326) -> dict[str, Any]:
    return {
        "id": 7, "layerId": 42, "name": "sst", "description": "Sea surface temperature",
        "provider": "AwsS3", "bucket": "honua-datacubes", "rootPath": "sst/v3.zarr",
        "zarrFormat": zarr_format, "srid": srid, "variableCount": 1, "primaryVariable": "temp",
        "variables": [
            {"name": "temp", "shape": [10, 256, 256], "chunks": [1, 64, 64], "dataType": "<f4",
             "compressor": "gzip" if zarr_format == 3 else "zlib", "dimensionNames": ["time", "lat", "lon"]}
        ],
        "metadataScannedAt": "2026-10-25T00:00:00Z", "createdAt": "2026-10-25T00:00:00Z",
    }


def _pending_registration() -> dict[str, Any]:
    return {
        "id": 7, "layerId": 42, "name": "sst", "description": "Sea surface temperature",
        "provider": "AwsS3", "bucket": "honua-datacubes", "rootPath": "sst/v3.zarr",
        "zarrFormat": None, "srid": None, "variableCount": None, "primaryVariable": None,
        "variables": None, "metadataScannedAt": None, "createdAt": "2026-10-25T00:00:00Z",
    }


def _zarr_handler(request: httpx.Request) -> httpx.Response:
    routes: dict[tuple[str, str], httpx.Response] = {
        ("POST", "/api/v1/admin/zarr-stores"): httpx.Response(201, json=_pending_registration()),
        ("GET", "/api/v1/admin/zarr-stores"): httpx.Response(200, json=[_scanned_registration()]),
        ("GET", "/api/v1/admin/zarr-stores/7"): httpx.Response(200, json=_scanned_registration()),
        ("POST", "/api/v1/admin/zarr-stores/7/refresh"): httpx.Response(200, json=_scanned_registration()),
        ("DELETE", "/api/v1/admin/zarr-stores/7"): httpx.Response(204),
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


def test_sync_zarr_store_lifecycle_and_readiness() -> None:
    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(_zarr_handler)) as client:
        zarr = client.zarr()
        assert isinstance(zarr, ZarrClient)
        created = zarr.register_store(
            RegisterZarrStoreRequest(42, "sst", "AwsS3", "honua-datacubes", "sst/v3.zarr", "Sea surface temperature")
        )
        assert created.id == 7 and created.zarr_format is None
        stores = zarr.list_stores(42)
        assert len(stores) == 1 and stores[0].variables is not None and stores[0].variables[0].data_type == "float32"
        fetched, refreshed = zarr.get_store(7), zarr.refresh_store(7)
        assert fetched.id == 7 and refreshed.primary_variable == "temp"
        readiness = ZarrReadinessOptions((-180.0, -90.0, 180.0, 90.0), 4326)
        assert zarr.assess(refreshed, readiness).server_tile_handoff == "ready"
        zarr.assert_tile_ready(refreshed, readiness)
        zarr.unregister_store(7)


def test_sync_zarr_tiles_and_v2_v3_chunks() -> None:
    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(_zarr_handler)) as client:
        zarr = client.zarr()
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
async def test_async_zarr_lifecycle_tiles_and_chunks() -> None:
    async with AsyncHonuaClient("https://demo.honua.io", transport=httpx.MockTransport(_zarr_handler)) as client:
        zarr = client.zarr()
        assert isinstance(zarr, AsyncZarrClient)
        assert (await zarr.register_store(RegisterZarrStoreRequest(42, "sst", "AwsS3", "honua-datacubes", "sst/v3.zarr"))).id == 7
        assert len(await zarr.list_stores(42)) == 1
        assert (await zarr.get_store(7)).id == 7
        refreshed = await zarr.refresh_store(7)
        zarr.assert_tile_ready(refreshed, ZarrReadinessOptions((-180.0, -90.0, 180.0, 90.0), 4326))
        assert "/api/v1/datacubes/42/tiles/" in zarr.tile_url(ZarrTileRequest(42, "WorldCRS84Quad", 2, 1, 1))
        assert (await zarr.tile(ZarrTileRequest(42, "WorldCRS84Quad", 2, 1, 1))).status_code == 200
        v2_meta = await zarr.read_array_metadata("/api/v1/datacubes/42/v2", "temp", zarr_format=2)
        chunk = await zarr.read_chunk("/api/v1/datacubes/42/v2", ZarrChunkRequest((0, 0), "temp", v2_meta))
        assert struct.unpack("<4f", chunk.content) == (1.0, 2.0, 3.0, 4.0)
        await zarr.unregister_store(7)


def test_zarr_validation_and_tile_error_guards() -> None:
    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(_zarr_handler)) as client:
        with pytest.raises(HonuaZarrError, match="relative /api/v1/"):
            ZarrClient(client, ZarrClientOptions(admin_base_path="/bad/path"))
        with pytest.raises(HonuaZarrError, match="disallowed path"):
            ZarrClient(client, ZarrClientOptions(admin_base_path="/api/v1/bad?x=1"))
        with pytest.raises(HonuaZarrError) as exc_info:
            ZarrClient(client, ZarrClientOptions(max_tile_response_bytes=4)).tile(ZarrTileRequest(42, "WorldCRS84Quad", 2, 1, 1))
        assert exc_info.value.code == "response-too-large"

        zarr = client.zarr()
        with pytest.raises(HonuaZarrError, match="image/png"):
            zarr.tile(ZarrTileRequest(42, "WorldCRS84Quad", 2, 8, 8))
        with pytest.raises(HonuaZarrError, match="unexpected status"):
            zarr.tile(ZarrTileRequest(42, "WorldCRS84Quad", 2, 7, 7))
        with pytest.raises(HonuaZarrError, match="traversal"):
            zarr.register_store(RegisterZarrStoreRequest(1, "bad", "AwsS3", "b", "../escape"))
        with pytest.raises(HonuaZarrError, match="provider"):
            zarr.register_store(RegisterZarrStoreRequest(1, "bad", "Gcs", "b", "ok"))  # type: ignore[arg-type]
        with pytest.raises(HonuaHttpError):
            zarr.read_array_metadata("/api/v1/datacubes/42/missing", zarr_format=3)
        with pytest.raises(HonuaZarrError, match="positive integer"):
            zarr.tile(ZarrTileRequest(42, "WorldCRS84Quad", 2, 1, 1, max_response_bytes=0))
        with pytest.raises(HonuaZarrError, match="positive integer"):
            zarr.read_chunk("/api/v1/datacubes/42/raw", ZarrChunkRequest((0, 0), "temp", max_response_bytes=0))

        # Tight client max_chunk_response_bytes must bound decompressed output when per-call limit is None
        tight = ZarrClient(client, ZarrClientOptions(max_chunk_response_bytes=50))
        v3_meta = parse_array_metadata(_V3_META)
        with pytest.raises(HonuaZarrError) as decomp_err:
            tight.read_chunk("/api/v1/datacubes/42/raw", ZarrChunkRequest((1, 1), "temp", v3_meta))
        assert decomp_err.value.code == "response-too-large"


def test_zarr_readiness_failures() -> None:
    pending = parse_registration(_pending_registration())
    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(_zarr_handler)) as client:
        with pytest.raises(HonuaZarrError) as pending_err:
            client.zarr().assert_tile_ready(pending, ZarrReadinessOptions((-10, -10, 10, 10), 4326))
        assert pending_err.value.code == "metadata-pending"

    reg = parse_registration(_scanned_registration(zarr_format=2, srid=4326))
    bad_assess = assess_registration(reg, ZarrReadinessOptions((10, 10, 5, 5), 3857, variable="missing"))
    assert {"spatial-reference-mismatch", "missing-spatial-extent", "no-tileable-variable"} <= {f.code for f in bad_assess.failures}

    bad_var = ZarrVariableMetadata("bad", (0, 2), (2,), ">f4", "blosc", ("z",))
    broken = dataclasses.replace(reg, variables=(bad_var,), primary_variable="bad")
    var_codes = {f.code for f in assess_registration(broken, ZarrReadinessOptions((-10, -10, 10, 10), 4326)).failures}
    assert var_codes == {"no-tileable-variable", "unsupported-codec", "unsupported-dtype", "ambiguous-dimensions"}
    assert assess_registration(dataclasses.replace(reg, srid=None), ZarrReadinessOptions((-10, -10, 10, 10), 4326)).failures[0].code == "missing-spatial-reference"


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
    big_chunk = ZarrChunkData(content=struct.pack(">4i", 10, 20, 30, 40), coords=(0, 0), shape=(2, 2), dtype="int32", byte_order="big")
    big_decoded = big_chunk.to_numpy()
    assert big_decoded.dtype == ">i4" and big_decoded.values == (10, 20, 30, 40)
    assert decode_zarr_chunk_numpy(ZarrChunkData(content=_RAW_FLOATS, coords=(0,), dtype="<f4")).shape == (4,)
    with pytest.raises(HonuaZarrError, match="dtype"):
        decode_zarr_chunk_numpy(ZarrChunkData(content=_RAW_FLOATS, coords=(0,)))
    with pytest.raises(HonuaZarrError, match="does not match shape"):
        decode_zarr_chunk_numpy(ZarrChunkData(content=_RAW_FLOATS, coords=(0,), shape=(3, 3), dtype="<f4"))


def test_zarr_codec_limits_and_decompression() -> None:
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
    v3_v2_enc = parse_array_metadata({**_V3_META, "chunk_key_encoding": {"name": "v2", "configuration": {"separator": "."}}})
    assert build_chunk_key(ZarrChunkRequest((0, 1), metadata=v3_v2_enc)) == "0.1"
    with pytest.raises(HonuaZarrError, match="endianness"):
        parse_array_metadata({**_V3_META, "codecs": [{"name": "bytes", "configuration": {"endian": "middle"}}]})
    with pytest.raises(HonuaZarrError, match="chunk_key_encoding"):
        parse_array_metadata({**_V3_META, "chunk_key_encoding": {"name": "custom"}})


def test_zarr_codec_schema_validation() -> None:
    with pytest.raises(HonuaZarrError, match="Unsupported Zarr array metadata"):
        parse_array_metadata({"zarr_format": 4})
    with pytest.raises(HonuaZarrError, match="node_type"):
        parse_array_metadata({"zarr_format": 3, "node_type": "group"})
    with pytest.raises(HonuaZarrError, match="JSON array"):
        parse_registration_list({"not": "a list"})
    with pytest.raises(HonuaZarrError, match="outside the supported"):
        parse_registration({**_scanned_registration(), "zarrFormat": 9})
    with pytest.raises(HonuaZarrError, match="positive integer"):
        normalize_client_options(ZarrClientOptions(max_tile_response_bytes=0))
    with pytest.raises(HonuaZarrError, match="non-empty string"):
        require_text("  ", "field")
    with pytest.raises(HonuaZarrError, match="non-negative integer"):
        require_non_negative_int(-1, "z")
    with pytest.raises(HonuaZarrError, match="object"):
        parse_registration("not-an-object")
    with pytest.raises(HonuaZarrError, match="provider"):
        parse_registration({**_scanned_registration(), "provider": "Unknown"})
    with pytest.raises(HonuaZarrError, match="array or null"):
        parse_registration({**_scanned_registration(), "variables": "bad"})
    base_var = {"name": "a", "shape": [1], "chunks": [1], "dataType": "<f4", "compressor": None, "dimensionNames": ["x"]}
    for field_name, bad_val in (("shape", [-1]), ("chunks", [0]), ("dimensionNames", [""])):
        with pytest.raises(HonuaZarrError, match=f"variable.{field_name}"):
            parse_registration({**_scanned_registration(), "variables": [{**base_var, field_name: bad_val}]})
