"""Tests for PmtilesClient / AsyncPmtilesClient archive, range, and TileJSON operations."""

from __future__ import annotations

import gzip
import json
import re
import struct
from typing import Any

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk.protocols import (
    PMTILES_CONTENT_TYPE,
    AsyncPmtilesClient,
    HonuaPmtilesError,
    PmtilesByteRange,
    PmtilesClient,
    PmtilesLimits,
    PmtilesTileCoords,
)
from honua_sdk.protocols._pmtiles_codec import (
    decompress_internal,
    parse_directory,
    parse_metadata_json,
    parse_pmtiles_header,
    resolve_pmtiles_target,
    validate_range_response,
    zxy_to_tile_id,
)
from honua_sdk.protocols._pmtiles_models import TransferBudget

_TILEJSON_BODY = {
    "tilejson": "3.0.0",
    "name": "honolulu-parcels",
    "description": "Parcels vector tiles",
    "scheme": "xyz",
    "tiles": ["https://demo.honua.io/tiles/7/{z}/{x}/{y}.pbf"],
    "minzoom": 0,
    "maxzoom": 14,
    "bounds": [-158.0, 21.0, -157.5, 21.6],
    "center": [-157.8, 21.3, 11],
    "vector_layers": [{"id": "parcels", "description": "Tax parcels", "minzoom": 8, "maxzoom": 14, "fields": {"apn": "String"}}],
    "style": "https://demo.honua.io/styles/parcels.json",
}


def _encode_varint(value: int) -> bytes:
    out = bytearray()
    while True:
        byte, value = value & 0x7F, value >> 7
        out.append(byte | 0x80 if value else byte)
        if not value:
            return bytes(out)


def _encode_directory(entries: list[tuple[int, int, int, int]]) -> bytes:
    buf = bytearray(_encode_varint(len(entries)))
    last_id = 0
    for tile_id, _, _, _ in entries:
        buf.extend(_encode_varint(tile_id - last_id))
        last_id = tile_id
    for _, _, _, run_length in entries:
        buf.extend(_encode_varint(run_length))
    for _, _, length, _ in entries:
        buf.extend(_encode_varint(length))
    for idx, (_, offset, _, _) in enumerate(entries):
        contiguous = idx > 0 and offset == entries[idx - 1][1] + entries[idx - 1][2]
        buf.extend(_encode_varint(0 if contiguous else offset + 1))
    return bytes(buf)


def _build_pmtiles_v3(
    tiles: dict[tuple[int, int, int], bytes], metadata: dict[str, Any], opts: dict[str, Any] | None = None
) -> bytes:
    cfg = opts or {}
    tile_type, use_leaf, int_comp = int(cfg.get("tile_type", 1)), bool(cfg.get("use_leaf", False)), int(cfg.get("internal_compression", 2))
    tile_entries, tile_blob = [], bytearray()
    for (z, x, y), payload in sorted(tiles.items(), key=lambda kv: zxy_to_tile_id(PmtilesTileCoords(*kv[0]))):
        tile_entries.append((zxy_to_tile_id(PmtilesTileCoords(z, x, y)), len(tile_blob), len(payload), 1))
        tile_blob.extend(payload)

    pack = (lambda raw: gzip.compress(raw)) if int_comp == 2 else (lambda raw: raw)
    meta_bytes = pack(json.dumps(metadata).encode("utf-8"))
    leaf_bytes = pack(_encode_directory(tile_entries)) if use_leaf else b""
    root_bytes = pack(_encode_directory([(tile_entries[0][0], 0, len(leaf_bytes), 0)])) if use_leaf else pack(_encode_directory(tile_entries))

    root_off, meta_off = 127, 127 + len(root_bytes)
    leaf_off, tile_off = meta_off + len(meta_bytes), meta_off + len(meta_bytes) + len(leaf_bytes)
    header = bytearray(127)
    header[:8] = b"PMTiles\x03"
    struct.pack_into("<11Q", header, 8, root_off, len(root_bytes), meta_off, len(meta_bytes), leaf_off, len(leaf_bytes), tile_off, len(tile_blob), len(tiles), len(tile_entries), len(tiles))
    struct.pack_into("<6B", header, 96, 1, int_comp, 1, tile_type, 0, 5)
    struct.pack_into("<4i", header, 102, int(-158.0 * 1e7), int(21.0 * 1e7), int(-157.5 * 1e7), int(21.6 * 1e7))
    header[118] = 3
    struct.pack_into("<2i", header, 119, int(-157.8 * 1e7), int(21.3 * 1e7))
    return bytes(header) + root_bytes + meta_bytes + leaf_bytes + bytes(tile_blob)


def _pmtiles_handler(archives: dict[str, bytes], opts: dict[str, Any] | None = None) -> Any:
    cfg = opts or {}
    etag_seq: list[str] | None = cfg.get("etag_seq")
    force_status: int | None = cfg.get("force_status")
    force_enc: str | None = cfg.get("force_content_encoding")
    call_idx = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/tiles/7/tile.json":
            return httpx.Response(200, json=_TILEJSON_BODY)
        archive = archives.get(request.url.path)
        if archive is None:
            return httpx.Response(404)
        idx = call_idx["n"]
        call_idx["n"] += 1
        etag = etag_seq[min(idx, len(etag_seq) - 1)] if etag_seq else '"v1-etag"'
        base = {"Accept-Ranges": "bytes", "Content-Type": PMTILES_CONTENT_TYPE, "ETag": etag, "Last-Modified": "Sun, 25 Oct 2026 00:00:00 GMT"}
        if request.method == "HEAD":
            return httpx.Response(200, headers={**base, "Content-Length": str(len(archive))})
        match = re.fullmatch(r"bytes=(\d+)-(\d+)", request.headers.get("range", ""))
        if not match:
            return httpx.Response(413, json={"detail": "Use Range requests"})
        start, end = int(match.group(1)), min(int(match.group(2)), len(archive) - 1)
        payload = archive[start : end + 1]
        hdrs = {**base, "Content-Range": f"bytes {start}-{end}/{len(archive)}"}
        if force_enc:
            hdrs["Content-Encoding"] = force_enc
            payload = gzip.compress(payload) if force_enc == "gzip" else payload
        return httpx.Response(force_status or 206, content=payload, headers=hdrs)

    return handler


def test_sync_pmtiles_describe_tile_head_and_tilejson() -> None:
    archive = _build_pmtiles_v3(
        {(0, 0, 0): b"root-mvt", (2, 1, 2): b"z2-mvt"},
        {"attribution": "Honua Demo", "vector_layers": [{"id": "roads", "minzoom": 0, "maxzoom": 5, "fields": {"name": "String"}}]},
        {"use_leaf": True},
    )
    archives = {"/api/v1/tiles/pmtiles/pmtiles/basemap.pmtiles": archive}
    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(_pmtiles_handler(archives))) as client:
        pm = client.pmtiles()
        assert isinstance(pm, PmtilesClient)
        assert pm.artifact_url("pmtiles/basemap.pmtiles") == "https://demo.honua.io/api/v1/tiles/pmtiles/pmtiles/basemap.pmtiles"
        assert pm.artifact_url("pmtiles://https://demo.honua.io/api/v1/tiles/pmtiles/pmtiles/basemap.pmtiles").startswith("https://")
        head = pm.head("pmtiles/basemap.pmtiles")
        assert head.size_bytes == len(archive) and head.accept_ranges == "bytes" and head.etag == '"v1-etag"'
        hdr = pm.header("pmtiles/basemap.pmtiles")
        assert hdr.spec_version == 3 and hdr.tile_kind == "mvt" and hdr.min_zoom == 0 and hdr.max_zoom == 5
        desc = pm.describe("pmtiles/basemap.pmtiles")
        assert desc.attribution == "Honua Demo" and desc.vector_layers[0].id == "roads" and desc.transfer.requests == 1
        tile = pm.tile("pmtiles/basemap.pmtiles", PmtilesTileCoords(2, 1, 2))
        assert tile is not None and tile.content == b"z2-mvt" and tile.content_type == "application/vnd.mapbox-vector-tile"
        assert pm.tile("pmtiles/basemap.pmtiles", PmtilesTileCoords(3, 7, 7)) is None
        tj = pm.tilejson(7)
        assert tj.tilejson == "3.0.0" and tj.name == "honolulu-parcels" and tj.vector_layers[0].id == "parcels"
        assert tj.bounds == (-158.0, 21.0, -157.5, 21.6) and tj.center == (-157.8, 21.3, 11.0)


@pytest.mark.anyio
async def test_async_pmtiles_parity_and_multi_range_metadata() -> None:
    archive = _build_pmtiles_v3({(0, 0, 0): b"png-tile"}, {"attribution": "Raster Archive"}, {"tile_type": 2, "internal_compression": 1})
    archives = {"/api/v1/tiles/pmtiles/raster.pmtiles": archive}
    async with AsyncHonuaClient("https://demo.honua.io", transport=httpx.MockTransport(_pmtiles_handler(archives))) as client:
        pm = client.pmtiles()
        assert isinstance(pm, AsyncPmtilesClient)
        assert (await pm.head("raster.pmtiles")).size_bytes == len(archive)
        assert (await pm.header("raster.pmtiles")).tile_kind == "png"
        desc = await pm.describe("raster.pmtiles", PmtilesLimits(max_requests=4, max_range_bytes=127))
        assert desc.attribution == "Raster Archive" and desc.transfer.requests == 2
        tile = await pm.tile("raster.pmtiles", PmtilesTileCoords(0, 0, 0))
        assert tile is not None and tile.content == b"png-tile" and tile.content_type == "image/png"
        assert (await pm.tilejson("/tiles/7/tile.json")).name == "honolulu-parcels"


def test_pmtiles_http_range_and_validator_guards() -> None:
    archive = _build_pmtiles_v3({(0, 0, 0): b"abc"}, {"attribution": "x" * 200})
    archives = {"/api/v1/tiles/pmtiles/a.pmtiles": archive}

    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(_pmtiles_handler(archives, {"etag_seq": ['"v1"', '"v2"']}))) as client:
        with pytest.raises(HonuaPmtilesError) as err:
            client.pmtiles().describe("a.pmtiles", PmtilesLimits(max_requests=4, max_range_bytes=127))
        assert err.value.code == "validator-mismatch"

    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(_pmtiles_handler(archives, {"force_status": 200}))) as client:
        with pytest.raises(HonuaPmtilesError) as err:
            client.pmtiles().header("a.pmtiles")
        assert err.value.code == "range-unsupported"

    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(_pmtiles_handler(archives, {"force_content_encoding": "gzip"}))) as client:
        with pytest.raises(HonuaPmtilesError) as err:
            client.pmtiles().header("a.pmtiles")
        assert err.value.code == "invalid-response"


def test_pmtiles_budget_and_target_validation() -> None:
    archive = _build_pmtiles_v3({(0, 0, 0): b"abc"}, {"attribution": "x" * 200})
    archives = {"/api/v1/tiles/pmtiles/a.pmtiles": archive}
    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(_pmtiles_handler(archives))) as client:
        pm = client.pmtiles()
        with pytest.raises(HonuaPmtilesError) as err:
            pm.describe("a.pmtiles", PmtilesLimits(max_requests=1, max_range_bytes=127))
        assert err.value.code == "budget-exceeded"
        with pytest.raises(HonuaPmtilesError) as err:
            pm.describe("a.pmtiles", PmtilesLimits(max_decompressed_bytes=16))
        assert err.value.code == "budget-exceeded"
        with pytest.raises(HonuaPmtilesError, match="max_range_bytes"):
            pm.fetch_range("a.pmtiles", PmtilesByteRange(0, 500), PmtilesLimits(max_range_bytes=100))
        with pytest.raises(HonuaPmtilesError, match="offset"):
            pm.fetch_range("a.pmtiles", PmtilesByteRange(-1, 10))
        with pytest.raises(HonuaPmtilesError, match="traversal"):
            pm.artifact_url("../secret.pmtiles")
        with pytest.raises(HonuaPmtilesError, match="disallowed"):
            pm.artifact_url("bad\\path.pmtiles")
        with pytest.raises(HonuaPmtilesError, match="embed credentials"):
            pm.artifact_url("pmtiles://https://user:secret@demo.honua.io/a.pmtiles")
        with pytest.raises(HonuaPmtilesError, match="Invalid tile coordinates"):
            pm.tile("a.pmtiles", PmtilesTileCoords(1, 5, 0))
        with pytest.raises(HonuaPmtilesError, match="layer_id"):
            pm.tilejson(-1)
        with pytest.raises(HonuaPmtilesError, match="positive integer"):
            PmtilesClient(client, PmtilesLimits(max_requests=0))


def test_pmtiles_codec_malformed_inputs() -> None:
    with pytest.raises(HonuaPmtilesError, match="non-empty"):
        resolve_pmtiles_target("  ")
    with pytest.raises(HonuaPmtilesError, match="127-byte"):
        parse_pmtiles_header(b"short")
    with pytest.raises(HonuaPmtilesError, match="PMTiles v3"):
        parse_pmtiles_header(b"PMTiles\x02" + b"\x00" * 119)
    budget = TransferBudget(PmtilesLimits())
    with pytest.raises(HonuaPmtilesError, match="Unsupported PMTiles internal compression"):
        decompress_internal(b"abc", "brotli", budget)
    with pytest.raises(HonuaPmtilesError, match="Failed to gzip-decompress"):
        decompress_internal(b"not-gzip", "gzip", budget)
    with pytest.raises(HonuaPmtilesError, match="not valid JSON"):
        parse_metadata_json(b"{bad")
    with pytest.raises(HonuaPmtilesError, match="JSON object"):
        parse_metadata_json(b"[1, 2]")
    assert parse_metadata_json(b"") == {}
    with pytest.raises(HonuaPmtilesError, match="varint"):
        parse_directory(b"\x80\x80\x80")
    with pytest.raises(HonuaPmtilesError, match="First PMTiles directory entry"):
        parse_directory(bytes([1, 0, 1, 10, 0]))
    with pytest.raises(HonuaPmtilesError, match="embed credentials"):
        from honua_sdk.protocols._pmtiles_codec import tilejson_path

        tilejson_path("https://user:secret@demo.honua.io/tiles/7/tile.json")
    with pytest.raises(HonuaPmtilesError, match="traversal"):
        tilejson_path("/tiles/../admin/tile.json")
    with pytest.raises(HonuaPmtilesError, match="disallowed"):
        tilejson_path("/tiles/7\\bad/tile.json")
    with pytest.raises(HonuaPmtilesError, match="disallowed"):
        tilejson_path("/tiles/7\n/tile.json")
    with pytest.raises(HonuaPmtilesError, match="Content-Range"):
        validate_range_response(PmtilesByteRange(0, 2), httpx.Response(206, content=b"ab", headers={"Content-Range": "invalid"}))
    with pytest.raises(HonuaPmtilesError, match="mismatch"):
        validate_range_response(PmtilesByteRange(0, 2), httpx.Response(206, content=b"a", headers={"Content-Range": "bytes 0-1/10"}))
    with pytest.raises(HonuaPmtilesError, match="Incomplete PMTiles range"):
        validate_range_response(PmtilesByteRange(0, 127), httpx.Response(206, content=b"a", headers={"Content-Range": "bytes 0-0/1000"}))


def test_pmtiles_streaming_aborts_before_buffering_full_200_or_oversized_body() -> None:
    consumed = {"chunks": 0}

    class _ExplodingStream(httpx.SyncByteStream):
        def __iter__(self) -> Any:
            consumed["chunks"] += 1
            yield b"x" * 64
            consumed["chunks"] += 1
            yield b"y" * 64

    def _ignore_range(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=_ExplodingStream(), headers={"Content-Type": PMTILES_CONTENT_TYPE})

    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(_ignore_range)) as client:
        with pytest.raises(HonuaPmtilesError) as err:
            client.pmtiles().header("big.pmtiles")
        assert err.value.code == "range-unsupported"
        assert consumed["chunks"] == 0

    def _oversized_stream(_: httpx.Request) -> httpx.Response:
        return httpx.Response(206, stream=_ExplodingStream(), headers={"Content-Range": "bytes 0-15/1000"})

    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(_oversized_stream)) as client:
        with pytest.raises(HonuaPmtilesError) as err:
            client.pmtiles().fetch_range("big.pmtiles", PmtilesByteRange(0, 16), PmtilesLimits(max_range_bytes=16))
        assert err.value.code == "budget-exceeded"
        assert consumed["chunks"] == 1

    # Short tile payload (wildcard total size with fewer bytes than directory entry length) is rejected
    archive = _build_pmtiles_v3({(0, 0, 0): b"0123456789"}, {"attribution": "x"})
    hdr = parse_pmtiles_header(archive)

    def _short_tile_handler(request: httpx.Request) -> httpx.Response:
        rng = request.headers.get("range", "")
        if rng.startswith("bytes=0-"):
            end = min(16383, len(archive) - 1)
            return httpx.Response(
                206,
                content=archive[: end + 1],
                headers={"Content-Range": f"bytes 0-{end}/{len(archive)}"},
            )
        start = hdr.tile_data_offset
        return httpx.Response(206, content=b"012", headers={"Content-Range": f"bytes {start}-{start + 2}/*"})

    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(_short_tile_handler)) as client:
        with pytest.raises(HonuaPmtilesError, match="expected"):
            client.pmtiles().tile("short.pmtiles", PmtilesTileCoords(0, 0, 0))


@pytest.mark.anyio
async def test_async_pmtiles_streaming_abort_and_http_error() -> None:
    consumed = {"chunks": 0}

    class _AsyncExplodingStream(httpx.AsyncByteStream):
        async def __aiter__(self) -> Any:
            consumed["chunks"] += 1
            yield b"x" * 64
            consumed["chunks"] += 1
            yield b"y" * 64

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("missing.pmtiles"):
            return httpx.Response(404, json={"detail": "missing"})
        if request.url.path.endswith("full.pmtiles"):
            return httpx.Response(200, stream=_AsyncExplodingStream(), headers={"Content-Type": PMTILES_CONTENT_TYPE})
        return httpx.Response(206, stream=_AsyncExplodingStream(), headers={"Content-Range": "bytes 0-15/1000"})

    async with AsyncHonuaClient("https://demo.honua.io", transport=httpx.MockTransport(_handler)) as client:
        with pytest.raises(HonuaPmtilesError) as err:
            await client.pmtiles().header("full.pmtiles")
        assert err.value.code == "range-unsupported"
        assert consumed["chunks"] == 0
        with pytest.raises(HonuaPmtilesError) as err:
            await client.pmtiles().fetch_range(
                "over.pmtiles", PmtilesByteRange(0, 16), PmtilesLimits(max_range_bytes=16)
            )
        assert err.value.code == "budget-exceeded"
        assert consumed["chunks"] == 1
        with pytest.raises(Exception, match="404"):
            await client.pmtiles().header("missing.pmtiles")


def test_pmtiles_stream_disables_redirects_bounds_errors_and_rejects_truncated_gzip() -> None:
    import gzip

    from honua_sdk.protocols._pmtiles_codec import decompress_internal
    from honua_sdk.protocols._pmtiles_models import TransferBudget

    seen_extensions: list[dict[str, Any]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        seen_extensions.append(dict(request.extensions))
        if request.url.path.endswith("redirect.pmtiles"):
            return httpx.Response(302, headers={"Location": "https://evil.example/a.pmtiles"})
        return httpx.Response(500, content=b"E" * 100_000)

    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(_handler), follow_redirects=True) as client:
        with pytest.raises(Exception, match="302"):
            client.pmtiles().header("redirect.pmtiles")
        with pytest.raises(Exception) as err500:
            client.pmtiles().header("err.pmtiles")
        assert len(str(getattr(err500.value, "body", ""))) <= 65_536
    assert all(ext.get("honua_stream_bounded") is True for ext in seen_extensions)

    truncated = gzip.compress(b'{"name":"demo"}')[:-4]
    with pytest.raises(HonuaPmtilesError) as trunc_err:
        decompress_internal(truncated, "gzip", TransferBudget(PmtilesLimits()))
    assert trunc_err.value.code == "invalid-archive"


def test_a_raised_limit_reads_a_larger_tile() -> None:
    tile = bytes(5 * 1024 * 1024)
    transport = httpx.MockTransport(_pmtiles_handler({"/large.pmtiles": _build_pmtiles_v3({(0, 0, 0): tile}, {})}))
    raised = PmtilesLimits(max_range_bytes=8 * 1024 * 1024)
    with HonuaClient("https://example.test", transport=transport) as client:
        with pytest.raises(HonuaPmtilesError, match="max_range_bytes"):
            client.pmtiles().tile("/large.pmtiles", PmtilesTileCoords(0, 0, 0))
        read = client.pmtiles().tile("/large.pmtiles", PmtilesTileCoords(0, 0, 0), raised)
    assert read.content == tile
